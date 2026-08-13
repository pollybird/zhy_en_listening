"""文件上传服务：选项图片保存、校验。"""
import os
import uuid

from flask import current_app
from werkzeug.utils import secure_filename


def _allowed(filename: str) -> bool:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return ext in current_app.config["ALLOWED_IMAGE_EXT"]


def save_image(file_storage):
    """保存上传图片，返回相对文件名；非法文件返回 None。"""
    if not file_storage or not file_storage.filename:
        return None
    if not _allowed(file_storage.filename):
        raise ValueError("不支持的图片格式")

    ext = file_storage.filename.rsplit(".", 1)[-1].lower()
    name = f"{uuid.uuid4().hex}.{ext}"
    upload_dir = current_app.config["UPLOAD_DIR"]
    os.makedirs(upload_dir, exist_ok=True)
    file_storage.save(os.path.join(upload_dir, secure_filename(name)))
    return name


def delete_image(rel_name: str):
    """删除已上传图片文件。"""
    if not rel_name:
        return
    path = os.path.join(current_app.config["UPLOAD_DIR"], os.path.basename(rel_name))
    if os.path.exists(path):
        os.remove(path)
