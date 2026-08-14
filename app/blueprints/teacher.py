"""教师后台蓝图：听力原文管理、题目管理、音频状态与重试、缓存清理。"""
from flask import (
    Blueprint, request, jsonify, render_template, session, current_app,
    send_file,
)

from ..extensions import db
from ..models import (
    ListeningText, ListeningQuestion, AudioStatus, QuestionType,
    UserPracticeRecord, UserErrorBook, AudioCache,
)
from ..services.auth_service import teacher_required
from ..services.audio_service import (
    enqueue_audio_generation, compute_hash, clean_orphan_cache,
)
from ..services.upload_service import save_image, delete_image
from ..services.text_parser import has_roles

teacher_bp = Blueprint("teacher", __name__, url_prefix="/teacher")


# ---------------- 页面 ----------------
@teacher_bp.route("/")
@teacher_required
def dashboard():
    return render_template("teacher/dashboard.html")


@teacher_bp.route("/texts")
@teacher_required
def text_page():
    return render_template("teacher/texts.html")


@teacher_bp.route("/text/<int:text_id>/questions")
@teacher_required
def question_page(text_id):
    text = db.session.get(ListeningText, text_id)
    if not text:
        return "原文不存在", 404
    return render_template("teacher/questions.html", text=text)


# ---------------- 原文 CRUD ----------------
@teacher_bp.route("/api/texts", methods=["GET"])
@teacher_required
def list_texts():
    q = ListeningText.query
    grade = request.args.get("grade")
    difficulty = request.args.get("difficulty")
    keyword = request.args.get("keyword")
    if grade:
        q = q.filter_by(grade=grade)
    if difficulty:
        q = q.filter_by(difficulty=difficulty)
    if keyword:
        q = q.filter(ListeningText.content.like(f"%{keyword}%"))
    items = q.order_by(ListeningText.id.desc()).all()
    return jsonify(code=0, data=[t.to_dict() for t in items])


@teacher_bp.route("/api/texts/<int:text_id>", methods=["GET"])
@teacher_required
def get_text(text_id):
    text = db.session.get(ListeningText, text_id)
    if not text:
        return jsonify(code=1, msg="原文不存在"), 404
    return jsonify(code=0, data=text.to_dict(with_questions=True))


@teacher_bp.route("/api/texts", methods=["POST"])
@teacher_required
def create_text():
    data = request.get_json(silent=True) or {}
    content = (data.get("content") or "").strip()
    if not content:
        return jsonify(code=1, msg="原文内容不能为空"), 400

    text = ListeningText(
        content=content,
        instruction=data.get("instruction"),
        difficulty=data.get("difficulty", "medium"),
        grade=data.get("grade"),
        remark=data.get("remark"),
        content_hash=compute_hash(content),
        audio_status=AudioStatus.PENDING,
        creator_id=session.get("user_id"),
    )
    db.session.add(text)
    db.session.commit()

    # 新增原文 -> 触发异步音频生成
    enqueue_audio_generation(text.id)
    return jsonify(code=0, msg="创建成功，音频生成中", data=text.to_dict())


@teacher_bp.route("/api/texts/<int:text_id>", methods=["PUT"])
@teacher_required
def update_text(text_id):
    text = db.session.get(ListeningText, text_id)
    if not text:
        return jsonify(code=1, msg="原文不存在"), 404

    data = request.get_json(silent=True) or {}
    new_content = (data.get("content") or text.content).strip()

    # 分类元信息更新（不触发音频）
    text.difficulty = data.get("difficulty", text.difficulty)
    text.grade = data.get("grade", text.grade)
    text.remark = data.get("remark", text.remark)
    if "instruction" in data:
        text.instruction = data.get("instruction")

    # 场景4：内容一致则不重复生成音频
    content_changed = compute_hash(new_content) != (text.content_hash or "")
    text.content = new_content
    db.session.commit()

    if content_changed:
        # 仅原文文本变更时重新生成音频
        enqueue_audio_generation(text.id)
        return jsonify(code=0, msg="原文已更新，音频重新生成中", data=text.to_dict())
    return jsonify(code=0, msg="已更新（内容无变化，音频未重新生成）", data=text.to_dict())


