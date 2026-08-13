"""学生前端练习蓝图：题库浏览、播放次数控制、作答提交、练习记录、错题本。"""
from datetime import datetime, timedelta

from flask import (
    Blueprint, request, jsonify, render_template, session, current_app, url_for,
)

from ..extensions import db
from ..models import (
    ListeningText, ListeningQuestion, AudioStatus,
    UserPracticeRecord, UserErrorBook,
)
from ..services.auth_service import student_required
from ..services.audio_service import ensure_audio_available

student_bp = Blueprint("student", __name__, url_prefix="/student")


# ---------------- 页面 ----------------
@student_bp.route("/")
@student_required
def practice_list():
    return render_template("student/list.html")


@student_bp.route("/practice/<int:text_id>")
@student_required
def practice_page(text_id):
    return render_template("student/practice.html", text_id=text_id)


@student_bp.route("/center")
@student_required
def center_page():
    return render_template("student/center.html")


@student_bp.route("/errorbook")
@student_required
def errorbook_page():
    return render_template("student/errorbook.html")


# ---------------- 题库列表 ----------------
# 合法学段取值（学生学段设置与列表筛选共用）
VALID_GRADES = ("初中", "高中", "大学四级", "大学六级", "专业四级", "专业八级")


@student_bp.route("/api/texts", methods=["GET"])
@student_required
def list_texts():
    """仅展示含启用题目的听力素材，支持按学段/难度/作答状态筛选。

    - grade 未显式传入时，默认使用学生个人学段自动筛选（未设置则展示全部）。
    - answered=1 只看已作答、answered=0 只看未作答（按整套素材判定）。
    """
    from ..models import User

    user_id = session["user_id"]
    user = db.session.get(User, user_id)

    difficulty = request.args.get("difficulty")
    answered = request.args.get("answered")  # "1" 已作答 / "0" 未作答

    # grade 参数语义：未传 -> 用学生学段默认过滤；传空串 "" -> 明确“全部学段”
    if "grade" in request.args:
        grade = request.args.get("grade")
    else:
        grade = user.grade if user else None

    # 已作答的素材集合（该用户存在练习记录的 text_id）
    answered_text_ids = {
        r.text_id for r in db.session.query(UserPracticeRecord.text_id)
        .filter_by(user_id=user_id).distinct().all()
    }

    q = ListeningText.query
    if grade:
        q = q.filter_by(grade=grade)
    if difficulty:
        q = q.filter_by(difficulty=difficulty)

    result = []
    for t in q.order_by(ListeningText.id.desc()).all():
        enabled_qs = [x for x in t.questions if x.enabled]
        if not enabled_qs:
            continue  # 无启用题目不展示
        is_answered = t.id in answered_text_ids
        # 作答状态筛选
        if answered == "1" and not is_answered:
            continue
        if answered == "0" and is_answered:
            continue
        result.append({
            "id": t.id,
            "title": t.title,
            "difficulty": t.difficulty,
            "grade": t.grade,
            "question_type": t.question_type,
            "question_count": len(enabled_qs),
            "audio_ready": t.audio_status == AudioStatus.SUCCESS,
            "answered": is_answered,
        })
    return jsonify(code=0, data=result)


# ---------------- 学生个人资料（学段设置） ----------------
@student_bp.route("/api/profile", methods=["GET"])
@student_required
def get_profile():
    from ..models import User
    user = db.session.get(User, session["user_id"])
    return jsonify(code=0, data={
        "nickname": user.nickname,
        "grade": user.grade,
        "grades": list(VALID_GRADES),
    })


@student_bp.route("/api/profile", methods=["POST"])
@student_required
def update_profile():
    """设置学生所在学段（学习阶段）。空值表示清除（浏览全部）。"""
    from ..models import User
    data = request.get_json(silent=True) or {}
    grade = (data.get("grade") or "").strip()
    if grade and grade not in VALID_GRADES:
        return jsonify(code=1, msg="无效的学段"), 400
    user = db.session.get(User, session["user_id"])
    user.grade = grade or None
    db.session.commit()
    return jsonify(code=0, msg="已保存", data={"grade": user.grade})


