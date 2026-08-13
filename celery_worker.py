"""Celery worker 启动入口。
用法： celery -A celery_worker.celery_app worker --loglevel=info
"""
from app import create_app
from app.extensions import celery_app

# 创建 Flask 应用以完成 Celery 与配置/上下文的绑定
flask_app = create_app()

# 确保任务模块被导入注册
import app.services.audio_service  # noqa: E402,F401

__all__ = ["celery_app"]
