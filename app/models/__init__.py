"""数据库模型定义（对应需求文档 3.5 数据存储规则）。"""
from datetime import datetime

from ..extensions import db


# ---- 枚举常量 ----
class Role:
    STUDENT = "student"
    TEACHER = "teacher"
    ADMIN = "admin"


class AudioStatus:
    """音频生成状态。"""
    NONE = "none"          # 尚未生成
    PENDING = "pending"    # 已入队等待
    GENERATING = "generating"
    SUCCESS = "success"
    FAILED = "failed"


class QuestionType:
    ONE_TO_ONE = "one_to_one"    # 一对一：单题单文本
    ONE_TO_MANY = "one_to_many"  # 一对多：多题共用文本


class User(db.Model):
    """用户表（user）：微信 openid、昵称、角色。"""
    __tablename__ = "user"

    id = db.Column(db.Integer, primary_key=True)
    openid = db.Column(db.String(64), unique=True, nullable=True, index=True)
    username = db.Column(db.String(64), unique=True, nullable=True, index=True)  # 教师账号
    password_hash = db.Column(db.String(256), nullable=True)  # 教师密码
    nickname = db.Column(db.String(128), nullable=False, default="同学")
    avatar = db.Column(db.String(512), nullable=True)
    role = db.Column(db.String(16), nullable=False, default=Role.STUDENT, index=True)
    grade = db.Column(db.String(32), nullable=True)  # 学生所在学段：小学/初中/高中/大学
    last_login_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.now)

    def to_dict(self):
        return {
            "id": self.id,
            "nickname": self.nickname,
            "avatar": self.avatar,
            "role": self.role,
            "grade": self.grade,
        }


class ListeningText(db.Model):
    """听力原文表（listening_text）。"""
    __tablename__ = "listening_text"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(255), nullable=False)
    content = db.Column(db.Text, nullable=False)  # 原文（含【A】【B】角色标记语法）
    instruction = db.Column(db.Text, nullable=True)  # 大题说明（富文本 HTML，可含表格/图片；一对多共用）
    difficulty = db.Column(db.String(16), default="medium")  # easy/medium/hard
    grade = db.Column(db.String(32), nullable=True)          # 学段/年级
    remark = db.Column(db.String(255), nullable=True)        # 备注名称
    creator_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)  # 创建教师

    content_hash = db.Column(db.String(64), nullable=True, index=True)  # 原文内容哈希，用于防重复生成
    audio_path = db.Column(db.String(512), nullable=True)   # 音频缓存相对路径
    audio_status = db.Column(db.String(16), default=AudioStatus.NONE)
    audio_error = db.Column(db.String(512), nullable=True)  # 失败原因

    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    questions = db.relationship(
        "ListeningQuestion", backref="text",
        cascade="all, delete-orphan", order_by="ListeningQuestion.sort_order",
    )

    @property
    def question_type(self):
        """根据绑定题目数量自动判断题型。"""
        cnt = ListeningQuestion.query.filter_by(text_id=self.id).count()
        return QuestionType.ONE_TO_MANY if cnt >= 2 else QuestionType.ONE_TO_ONE

    def to_dict(self, with_questions=False):
        data = {
            "id": self.id,
            "title": self.title,
            "content": self.content,
            "instruction": self.instruction,
            "difficulty": self.difficulty,
            "grade": self.grade,
            "remark": self.remark,
            "audio_path": self.audio_path,
            "audio_status": self.audio_status,
            "audio_error": self.audio_error,
            "question_type": self.question_type,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M") if self.created_at else None,
            "updated_at": self.updated_at.strftime("%Y-%m-%d %H:%M") if self.updated_at else None,
        }
        if with_questions:
            data["questions"] = [q.to_dict() for q in self.questions]
        return data


