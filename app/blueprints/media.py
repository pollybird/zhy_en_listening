"""媒体蓝图：音频与图片文件的受控访问。

- 音频：仅登录用户可访问（禁止未登录用户获取听力资源）。
- 图片：选项图片，登录用户可访问。
"""
import os

from flask import Blueprint, send_from_directory, abort, session, current_app

media_bp = Blueprint("media", __name__)


@media_bp.route("/media/audio/<path:filename>")
def get_audio(filename):
    # 安全性需求：音频文件仅授权访问
    if not session.get("user_id"):
        abort(403)
    audio_dir = current_app.config["AUDIO_CACHE_DIR"]
    safe = os.path.basename(filename)  # 防目录穿越
    if not os.path.exists(os.path.join(audio_dir, safe)):
        abort(404)
    return send_from_directory(audio_dir, safe, mimetype="audio/ogg")


@media_bp.route("/media/upload/<path:filename>")
def get_upload(filename):
    if not session.get("user_id"):
        abort(403)
    upload_dir = current_app.config["UPLOAD_DIR"]
    safe = os.path.basename(filename)
    if not os.path.exists(os.path.join(upload_dir, safe)):
        abort(404)
    return send_from_directory(upload_dir, safe)
