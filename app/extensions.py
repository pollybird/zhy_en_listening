"""Flask 扩展实例：集中定义，避免循环导入。"""
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from celery import Celery

db = SQLAlchemy()
migrate = Migrate()

# Celery 实例在 app 工厂中完成与 Flask 配置的绑定
celery_app = Celery(__name__)
