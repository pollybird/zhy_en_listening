"""认证与权限工具：会话管理、角色装饰器。"""
from functools import wraps

from flask import session, redirect, url_for, jsonify, request

from ..models import User, Role


def login_user(user: User):
    """写入登录会话，持久化免重复登录。"""
    session.permanent = True
    session["user_id"] = user.id
    session["role"] = user.role
    session["nickname"] = user.nickname


def logout_user():
    session.clear()


def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    return User.query.get(uid)


def _wants_json():
    return request.path.startswith("/api") or request.is_json or \
        request.headers.get("X-Requested-With") == "XMLHttpRequest"


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            if _wants_json():
                return jsonify(code=401, msg="请先登录"), 401
            return redirect(url_for("auth.login_page"))
        return fn(*args, **kwargs)
    return wrapper


def role_required(role):
    """角色权限校验装饰器（权限隔离）。"""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not session.get("user_id"):
                if _wants_json():
                    return jsonify(code=401, msg="请先登录"), 401
                return redirect(url_for("auth.login_page"))
            if session.get("role") != role:
                if _wants_json():
                    return jsonify(code=403, msg="无访问权限"), 403
                return jsonify(code=403, msg="无访问权限"), 403
            return fn(*args, **kwargs)
        return wrapper
    return decorator


teacher_required = role_required(Role.TEACHER)
student_required = role_required(Role.STUDENT)
admin_required = role_required(Role.ADMIN)
