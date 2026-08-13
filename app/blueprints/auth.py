"""认证蓝图：微信登录（真实 OAuth + 本地模拟）、教师/管理员账号密码登录、登出。

真实微信网页授权已接入（见 wechat_* 路由与 app/services/wechat_service.py）：
AppID/Secret 等放在项目根目录独立文件 wechat_config.json，便于生产手工修改。
未启用（enabled=false 或未填 AppID/Secret）时，学生端回退到本地模拟登录。
"""
import secrets
from datetime import datetime, timedelta

from flask import (
    Blueprint, request, jsonify, render_template, redirect, url_for, session,
    current_app,
)
from werkzeug.security import check_password_hash

from ..extensions import db
from ..models import User, Role
from ..services.auth_service import login_user, logout_user
from ..services import wechat_service

auth_bp = Blueprint("auth", __name__)


# ---------------- 页面 ----------------
@auth_bp.route("/")
def index():
    """根路径：按角色分流。"""
    role = session.get("role")
    if role == Role.ADMIN:
        return redirect(url_for("admin.dashboard"))
    if role == Role.TEACHER:
        return redirect(url_for("teacher.dashboard"))
    if role == Role.STUDENT:
        return redirect(url_for("student.practice_list"))
    return redirect(url_for("auth.login_page"))


@auth_bp.route("/login")
def login_page():
    """登录页：学生模拟微信登录 + 教师账号密码登录入口。"""
    return render_template("login.html")


# ---------------- 学生：模拟微信快捷登录 ----------------
@auth_bp.route("/api/auth/wechat_mock", methods=["POST"])
def wechat_mock_login():
    """模拟微信快捷登录。

    真实场景由微信返回 openid + 昵称；此处用前端传入的模拟 openid/昵称代替。
    首次登录自动注册为学生角色；非首次通过 openid 识别直接登录。
    """
    data = request.get_json(silent=True) or {}
    openid = (data.get("openid") or "").strip()
    nickname = (data.get("nickname") or "").strip() or "微信同学"

    if not openid:
        # 未提供则生成一个演示 openid，便于本地体验
        openid = "mock_" + datetime.now().strftime("%Y%m%d%H%M%S")

    user = User.query.filter_by(openid=openid).first()
    if not user:
        user = User(openid=openid, nickname=nickname, role=Role.STUDENT)
        db.session.add(user)
        current_app.logger.info(f"微信首次登录自动注册 openid={openid}")
    else:
        # 保留练习记录，仅更新昵称与登录时间
        if nickname:
            user.nickname = nickname
    user.last_login_at = datetime.now()
    db.session.commit()

    login_user(user)
    return jsonify(code=0, msg="登录成功", data=user.to_dict())


def wechat_oauth_login(code: str) -> User:
    """真实微信网页授权登录：用 code 换 openid/用户信息，落库并返回 User。

    流程：code -> access_token + openid -> (可选)userinfo -> upsert 用户。
    首次登录自动注册为学生角色；已存在用户按 openid 识别并更新资料。
    """
    token = wechat_service.exchange_code(code)
    openid = token.get("openid")
    if not openid:
        raise wechat_service.WechatError("微信未返回 openid")

    nickname, avatar = None, None
    # 仅当拿到 access_token 且授权作用域含用户信息时才拉取资料
    scope = (token.get("scope") or "")
    if token.get("access_token") and "snsapi_userinfo" in scope:
        try:
            info = wechat_service.fetch_userinfo(token["access_token"], openid)
            nickname = (info.get("nickname") or "").strip() or None
            avatar = (info.get("headimgurl") or "").strip() or None
        except wechat_service.WechatError:
            current_app.logger.warning("拉取微信用户资料失败，仅用 openid 登录", exc_info=True)

    user = User.query.filter_by(openid=openid).first()
    if not user:
        user = User(openid=openid, nickname=nickname or "微信同学",
                    avatar=avatar, role=Role.STUDENT)
        db.session.add(user)
        current_app.logger.info(f"微信 OAuth 首次登录自动注册 openid={openid}")
    else:
        if nickname:
            user.nickname = nickname
        if avatar:
            user.avatar = avatar
    user.last_login_at = datetime.now()
    db.session.commit()
    return user


@auth_bp.route("/api/auth/wechat/config", methods=["GET"])
def wechat_config():
    """供前端判断是否展示"真实微信登录"入口。"""
    return jsonify(code=0, data={"enabled": wechat_service.is_enabled()})


@auth_bp.route("/api/auth/wechat/authorize", methods=["GET"])
def wechat_authorize():
    """生成授权跳转地址；用 state 防 CSRF（存入 session 供回调校验）。"""
    if not wechat_service.is_enabled():
        return jsonify(code=1, msg="微信登录未启用"), 400
    state = secrets.token_urlsafe(16)
    session["wx_oauth_state"] = state
    try:
        url = wechat_service.build_authorize_url(state)
    except wechat_service.WechatError as exc:
        return jsonify(code=1, msg=str(exc)), 400
    # 直接 302 跳转到微信授权页
    return redirect(url)


@auth_bp.route("/api/auth/wechat/callback", methods=["GET"])
def wechat_callback():
    """微信授权回调：校验 state -> code 换用户信息 -> 登录 -> 跳转学生首页。"""
    code = request.args.get("code")
    state = request.args.get("state")
    expected = session.pop("wx_oauth_state", None)
    if not code:
        return redirect(url_for("auth.login_page") + "?wx_error=用户取消或授权失败")
    if not expected or state != expected:
        return redirect(url_for("auth.login_page") + "?wx_error=state校验失败，请重试")
    try:
        user = wechat_oauth_login(code)
    except wechat_service.WechatError as exc:
        current_app.logger.warning(f"微信登录失败：{exc}")
        return redirect(url_for("auth.login_page") + f"?wx_error={exc}")
    login_user(user)
    return redirect(url_for("student.practice_list"))


# ---------------- 教师：账号密码登录 ----------------
@auth_bp.route("/api/auth/teacher_login", methods=["POST"])
def teacher_login():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""

    user = User.query.filter_by(username=username, role=Role.TEACHER).first()
    if not user or not user.password_hash or not check_password_hash(user.password_hash, password):
        return jsonify(code=1, msg="账号或密码错误"), 400

    user.last_login_at = datetime.now()
    db.session.commit()
    login_user(user)
    return jsonify(code=0, msg="登录成功", data=user.to_dict())


# ---------------- 管理员：账号密码登录（独立入口）----------------
@auth_bp.route("/api/auth/admin_login", methods=["POST"])
def admin_login():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""

    user = User.query.filter_by(username=username, role=Role.ADMIN).first()
    if not user or not user.password_hash or not check_password_hash(user.password_hash, password):
        return jsonify(code=1, msg="账号或密码错误"), 400

    user.last_login_at = datetime.now()
    db.session.commit()
    login_user(user)
    return jsonify(code=0, msg="登录成功", data=user.to_dict())


@auth_bp.route("/api/auth/logout", methods=["POST"])
def logout():
    logout_user()
    return jsonify(code=0, msg="已退出登录")


@auth_bp.route("/logout")
def logout_get():
    logout_user()
    return redirect(url_for("auth.login_page"))


# 会话有效期（登录状态持久化）
@auth_bp.before_app_request
def _make_session_permanent():
    session.permanent = True
    current_app.permanent_session_lifetime = timedelta(days=7)
