"""首次安装向导蓝图。

系统未安装时（无 install.lock），全站被守卫重定向到 /install。向导收集：
数据库连接信息、是否启用真实微信登录（含 AppID/Secret）、管理员账号、可选教师账号。
提交后：测连 -> 写 .env -> 建表建账号 -> 写 wechat_config.json -> 写 install.lock，
最后提示用户重启 Flask 服务以加载新数据库配置。
"""
from flask import (
    Blueprint, request, jsonify, render_template, redirect, url_for,
    current_app,
)

from ..services import install_service, wechat_service

install_bp = Blueprint("install", __name__)


@install_bp.route("/install")
def install_page():
    if install_service.is_installed():
        return redirect(url_for("auth.login_page"))
    return render_template("install.html")


@install_bp.route("/api/install/test-db", methods=["POST"])
def test_db():
    if install_service.is_installed():
        return jsonify(code=1, msg="系统已初始化"), 400
    data = request.get_json(silent=True) or {}
    ok, msg = install_service.test_connection(
        host=(data.get("host") or "").strip(),
        port=(data.get("port") or "3306"),
        user=(data.get("user") or "").strip(),
        password=data.get("password") or "",
        dbname=(data.get("dbname") or "").strip(),
    )
    return jsonify(code=0 if ok else 1, msg=msg)


@install_bp.route("/api/install", methods=["POST"])
def do_install():
    if install_service.is_installed():
        return jsonify(code=1, msg="系统已初始化，如需重装请删除项目根目录的 install.lock"), 400

    data = request.get_json(silent=True) or {}
    db_conf = {
        "host": (data.get("db_host") or "").strip(),
        "port": (data.get("db_port") or "3306"),
        "user": (data.get("db_user") or "").strip(),
        "password": data.get("db_password") or "",
        "dbname": (data.get("db_name") or "").strip(),
    }
    # ---- 校验：数据库 ----
    if not db_conf["host"] or not db_conf["user"] or not db_conf["dbname"]:
        return jsonify(code=1, msg="数据库地址、账号、库名不能为空"), 400

    # ---- 校验：管理员 ----
    admin_username = (data.get("admin_username") or "").strip()
    admin_password = data.get("admin_password") or ""
    if not admin_username or not admin_password:
        return jsonify(code=1, msg="管理员账号和密码不能为空"), 400
    if len(admin_password) < 6:
        return jsonify(code=1, msg="管理员密码至少 6 位"), 400
    admin = {
        "username": admin_username,
        "password": admin_password,
        "nickname": (data.get("admin_nickname") or "").strip() or "系统管理员",
    }

    # ---- 校验：可选教师 ----
    teacher = None
    if data.get("add_teacher"):
        t_username = (data.get("teacher_username") or "").strip()
        t_password = data.get("teacher_password") or ""
        if not t_username or not t_password:
            return jsonify(code=1, msg="已选择添加教师，教师账号和密码不能为空"), 400
        if len(t_password) < 6:
            return jsonify(code=1, msg="教师密码至少 6 位"), 400
        teacher = {
            "username": t_username,
            "password": t_password,
            "nickname": (data.get("teacher_nickname") or "").strip() or t_username,
        }

    # ---- 校验：微信 ----
    wx_enabled = bool(data.get("wechat_enabled"))
    wx_cfg = {
        "enabled": wx_enabled,
        "appid": (data.get("wechat_appid") or "").strip(),
        "secret": (data.get("wechat_secret") or "").strip(),
        "redirect_uri": (data.get("wechat_redirect_uri") or "").strip(),
        "scope": (data.get("wechat_scope") or "snsapi_userinfo").strip() or "snsapi_userinfo",
    }
    if wx_enabled and (not wx_cfg["appid"] or not wx_cfg["secret"]):
        return jsonify(code=1, msg="已启用微信登录，AppID 和 Secret 不能为空"), 400
    if wx_enabled and not wx_cfg["redirect_uri"]:
        # 给一个占位默认，真实部署需改为公网域名
        wx_cfg["redirect_uri"] = request.host_url.rstrip("/") + "/api/auth/wechat/callback"

    # ---- 执行安装 ----
    ok, msg = install_service.test_connection(**db_conf)
    if not ok:
        return jsonify(code=1, msg=f"数据库测试失败：{msg}"), 400
    try:
        install_service.write_env(db_conf)
        install_service.create_tables_and_accounts(db_conf, admin, teacher)
        wechat_service.write_config(wx_cfg)
        install_service.write_lock({
            "db_name": db_conf["dbname"],
            "db_host": db_conf["host"],
            "wechat_enabled": wx_enabled,
            "admin_username": admin["username"],
            "teacher_added": bool(teacher),
        })
    except ValueError as exc:
        # 业务校验类错误（账号重复等）：未写 lock，可重试
        return jsonify(code=1, msg=str(exc)), 400
    except Exception as exc:  # noqa: BLE001
        current_app.logger.exception("安装失败")
        return jsonify(code=1, msg=f"安装失败：{exc}"), 500

    return jsonify(code=0, msg="初始化完成，请重启 Flask 服务后使用新配置登录")
