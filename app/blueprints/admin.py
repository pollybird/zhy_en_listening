"""管理员后台蓝图：教师账户增删查改 + 全局统计看板。

统计维度：
- 系统访问量：总 PV / 今日 PV / 近7日 PV / 活跃用户数（近7日有访问）。
- 内容规模：原文数、题目数、启用题目数。
- 作答量：练习记录总数、今日作答、错题数。
- 教师工作量：各教师创建的原文数与题目数（按 creator_id 归集）。
"""
from datetime import datetime, date, timedelta

from flask import Blueprint, request, jsonify, render_template
from werkzeug.security import generate_password_hash

from ..extensions import db
from ..models import (
    User, Role, ListeningText, ListeningQuestion,
    UserPracticeRecord, UserErrorBook, AccessLog,
)
from ..services.auth_service import admin_required

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


# ---------------- 页面 ----------------
@admin_bp.route("/login")
def login_page():
    """教师/管理员后台登录页（与学生登录入口分离，无需登录即可访问）。"""
    return render_template("admin/login.html")


@admin_bp.route("/")
@admin_required
def dashboard():
    return render_template("admin/dashboard.html")


@admin_bp.route("/teachers")
@admin_required
def teachers_page():
    return render_template("admin/teachers.html")


# ---------------- 教师账户 CRUD ----------------
@admin_bp.route("/api/teachers", methods=["GET"])
@admin_required
def list_teachers():
    """教师列表，附带每位教师的工作量（原文数/题目数）。"""
    keyword = (request.args.get("keyword") or "").strip()
    q = User.query.filter_by(role=Role.TEACHER)
    if keyword:
        q = q.filter(
            (User.username.like(f"%{keyword}%")) | (User.nickname.like(f"%{keyword}%"))
        )
    teachers = q.order_by(User.id.asc()).all()

    # 一次性聚合工作量，避免 N+1
    text_counts = dict(
        db.session.query(ListeningText.creator_id, db.func.count(ListeningText.id))
        .group_by(ListeningText.creator_id).all()
    )
    q_counts = dict(
        db.session.query(ListeningQuestion.creator_id, db.func.count(ListeningQuestion.id))
        .group_by(ListeningQuestion.creator_id).all()
    )

    items = []
    for t in teachers:
        items.append({
            "id": t.id,
            "username": t.username,
            "nickname": t.nickname,
            "text_count": int(text_counts.get(t.id, 0)),
            "question_count": int(q_counts.get(t.id, 0)),
            "last_login_at": t.last_login_at.strftime("%Y-%m-%d %H:%M") if t.last_login_at else None,
            "created_at": t.created_at.strftime("%Y-%m-%d %H:%M") if t.created_at else None,
        })
    return jsonify(code=0, data=items)


@admin_bp.route("/api/teachers", methods=["POST"])
@admin_required
def create_teacher():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    nickname = (data.get("nickname") or "").strip() or username

    if not username or not password:
        return jsonify(code=1, msg="账号和密码不能为空"), 400
    if len(password) < 6:
        return jsonify(code=1, msg="密码至少 6 位"), 400
    if User.query.filter_by(username=username).first():
        return jsonify(code=1, msg="账号已存在"), 400

    teacher = User(
        username=username,
        password_hash=generate_password_hash(password),
        nickname=nickname,
        role=Role.TEACHER,
    )
    db.session.add(teacher)
    db.session.commit()
    return jsonify(code=0, msg="教师创建成功", data={"id": teacher.id})


@admin_bp.route("/api/teachers/<int:tid>", methods=["PUT"])
@admin_required
def update_teacher(tid):
    """修改教师昵称 / 重置密码（密码留空则不改）。"""
    teacher = User.query.filter_by(id=tid, role=Role.TEACHER).first()
    if not teacher:
        return jsonify(code=1, msg="教师不存在"), 404

    data = request.get_json(silent=True) or {}
    nickname = (data.get("nickname") or "").strip()
    password = data.get("password")

    if nickname:
        teacher.nickname = nickname
    if password:
        if len(password) < 6:
            return jsonify(code=1, msg="密码至少 6 位"), 400
        teacher.password_hash = generate_password_hash(password)
    db.session.commit()
    return jsonify(code=0, msg="已更新")


