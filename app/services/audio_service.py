"""音频异步生成与缓存服务（对应需求 3.3）。

- 使用 Edge-TTS 生成标准英文人声，多角色分段合成后用 ffmpeg 拼接为单个 ogg。
- Celery 异步任务，状态机：pending -> generating -> success/failed。
- 失败可重试，文件哈希缓存，防重复生成，缓存清理。
"""
import os
import hashlib
import asyncio
import subprocess
import tempfile
from datetime import datetime

from flask import current_app

from ..extensions import db, celery_app
from ..models import ListeningText, AudioCache, AudioStatus
from .text_parser import parse_segments, assign_voices


def compute_hash(text: str) -> str:
    """计算原文内容哈希（用于防重复生成 / 校验变更）。"""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _file_hash(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


async def _synth_segment(voice: str, text: str, out_path: str):
    """使用 edge-tts 合成单个分段到 mp3 文件。"""
    import edge_tts
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(out_path)


def _run_ffmpeg_concat(part_files, final_ogg):
    """用 ffmpeg 将多个音频分段拼接为单个 ogg（无缝、无空白间隔）。"""
    if len(part_files) == 1:
        # 单段：直接转码为 ogg
        cmd = [
            "ffmpeg", "-y", "-i", part_files[0],
            "-c:a", "libvorbis", "-q:a", "4", final_ogg,
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        return

    # 多段：生成 concat 列表文件，使用 concat demuxer 无缝拼接
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as lf:
        list_path = lf.name
        for p in part_files:
            safe = p.replace("'", "'\\''")
            lf.write(f"file '{safe}'\n")
    try:
        cmd = [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_path,
            "-c:a", "libvorbis", "-q:a", "4", final_ogg,
        ]
        subprocess.run(cmd, check=True, capture_output=True)
    finally:
        if os.path.exists(list_path):
            os.remove(list_path)


def _generate_audio_sync(text_obj: ListeningText):
    """同步执行音频生成核心逻辑；返回 (relative_path, file_size, file_hash)。"""
    cfg = current_app.config
    audio_dir = cfg["AUDIO_CACHE_DIR"]
    os.makedirs(audio_dir, exist_ok=True)

    # 解析分段并分配音色
    segments = parse_segments(text_obj.content)
    if not segments:
        raise ValueError("原文内容为空，无法生成音频")
    assigned = assign_voices(
        segments, cfg["DEFAULT_VOICE"], cfg["ROLE_VOICES"],
        role_gender=cfg.get("ROLE_GENDER"),
        male_voice=cfg.get("MALE_VOICE"),
        female_voice=cfg.get("FEMALE_VOICE"),
    )

    part_files = []
    tmp_dir = tempfile.mkdtemp(prefix="tts_")
    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            for i, (voice, seg_text) in enumerate(assigned):
                part_path = os.path.join(tmp_dir, f"part_{i}.mp3")
                loop.run_until_complete(_synth_segment(voice, seg_text, part_path))
                if not os.path.exists(part_path) or os.path.getsize(part_path) == 0:
                    raise RuntimeError(f"分段 {i} 音频生成为空（可能网络异常）")
                part_files.append(part_path)
        finally:
            loop.close()

        final_name = f"text_{text_obj.id}.ogg"
        final_path = os.path.join(audio_dir, final_name)
        _run_ffmpeg_concat(part_files, final_path)

        if not os.path.exists(final_path) or os.path.getsize(final_path) == 0:
            raise RuntimeError("ffmpeg 拼接失败，输出文件为空")

        size = os.path.getsize(final_path)
        fhash = _file_hash(final_path)
        # 存储为相对 AUDIO_CACHE_DIR 的文件名，供 media 蓝图对外提供
        return final_name, size, fhash
    finally:
        for p in part_files:
            if os.path.exists(p):
                os.remove(p)
        if os.path.isdir(tmp_dir):
            try:
                os.rmdir(tmp_dir)
            except OSError:
                pass


@celery_app.task(bind=True, name="audio.generate", max_retries=3, default_retry_delay=10)
def generate_audio_task(self, text_id: int):
    """Celery 异步任务：为指定原文生成 ogg 音频。"""
    text_obj = db.session.get(ListeningText, text_id)
    if not text_obj:
        return {"ok": False, "msg": "原文不存在"}

    text_obj.audio_status = AudioStatus.GENERATING
    text_obj.audio_error = None
    db.session.commit()

    try:
        rel_name, size, fhash = _generate_audio_sync(text_obj)

        # 更新原文记录
        text_obj.audio_path = rel_name
        text_obj.audio_status = AudioStatus.SUCCESS
        text_obj.audio_error = None
        text_obj.content_hash = compute_hash(text_obj.content)

        # 更新/新增音频缓存记录（覆盖旧缓存）
        cache = AudioCache.query.filter_by(text_id=text_id).first()
        if not cache:
            cache = AudioCache(text_id=text_id)
            db.session.add(cache)
        cache.file_path = rel_name
        cache.file_hash = fhash
        cache.file_size = size
        cache.status = AudioStatus.SUCCESS
        cache.created_at = datetime.now()

        db.session.commit()
        current_app.logger.info(f"音频生成成功 text_id={text_id} file={rel_name} size={size}")
        return {"ok": True, "path": rel_name, "size": size}

    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        text_obj = db.session.get(ListeningText, text_id)
        if text_obj:
            # 场景1：生成失败保留旧音频，仅标记失败状态
            text_obj.audio_status = AudioStatus.FAILED
            text_obj.audio_error = str(e)[:500]
            db.session.commit()
        current_app.logger.error(f"音频生成失败 text_id={text_id}: {e}")
        # 自动重试（网络抖动等）
        try:
            raise self.retry(exc=e)
        except self.MaxRetriesExceededError:
            return {"ok": False, "msg": str(e)}


def enqueue_audio_generation(text_id: int):
    """将音频生成任务入队，并把原文标记为 pending。"""
    text_obj = db.session.get(ListeningText, text_id)
    if text_obj:
        text_obj.audio_status = AudioStatus.PENDING
        text_obj.audio_error = None
        db.session.commit()
    generate_audio_task.delay(text_id)


def audio_abs_path(rel_name: str) -> str:
    """将缓存相对文件名转为绝对路径。"""
    return os.path.join(current_app.config["AUDIO_CACHE_DIR"], rel_name)


def ensure_audio_available(text_obj: ListeningText):
    """场景2：缓存文件丢失时自动触发异步重新生成。返回是否可用。"""
    if text_obj.audio_status == AudioStatus.SUCCESS and text_obj.audio_path:
        if os.path.exists(audio_abs_path(text_obj.audio_path)):
            return True
        # 文件丢失 -> 重新生成
        current_app.logger.warning(f"音频文件丢失 text_id={text_obj.id}，触发重新生成")
        enqueue_audio_generation(text_obj.id)
        return False
    return False


def clean_orphan_cache():
    """缓存清理：删除对应原文已不存在的音频文件与记录。返回清理数量。"""
    cfg = current_app.config
    audio_dir = cfg["AUDIO_CACHE_DIR"]
    removed = 0

    valid_text_ids = {t.id for t in ListeningText.query.with_entities(ListeningText.id).all()}

    # 清理数据库中孤立缓存记录
    for cache in AudioCache.query.all():
        if cache.text_id not in valid_text_ids:
            fp = audio_abs_path(cache.file_path)
            if os.path.exists(fp):
                os.remove(fp)
            db.session.delete(cache)
            removed += 1
    db.session.commit()

    # 清理磁盘上无对应原文的 text_*.ogg 文件
    if os.path.isdir(audio_dir):
        for fname in os.listdir(audio_dir):
            if fname.startswith("text_") and fname.endswith(".ogg"):
                try:
                    tid = int(fname[len("text_"):-len(".ogg")])
                except ValueError:
                    continue
                if tid not in valid_text_ids:
                    os.remove(os.path.join(audio_dir, fname))
                    removed += 1
    return removed