def _audio_url(text: ListeningText):
    if text.audio_status == AudioStatus.SUCCESS and text.audio_path:
        return url_for("media.get_audio", filename=text.audio_path)
    return None


@student_bp.route("/api/practice/<int:text_id>", methods=["GET"])
@student_required
def get_practice(text_id):
    """获取一套练习：听力素材信息 + 题目（隐藏答案）+ 剩余播放次数。

    query 参数 mode=review 时为错题复盘场景（无限回放）。
    """
    text = db.session.get(ListeningText, text_id)
    if not text:
        return jsonify(code=1, msg="听力素材不存在"), 404

    # 场景2：缓存文件丢失自动重新生成
    ensure_audio_available(text)

    questions = [q for q in text.questions if q.enabled]
    if not questions:
        return jsonify(code=1, msg="该素材暂无可练习题目"), 404

    mode = request.args.get("mode", "practice")
    user_id = session["user_id"]
    max_play = current_app.config["MAX_PLAY_COUNT"]

    # 播放次数：共用音频统一计数（一对多整套共享）；已提交则解锁。
    remaining, unlocked = _compute_remaining_play(user_id, text, questions, mode, max_play)

    return jsonify(code=0, data={
        "text": {
            "id": text.id,
            "title": text.title,
            "instruction": text.instruction,
            "question_type": text.question_type,
        },
        "audio_url": _audio_url(text),
        "audio_status": text.audio_status,
        "max_play": max_play,
        "remaining_play": remaining,
        "unlimited": unlocked,   # 错题复盘或已提交 -> 无限回放
        "questions": [q.to_dict(hide_answer=True) for q in questions],
    })


def _compute_remaining_play(user_id, text, questions, mode, max_play):
    """计算剩余播放次数与是否无限。

    规则：
    - 错题复盘 mode=review：无限回放。
    - 该套题目已全部提交（存在练习记录）：解锁无限回放。
    - 否则：整套题共享 max_play 次，已消耗次数取该套题记录中的最大 play_count。
    """
    if mode == "review":
        return max_play, True

    # 是否已提交（本套题存在任一练习记录即视为已作答过一次）
    submitted = UserPracticeRecord.query.filter(
        UserPracticeRecord.user_id == user_id,
        UserPracticeRecord.text_id == text.id,
    ).first()
    if submitted:
        return max_play, True  # 提交后解锁无限回放

    # 未提交：从会话中读取已消耗播放次数（跨刷新保留）
    consumed = session.get(f"play_{text.id}", 0)
    remaining = max(0, max_play - consumed)
    return remaining, False


@student_bp.route("/api/practice/<int:text_id>/play", methods=["POST"])
@student_required
def consume_play(text_id):
    """记录一次有效播放并返回剩余次数。

    规则：仅有效播放计入；刷新不重置（存 session）；错题复盘不限制。
    场景7：超限拦截，返回 429。
    """
    text = db.session.get(ListeningText, text_id)
    if not text:
        return jsonify(code=1, msg="听力素材不存在"), 404

    mode = request.args.get("mode", "practice")
    user_id = session["user_id"]
    max_play = current_app.config["MAX_PLAY_COUNT"]

    # 复盘或已提交 -> 无限
    submitted = UserPracticeRecord.query.filter_by(
        user_id=user_id, text_id=text_id
    ).first()
    if mode == "review" or submitted:
        return jsonify(code=0, data={"remaining": max_play, "unlimited": True})

    key = f"play_{text_id}"
    consumed = session.get(key, 0)
    if consumed >= max_play:
        return jsonify(code=2, msg="播放次数已用完", data={"remaining": 0}), 429

    consumed += 1
    session[key] = consumed
    remaining = max(0, max_play - consumed)
    return jsonify(code=0, data={"remaining": remaining, "unlimited": False})


