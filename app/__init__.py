"""应用工厂：创建并配置 Flask 应用、扩展、蓝图、Celery。"""
import os
import logging
from logging.handlers import RotatingFileHandler

from flask import Flask, jsonify

from config import Config
from .extensions import db, migrate, celery_app


def create_app(config_class=Config):
    app = Flask(__name__, instance_relative_config=False)
    app.config.from_object(config_class)

    # 确保运行时目录存在
    os.makedirs(app.config["AUDIO_CACHE_DIR"], exist_ok=True)
    os.makedirs(app.config["UPLOAD_DIR"], exist_ok=True)
    os.makedirs(os.path.join(app.root_path, "..", "instance"), exist_ok=True)

    _init_extensions(app)
    _init_logging(app)
    _register_blueprints(app)
    _register_error_handlers(app)
    _register_install_guard(app)
    _register_context(app)

    return app


def _init_extensions(app):
    db.init_app(app)
    migrate.init_app(app, db)
    init_celery(app)


def init_celery(app):
    """将 Celery 与 Flask 配置绑定，并让任务在应用上下文中执行。"""
    celery_app.conf.update(
        broker_url=app.config["CELERY_BROKER_URL"],
        result_backend=app.config["CELERY_RESULT_BACKEND"],
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="Asia/Shanghai",
        enable_utc=False,
    )

    class ContextTask(celery_app.Task):
        def __call__(self, *args, **kwargs):
            with app.app_context():
                try:
                    return self.run(*args, **kwargs)
                finally:
                    # 每个任务结束后清理 session，避免长驻 worker 读到过期快照
                    db.session.remove()

    celery_app.Task = ContextTask
    return celery_app


def _init_logging(app):
    log_dir = os.path.join(app.root_path, "..", "instance")
    os.makedirs(log_dir, exist_ok=True)
    handler = RotatingFileHandler(
        os.path.join(log_dir, "app.log"), maxBytes=2 * 1024 * 1024, backupCount=5,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    ))
    handler.setLevel(logging.INFO)
    app.logger.addHandler(handler)
    app.logger.setLevel(logging.INFO)


def _register_blueprints(app):
    from .blueprints.auth import auth_bp
    from .blueprints.teacher import teacher_bp
    from .blueprints.student import student_bp
    from .blueprints.media import media_bp
    from .blueprints.admin import admin_bp
    from .blueprints.install import install_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(teacher_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(media_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(install_bp)


def _register_error_handlers(app):
    @app.errorhandler(404)
    def not_found(e):
        return jsonify(code=404, msg="资源不存在"), 404

    @app.errorhandler(403)
    def forbidden(e):
        return jsonify(code=403, msg="无访问权限"), 403

    @app.errorhandler(500)
    def server_error(e):
        app.logger.exception("服务器内部错误")
        return jsonify(code=500, msg="服务器内部错误"), 500


def _register_install_guard(app):
    """未安装时（无 install.lock）将全站请求引导至 /install。

    白名单：安装向导页与接口、静态资源、favicon。API 请求返回 JSON 503，
    页面请求 302 到 /install。必须在访问日志之前生效，避免未装机触达数据库。
    """
    from flask import request, redirect, jsonify
    from .services import install_service

    ALLOW_PREFIXES = ("/install", "/api/install", "/static", "/favicon")

    @app.before_request
    def _guard():
        if install_service.is_installed():
            return None
        path = request.path or "/"
        if any(path.startswith(p) for p in ALLOW_PREFIXES):
            return None
        if path.startswith("/api") or request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify(code=503, msg="系统未初始化，请先完成安装"), 503
        return redirect("/install")


def _register_context(app):
    @app.context_processor
    def inject_globals():
        from flask import session
        return {
            "current_user_id": session.get("user_id"),
            "current_role": session.get("role"),
            "current_nickname": session.get("nickname"),
        }

    _register_access_log(app)


def _register_access_log(app):
    """记录页面级 PV 访问日志，供管理员统计系统访问量。

    仅记录页面 GET 且响应成功（<400）的请求，排除静态资源、API、媒体与登录页轮询等噪声。
    """
    from flask import request, session

    SKIP_PREFIXES = ("/static", "/api", "/media", "/favicon")

    @app.after_request
    def _log_pv(response):
        try:
            from .services import install_service
            if not install_service.is_installed():
                return response  # 未安装时数据库不可用，跳过写库
            if request.method != "GET":
                return response
            path = request.path or "/"
            if any(path.startswith(p) for p in SKIP_PREFIXES):
                return response
            if response.status_code >= 400:
                return response
            from .extensions import db
            from .models import AccessLog
            db.session.add(AccessLog(
                user_id=session.get("user_id"),
                role=session.get("role"),
                path=path[:255],
            ))
            db.session.commit()
        except Exception:
            db.session.rollback()
            app.logger.exception("访问日志记录失败")
        return response