@teacher_bp.route("/api/texts/<int:text_id>", methods=["DELETE"])
@teacher_required
def delete_text(text_id):
    text = db.session.get(ListeningText, text_id)
    if not text:
        return jsonify(code=1, msg="原文不存在"), 404
    try:
        # 清理引用这些题目的错题本与练习记录，并删除选项图片
        # 顺序：先错题本（record_id 指向练习记录），再练习记录
        for q in text.questions:
            for opt in ("a", "b", "c", "d"):
                delete_image(getattr(q, f"option_{opt}_img"))
            UserErrorBook.query.filter_by(question_id=q.id).delete(synchronize_session=False)
            UserPracticeRecord.query.filter_by(question_id=q.id).delete(synchronize_session=False)
        # 兜底：清理直接按 text_id 关联的练习记录
        UserPracticeRecord.query.filter_by(text_id=text_id).delete(synchronize_session=False)
        # 关键：删除音频缓存记录（audio_cache.text_id 外键引用本原文）
        AudioCache.query.filter_by(text_id=text_id).delete(synchronize_session=False)
        db.session.delete(text)  # cascade 删除题目
        db.session.commit()
    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("删除原文失败 text_id=%s", text_id)
        return jsonify(code=1, msg=f"删除失败：{exc.__class__.__name__}"), 500
    return jsonify(code=0, msg="删除成功（可在缓存清理中清除音频）")


@teacher_bp.route("/api/texts/<int:text_id>/audio_status", methods=["GET"])
@teacher_required
def audio_status(text_id):
    text = db.session.get(ListeningText, text_id)
    if not text:
        return jsonify(code=1, msg="原文不存在"), 404
    return jsonify(code=0, data={
        "status": text.audio_status,
        "path": text.audio_path,
        "error": text.audio_error,
    })


@teacher_bp.route("/api/texts/<int:text_id>/regenerate_audio", methods=["POST"])
@teacher_required
def regenerate_audio(text_id):
    """场景1：生成失败后手动重试。"""
    text = db.session.get(ListeningText, text_id)
    if not text:
        return jsonify(code=1, msg="原文不存在"), 404
    enqueue_audio_generation(text_id)
    return jsonify(code=0, msg="已重新触发音频生成")


@teacher_bp.route("/api/texts/<int:text_id>/preview_roles", methods=["POST"])
@teacher_required
def preview_roles(text_id=None):
    """预览角色分段结果（帮助教师检查标记语法）。"""
    data = request.get_json(silent=True) or {}
    content = data.get("content", "")
    from ..services.text_parser import parse_segments
    segs = parse_segments(content)
    return jsonify(code=0, data={
        "multi_role": has_roles(content),
        "segments": [{"role": r or "默认", "text": t} for r, t in segs],
    })


@teacher_bp.route("/api/ckeditor/upload", methods=["POST"])
@teacher_required
def ckeditor_upload():
    """CKEditor SimpleUploadAdapter 图片上传接口。

    成功返回 {"url": "/media/upload/xxx.png"}；失败返回
    {"error": {"message": "..."}}（CKEditor 约定格式）。
    """
    file = request.files.get("upload")
    if not file or not file.filename:
        return jsonify(error={"message": "未接收到文件"}), 400
    try:
        name = save_image(file)
    except ValueError as exc:
        return jsonify(error={"message": str(exc)}), 400
    if not name:
        return jsonify(error={"message": "上传失败"}), 400
    return jsonify(url=f"/media/upload/{name}")