# ---------------- 作答提交 ----------------
@student_bp.route("/api/practice/<int:text_id>/submit", methods=["POST"])
@student_required
def submit_practice(text_id):
    """提交整套题目答案，批量入库练习记录，错题自动归集。"""
    text = db.session.get(ListeningText, text_id)
    if not text:
        return jsonify(code=1, msg="听力素材不存在"), 404

    data = request.get_json(silent=True) or {}
    answers = data.get("answers", {})       # {question_id: "A"}
    duration = int(data.get("duration") or 0)
    is_review = bool(data.get("is_review"))
    play_count = session.get(f"play_{text_id}", 0)

    user_id = session["user_id"]
    questions = [q for q in text.questions if q.enabled]
    if not questions:
        return jsonify(code=1, msg="无可提交题目"), 404

    results = []
    total = len(questions)
    correct_cnt = 0

    for q in questions:
        user_ans = (answers.get(str(q.id)) or "").strip().upper() or None
        is_correct = (user_ans == q.correct_answer)
        if is_correct:
            correct_cnt += 1

        record = UserPracticeRecord(
            user_id=user_id,
            text_id=text_id,
            question_id=q.id,
            user_answer=user_ans,
            correct_answer=q.correct_answer,
            is_correct=is_correct,
            play_count=play_count,
            duration=duration,
            is_error=not is_correct,
            is_corrected=False,
        )
        db.session.add(record)
        db.session.flush()  # 拿到 record.id

        # 错题自动归集：答错或未作答
        if not is_correct:
            _upsert_error_book(user_id, q.id, record.id)
        elif is_review:
            # 复盘做对 -> 标记订正
            _mark_corrected(user_id, q.id)

        results.append({
            "question_id": q.id,
            "user_answer": user_ans,
            "correct_answer": q.correct_answer,
            "is_correct": is_correct,
            "analysis": q.analysis,
        })

    db.session.commit()

    # 提交后清除该套题的播放计数会话（后续解锁无限回放）
    session.pop(f"play_{text_id}", None)

    return jsonify(code=0, msg="提交成功", data={
        "total": total,
        "correct": correct_cnt,
        "score_rate": round(correct_cnt / total * 100, 1) if total else 0,
        "results": results,
    })


def _upsert_error_book(user_id, question_id, record_id):
    """错题入库：已存在则叠加错误次数、更新时间；不重复冗余存储。"""
    eb = UserErrorBook.query.filter_by(user_id=user_id, question_id=question_id).first()
    now = datetime.now()
    if eb:
        eb.error_count += 1
        eb.last_error_at = now
        eb.record_id = record_id
        eb.is_corrected = False   # 再次做错 -> 重置为未订正
        eb.corrected_at = None
        eb.status = "active"
    else:
        eb = UserErrorBook(
            user_id=user_id, question_id=question_id, record_id=record_id,
            first_error_at=now, last_error_at=now, error_count=1,
            status="active",
        )
        db.session.add(eb)


def _mark_corrected(user_id, question_id):
    eb = UserErrorBook.query.filter_by(
        user_id=user_id, question_id=question_id, status="active"
    ).first()
    if eb and not eb.is_corrected:
        eb.is_corrected = True
        eb.corrected_at = datetime.now()


# ---------------- 个人中心：练习记录与统计 ----------------
@student_bp.route("/api/records", methods=["GET"])
@student_required
def my_records():
    """练习历史，按时间倒序，按题目聚合展示可回溯。"""
    user_id = session["user_id"]
    page = int(request.args.get("page", 1))
    size = int(request.args.get("size", 20))

    q = UserPracticeRecord.query.filter_by(user_id=user_id).order_by(
        UserPracticeRecord.created_at.desc()
    )
    pagination = q.paginate(page=page, per_page=size, error_out=False)

    items = []
    for r in pagination.items:
        question = db.session.get(ListeningQuestion, r.question_id)
        text = db.session.get(ListeningText, r.text_id)
        items.append({
            "id": r.id,
            "text_id": r.text_id,
            "text_title": text.title if text else "(已删除)",
            "question_id": r.question_id,
            "stem": question.stem if question else "(已删除)",
            "user_answer": r.user_answer,
            "correct_answer": r.correct_answer,
            "is_correct": r.is_correct,
            "duration": r.duration,
            "play_count": r.play_count,
            "created_at": r.created_at.strftime("%Y-%m-%d %H:%M"),
        })
    return jsonify(code=0, data={
        "items": items,
        "total": pagination.total,
        "page": page,
        "size": size,
    })


