"""应用配置：从环境变量读取，集中管理数据库、Celery、目录等配置。"""
import os
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


def _abs(path: str) -> str:
    """将相对项目根目录的路径转为绝对路径。"""
    if os.path.isabs(path):
        return path
    return os.path.join(BASE_DIR, path)


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-key")

    # ---- 数据库 ----
    DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
    DB_PORT = os.getenv("DB_PORT", "3306")
    DB_USER = os.getenv("DB_USER", "root")
    DB_PASSWORD = os.getenv("DB_PASSWORD", "")
    DB_NAME = os.getenv("DB_NAME", "enlistening")

    SQLALCHEMY_DATABASE_URI = (
        f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
        "?charset=utf8mb4"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 280}

    # ---- Celery ----
    CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://127.0.0.1:6379/1")
    CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/2")

    # ---- 目录 ----
    AUDIO_CACHE_DIR = _abs(os.getenv("AUDIO_CACHE_DIR", "instance/audio_cache"))
    UPLOAD_DIR = _abs(os.getenv("UPLOAD_DIR", "instance/uploads"))

    # ---- 业务规则 ----
    MAX_PLAY_COUNT = int(os.getenv("MAX_PLAY_COUNT", "2"))
    ALLOWED_IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp"}
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 单次上传上限 16MB

    # ---- 微信登录 ----
    # AppID/Secret 等已迁移到项目根目录独立文件 wechat_config.json（便于生产手工修改，
    # 不入库）。读取逻辑见 app/services/wechat_service.py。此处不再从环境变量读取。

    # ---- 音色映射：多角色对话时按角色分配 Edge-TTS 音色 ----
    DEFAULT_VOICE = "en-US-AriaNeural"
    # 男声 / 女声 固定音色：用于按角色标记性别固定分配（A=男、B=女，不受出场顺序影响）
    MALE_VOICE = "en-US-GuyNeural"      # 男声
    FEMALE_VOICE = "en-US-AriaNeural"   # 女声
    # 角色标记 -> 性别映射：奇数位字母(A/C/E...)为男声，偶数位字母(B/D/F...)为女声
    ROLE_GENDER = {
        "a": "male", "c": "male", "e": "male", "g": "male",
        "b": "female", "d": "female", "f": "female", "h": "female",
        "男": "male", "女": "female",
    }
    ROLE_VOICES = [
        "en-US-GuyNeural",      # 男声
        "en-US-AriaNeural",     # 女声
        "en-GB-RyanNeural",     # 英式男声
        "en-GB-SoniaNeural",    # 英式女声
        "en-US-JennyNeural",
        "en-AU-WilliamNeural",
    ]