# ---------------- 批量导入 ----------------
@teacher_bp.route("/api/import/template", methods=["GET"])
@teacher_required
def import_template():
    """下载导入模板 example.xlsx（双工作表：原文 + 题目 + 填写说明）。"""
    from ..services.import_service import build_template
    bio = build_template()
    return send_file(
        bio,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name="example.xlsx",
    )


@teacher_bp.route("/api/import", methods=["POST"])
@teacher_required
def import_upload():
    """上传 .xlsx 批量导入听力原文与题目。"""
    file = request.files.get("file")
    if not file or not file.filename:
        return jsonify(code=1, msg="请选择要导入的 .xlsx 文件"), 400
    if not file.filename.lower().endswith(".xlsx"):
        return jsonify(code=1, msg="仅支持 .xlsx 格式（请使用下载的模板）"), 400

    from ..services.import_service import parse_and_import
    ok, result = parse_and_import(file.stream, creator_id=session.get("user_id"))
    if not ok:
        return jsonify(
            code=1,
            msg=result.get("msg", "导入失败"),
            errors=result.get("errors", []),
            warnings=result.get("warnings", []),
        ), 400
    return jsonify(code=0, msg=result.get("msg", "导入成功"), data=result)


# ---------------- 题目 CRUD ----------------
def _sync_question_types(text_id):
    """根据题目数量同步题型（一对一/一对多）。"""
    qs = ListeningQuestion.query.filter_by(text_id=text_id).all()
    qtype = QuestionType.ONE_TO_MANY if len(qs) >= 2 else QuestionType.ONE_TO_ONE
    for q in qs:
        q.q_type = qtype
    db.session.commit()


@teacher_bp.route("/api/texts/<int:text_id>/questions", methods=["GET"])
@teacher_required
def list_questions(text_id):
    qs = ListeningQuestion.query.filter_by(text_id=text_id).order_by(
        ListeningQuestion.sort_order, ListeningQuestion.id
    ).all()
    return jsonify(code=0, data=[q.to_dict() for q in qs])


@teacher_bp.route("/api/texts/<int:text_id>/questions", methods=["POST"])
@teacher_required
def create_question(text_id):
    """新增题目。选项文字用 JSON，选项图片用 multipart 上传。

    支持一对多批量：传 batch=true 时可一次创建多题（此接口按单题；批量由前端多次调用或用 /batch）。
    """
    text = db.session.get(ListeningText, text_id)
    if not text:
        return jsonify(code=1, msg="原文不存在"), 404

    # 兼容 multipart/urlencoded（含图片）与 json
    if request.is_json:
        form = request.get_json(silent=True) or {}
        files = {}
    else:
        form = request.form
        files = request.files

    stem = (form.get("stem") or "").strip()
    correct = (form.get("correct_answer") or "").strip().upper()
    # 题干可为空（题目仅有选项、问题在音频中）；仅正确答案必填
    if correct not in ("A", "B", "C", "D"):
        return jsonify(code=1, msg="正确答案(A/B/C/D)必填"), 400

    q = ListeningQuestion(
        text_id=text_id,
        stem=stem or None,
        correct_answer=correct,
        analysis=form.get("analysis"),
        score=int(form.get("score") or 5),
        sort_order=int(form.get("sort_order") or 0),
        enabled=(str(form.get("enabled", "true")).lower() in ("true", "1", "on")),
        creator_id=session.get("user_id"),
    )
    for opt in ("a", "b", "c", "d"):
        setattr(q, f"option_{opt}_text", form.get(f"option_{opt}_text"))
        img_file = files.get(f"option_{opt}_img") if files else None
        if img_file:
            setattr(q, f"option_{opt}_img", save_image(img_file))

    db.session.add(q)
    db.session.commit()
    _sync_question_types(text_id)
    return jsonify(code=0, msg="题目创建成功", data=q.to_dict())