@student_bp.route("/api/stats", methods=["GET"])
@student_required
def my_stats():
    """个人练习统计：总做题量、正确率、本周练习次数、错题数量。"""
    user_id = session["user_id"]

    total = UserPracticeRecord.query.filter_by(user_id=user_id).count()
    correct = UserPracticeRecord.query.filter_by(user_id=user_id, is_correct=True).count()

    week_ago = datetime.now() - timedelta(days=7)
    week_cnt = UserPracticeRecord.query.filter(
        UserPracticeRecord.user_id == user_id,
        UserPracticeRecord.created_at >= week_ago,
    ).count()

    error_cnt = UserErrorBook.query.filter_by(
        user_id=user_id, status="active"
    ).count()
    uncorrected = UserErrorBook.query.filter_by(
        user_id=user_id, status="active", is_corrected=False
    ).count()

    return jsonify(code=0, data={
        "total": total,
        "correct": correct,
        "accuracy": round(correct / total * 100, 1) if total else 0,
        "week_count": week_cnt,
        "error_count": error_cnt,
        "uncorrected_count": uncorrected,
    })


# ---------------- 错题本 ----------------
@student_bp.route("/api/errorbook", methods=["GET"])
@student_required
def error_book():
    """错题列表，关联原题信息，支持按学段/难度/题型/订正状态筛选。"""
    user_id = session["user_id"]
    grade = request.args.get("grade")
    difficulty = request.args.get("difficulty")
    corrected = request.args.get("corrected")  # "1"/"0"

    ebs = UserErrorBook.query.filter_by(user_id=user_id, status="active").order_by(
        UserErrorBook.last_error_at.desc()
    ).all()

    items = []
    for eb in ebs:
        if corrected == "1" and not eb.is_corrected:
            continue
        if corrected == "0" and eb.is_corrected:
            continue
        question = db.session.get(ListeningQuestion, eb.question_id)
        if not question:
            continue
        text = db.session.get(ListeningText, question.text_id)
        if not text:
            continue
        if grade and text.grade != grade:
            continue
        if difficulty and text.difficulty != difficulty:
            continue
        items.append({
            "id": eb.id,
            "question_id": eb.question_id,
            "text_id": text.id,
            "text_title": text.title,
            "grade": text.grade,
            "difficulty": text.difficulty,
            "question_type": text.question_type,
            "stem": question.stem,
            "error_count": eb.error_count,
            "is_corrected": eb.is_corrected,
            "first_error_at": eb.first_error_at.strftime("%Y-%m-%d %H:%M"),
            "last_error_at": eb.last_error_at.strftime("%Y-%m-%d %H:%M"),
        })
    return jsonify(code=0, data=items)


@student_bp.route("/api/errorbook/question/<int:qid>", methods=["GET"])
@student_required
def error_question_detail(qid):
    """错题重做：返回完整原题信息（复盘场景解除播放限制）。"""
    question = db.session.get(ListeningQuestion, qid)
    if not question:
        return jsonify(code=1, msg="题目不存在"), 404
    text = db.session.get(ListeningText, question.text_id)
    ensure_audio_available(text)
    return jsonify(code=0, data={
        "text": {"id": text.id, "title": text.title},
        "audio_url": _audio_url(text),
        "question": question.to_dict(hide_answer=True),
        "unlimited": True,  # 错题复盘无限回放
    })


@student_bp.route("/api/errorbook/<int:eb_id>", methods=["DELETE"])
@student_required
def remove_error(eb_id):
    user_id = session["user_id"]
    eb = UserErrorBook.query.filter_by(id=eb_id, user_id=user_id).first()
    if not eb:
        return jsonify(code=1, msg="错题不存在"), 404
    eb.status = "removed"
    db.session.commit()
    return jsonify(code=0, msg="已移除")


@student_bp.route("/api/errorbook/clear", methods=["POST"])
@student_required
def clear_errors():
    user_id = session["user_id"]
    UserErrorBook.query.filter_by(user_id=user_id, status="active").update(
        {"status": "removed"}
    )
    db.session.commit()
    return jsonify(code=0, msg="已清空错题本")