@admin_bp.route("/api/teachers/<int:tid>", methods=["DELETE"])
@admin_required
def delete_teacher(tid):
    """删除教师账户。其创建的原文/题目保留，仅解除归属（creator_id 置空）。"""
    teacher = User.query.filter_by(id=tid, role=Role.TEACHER).first()
    if not teacher:
        return jsonify(code=1, msg="教师不存在"), 404

    ListeningText.query.filter_by(creator_id=tid).update({"creator_id": None})
    ListeningQuestion.query.filter_by(creator_id=tid).update({"creator_id": None})
    db.session.delete(teacher)
    db.session.commit()
    return jsonify(code=0, msg="教师账户已删除（其内容保留）")


# ---------------- 全局统计看板 ----------------
@admin_bp.route("/api/stats/overview", methods=["GET"])
@admin_required
def stats_overview():
    today_start = datetime.combine(date.today(), datetime.min.time())
    week_ago = datetime.now() - timedelta(days=7)

    # 访问量
    total_pv = AccessLog.query.count()
    today_pv = AccessLog.query.filter(AccessLog.created_at >= today_start).count()
    week_pv = AccessLog.query.filter(AccessLog.created_at >= week_ago).count()
    active_users = db.session.query(
        db.func.count(db.func.distinct(AccessLog.user_id))
    ).filter(AccessLog.created_at >= week_ago, AccessLog.user_id.isnot(None)).scalar() or 0

    # 用户规模
    teacher_count = User.query.filter_by(role=Role.TEACHER).count()
    student_count = User.query.filter_by(role=Role.STUDENT).count()

    # 内容规模
    text_count = ListeningText.query.count()
    question_count = ListeningQuestion.query.count()
    enabled_question_count = ListeningQuestion.query.filter_by(enabled=True).count()

    # 作答量
    answer_count = UserPracticeRecord.query.count()
    today_answer = UserPracticeRecord.query.filter(
        UserPracticeRecord.created_at >= today_start
    ).count()
    error_count = UserErrorBook.query.filter_by(status="active").count()

    return jsonify(code=0, data={
        "access": {
            "total_pv": total_pv,
            "today_pv": today_pv,
            "week_pv": week_pv,
            "active_users": int(active_users),
        },
        "users": {
            "teacher": teacher_count,
            "student": student_count,
        },
        "content": {
            "text": text_count,
            "question": question_count,
            "enabled_question": enabled_question_count,
        },
        "answer": {
            "total": answer_count,
            "today": today_answer,
            "error": error_count,
        },
    })


@admin_bp.route("/api/stats/teacher_workload", methods=["GET"])
@admin_required
def teacher_workload():
    """教师工作量明细：各教师创建的原文数与题目数。"""
    teachers = User.query.filter_by(role=Role.TEACHER).order_by(User.id.asc()).all()
    text_counts = dict(
        db.session.query(ListeningText.creator_id, db.func.count(ListeningText.id))
        .group_by(ListeningText.creator_id).all()
    )
    q_counts = dict(
        db.session.query(ListeningQuestion.creator_id, db.func.count(ListeningQuestion.id))
        .group_by(ListeningQuestion.creator_id).all()
    )

    rows = []
    for t in teachers:
        rows.append({
            "teacher_id": t.id,
            "username": t.username,
            "nickname": t.nickname,
            "text_count": int(text_counts.get(t.id, 0)),
            "question_count": int(q_counts.get(t.id, 0)),
        })
    # 未归属（历史数据 creator_id 为空）
    orphan_texts = int(text_counts.get(None, 0))
    orphan_questions = int(q_counts.get(None, 0))
    return jsonify(code=0, data={
        "rows": rows,
        "unassigned": {
            "text_count": orphan_texts,
            "question_count": orphan_questions,
        },
    })