class ListeningQuestion(db.Model):
    """听力题目表（listening_question）：支持图文混合选项。"""
    __tablename__ = "listening_question"

    id = db.Column(db.Integer, primary_key=True)
    text_id = db.Column(db.Integer, db.ForeignKey("listening_text.id"), nullable=False, index=True)

    stem = db.Column(db.Text, nullable=True)  # 题干（可空：题目仅有选项、问题在音频中）
    creator_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)  # 创建教师

    # 四个选项文字
    option_a_text = db.Column(db.String(512), nullable=True)
    option_b_text = db.Column(db.String(512), nullable=True)
    option_c_text = db.Column(db.String(512), nullable=True)
    option_d_text = db.Column(db.String(512), nullable=True)

    # 四个选项图片路径（独立存储，支持空图/纯图/图文叠加）
    option_a_img = db.Column(db.String(512), nullable=True)
    option_b_img = db.Column(db.String(512), nullable=True)
    option_c_img = db.Column(db.String(512), nullable=True)
    option_d_img = db.Column(db.String(512), nullable=True)

    correct_answer = db.Column(db.String(4), nullable=False)  # A/B/C/D
    analysis = db.Column(db.Text, nullable=True)   # 解析
    score = db.Column(db.Integer, default=5)       # 分值
    sort_order = db.Column(db.Integer, default=0)  # 排序
    enabled = db.Column(db.Boolean, default=True)  # 启用/禁用
    q_type = db.Column(db.String(16), default=QuestionType.ONE_TO_ONE)

    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    def options(self):
        """返回四个选项的图文结构。"""
        result = {}
        for opt in ("a", "b", "c", "d"):
            result[opt.upper()] = {
                "text": getattr(self, f"option_{opt}_text"),
                "img": getattr(self, f"option_{opt}_img"),
            }
        return result

    def to_dict(self, hide_answer=False):
        data = {
            "id": self.id,
            "text_id": self.text_id,
            "stem": self.stem,
            "options": self.options(),
            "score": self.score,
            "sort_order": self.sort_order,
            "enabled": self.enabled,
            "q_type": self.q_type,
        }
        if not hide_answer:
            data["correct_answer"] = self.correct_answer
            data["analysis"] = self.analysis
        return data


class AudioCache(db.Model):
    """音频缓存表（audio_cache）。"""
    __tablename__ = "audio_cache"

    id = db.Column(db.Integer, primary_key=True)
    text_id = db.Column(db.Integer, db.ForeignKey("listening_text.id"), nullable=False, index=True)
    file_path = db.Column(db.String(512), nullable=False)     # 本地相对路径
    file_hash = db.Column(db.String(64), nullable=True)       # 文件哈希
    file_size = db.Column(db.Integer, default=0)              # 字节
    status = db.Column(db.String(16), default=AudioStatus.SUCCESS)
    created_at = db.Column(db.DateTime, default=datetime.now)


class UserPracticeRecord(db.Model):
    """学生练习记录表（user_practice_record）。"""
    __tablename__ = "user_practice_record"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    text_id = db.Column(db.Integer, db.ForeignKey("listening_text.id"), nullable=False, index=True)
    question_id = db.Column(db.Integer, db.ForeignKey("listening_question.id"), nullable=False, index=True)

    user_answer = db.Column(db.String(4), nullable=True)      # 学生作答（可空=未作答）
    correct_answer = db.Column(db.String(4), nullable=False)
    is_correct = db.Column(db.Boolean, default=False)
    play_count = db.Column(db.Integer, default=0)             # 音频播放次数
    duration = db.Column(db.Integer, default=0)               # 做题耗时（秒）
    is_error = db.Column(db.Boolean, default=False)           # 是否为错题
    is_corrected = db.Column(db.Boolean, default=False)       # 是否已订正
    created_at = db.Column(db.DateTime, default=datetime.now, index=True)


class UserErrorBook(db.Model):
    """学生错题集表（user_error_book）。"""
    __tablename__ = "user_error_book"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    question_id = db.Column(db.Integer, db.ForeignKey("listening_question.id"), nullable=False, index=True)
    record_id = db.Column(db.Integer, db.ForeignKey("user_practice_record.id"), nullable=True)

    first_error_at = db.Column(db.DateTime, default=datetime.now)
    last_error_at = db.Column(db.DateTime, default=datetime.now)
    error_count = db.Column(db.Integer, default=1)
    is_corrected = db.Column(db.Boolean, default=False)
    corrected_at = db.Column(db.DateTime, nullable=True)
    status = db.Column(db.String(16), default="active")  # active / removed

    __table_args__ = (
        db.UniqueConstraint("user_id", "question_id", name="uq_user_question"),
    )


class AccessLog(db.Model):
    """访问日志表（access_log）：记录页面 PV，用于管理员统计系统访问量。"""
    __tablename__ = "access_log"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)  # 匿名访问为空
    role = db.Column(db.String(16), nullable=True)   # 访问时的角色快照
    path = db.Column(db.String(255), nullable=True)  # 访问路径
    created_at = db.Column(db.DateTime, default=datetime.now, index=True)