@teacher_bp.route("/api/questions/<int:qid>", methods=["PUT"])
@teacher_required
def update_question(qid):
    q = db.session.get(ListeningQuestion, qid)
    if not q:
        return jsonify(code=1, msg="题目不存在"), 404

    if request.is_json:
        form = request.get_json(silent=True) or {}
        files = {}
    else:
        form = request.form
        files = request.files

    if "stem" in form:
        q.stem = (form.get("stem") or "").strip() or None
    if form.get("correct_answer"):
        q.correct_answer = form.get("correct_answer").strip().upper()
    if "analysis" in form:
        q.analysis = form.get("analysis")
    if form.get("score"):
        q.score = int(form.get("score"))
    if "enabled" in form:
        q.enabled = str(form.get("enabled")).lower() in ("true", "1", "on")

    for opt in ("a", "b", "c", "d"):
        key_text = f"option_{opt}_text"
        if key_text in form:
            setattr(q, key_text, form.get(key_text))
        img_file = files.get(f"option_{opt}_img") if files else None
        if img_file:
            # 替换：删旧图存新图
            delete_image(getattr(q, f"option_{opt}_img"))
            setattr(q, f"option_{opt}_img", save_image(img_file))
        # 显式清除图片
        if form.get(f"remove_{opt}_img") in ("1", "true", "on"):
            delete_image(getattr(q, f"option_{opt}_img"))
            setattr(q, f"option_{opt}_img", None)

    db.session.commit()
    return jsonify(code=0, msg="题目更新成功", data=q.to_dict())


@teacher_bp.route("/api/questions/<int:qid>", methods=["DELETE"])
@teacher_required
def delete_question(qid):
    """场景3：删除题目不删除关联原文与音频。

    同时清理该题目关联的错题本与练习记录，避免外键约束残留。
    注意清理顺序：user_error_book.record_id 引用 user_practice_record，
    故必须先删错题本，再删练习记录。整个过程用事务包裹，任何异常都回滚
    并返回 JSON，避免前端收到非 JSON 的 500 页面（表现为“请求异常”）。
    """
    q = db.session.get(ListeningQuestion, qid)
    if not q:
        return jsonify(code=1, msg="题目不存在"), 404
    text_id = q.text_id
    try:
        for opt in ("a", "b", "c", "d"):
            delete_image(getattr(q, f"option_{opt}_img"))
        # 先删错题本（其 record_id 外键指向练习记录），再删练习记录
        UserErrorBook.query.filter_by(question_id=qid).delete(synchronize_session=False)
        UserPracticeRecord.query.filter_by(question_id=qid).delete(synchronize_session=False)
        db.session.delete(q)
        db.session.commit()
    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("删除题目失败 qid=%s", qid)
        return jsonify(code=1, msg=f"删除失败：{exc.__class__.__name__}"), 500
    _sync_question_types(text_id)
    return jsonify(code=0, msg="题目已删除（原文与音频保留）")


@teacher_bp.route("/api/questions/<int:qid>/toggle", methods=["POST"])
@teacher_required
def toggle_question(qid):
    q = db.session.get(ListeningQuestion, qid)
    if not q:
        return jsonify(code=1, msg="题目不存在"), 404
    q.enabled = not q.enabled
    db.session.commit()
    return jsonify(code=0, msg="已切换", data={"enabled": q.enabled})


@teacher_bp.route("/api/questions/reorder", methods=["POST"])
@teacher_required
def reorder_questions():
    """上下排序：传入有序 id 列表。"""
    data = request.get_json(silent=True) or {}
    ids = data.get("ids", [])
    for idx, qid in enumerate(ids):
        q = db.session.get(ListeningQuestion, qid)
        if q:
            q.sort_order = idx
    db.session.commit()
    return jsonify(code=0, msg="排序已更新")


# ---------------- 缓存清理 ----------------
@teacher_bp.route("/api/cache/clean", methods=["POST"])
@teacher_required
def clean_cache():
    removed = clean_orphan_cache()
    return jsonify(code=0, msg=f"已清理 {removed} 个无效缓存")
