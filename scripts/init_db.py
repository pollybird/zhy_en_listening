"""初始化数据库表并写入种子数据。
用法： python scripts/init_db.py
"""
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import (
    User, Role, ListeningText, ListeningQuestion, AudioStatus, QuestionType,
)
from app.services.audio_service import compute_hash


def main():
    app = create_app()
    with app.app_context():
        db.create_all()
        print("✓ 数据表已创建")

        # 教师账号
        if not User.query.filter_by(username="teacher").first():
            teacher = User(
                username="teacher",
                password_hash=generate_password_hash("teacher123"),
                nickname="王老师",
                role=Role.TEACHER,
            )
            db.session.add(teacher)
            print("✓ 教师账号 teacher / teacher123")

        # 管理员账号
        if not User.query.filter_by(username="admin").first():
            admin = User(
                username="admin",
                password_hash=generate_password_hash("admin123"),
                nickname="系统管理员",
                role=Role.ADMIN,
            )
            db.session.add(admin)
            print("✓ 管理员账号 admin / admin123")

        # 演示学生
        if not User.query.filter_by(openid="wx_demo_student").first():
            db.session.add(User(
                openid="wx_demo_student", nickname="演示同学", role=Role.STUDENT,
            ))
            print("✓ 演示学生账号 (openid=wx_demo_student)")

        # 演示听力素材（不自动生成音频，避免无网络时报错；教师可在后台重试）
        if not ListeningText.query.first():
            # 一对一：单人短文
            t1 = ListeningText(
                title="校园通知（一对一）",
                content="Attention please. The school library will be closed this Saturday for maintenance. Please return your books before Friday afternoon. Thank you.",
                difficulty="easy", grade="初中", remark="单人短文示例",
                audio_status=AudioStatus.NONE,
                content_hash=compute_hash(""),
            )
            db.session.add(t1)
            db.session.flush()
            db.session.add(ListeningQuestion(
                text_id=t1.id, stem="When will the library be closed?",
                option_a_text="This Friday", option_b_text="This Saturday",
                option_c_text="This Sunday", option_d_text="Next Monday",
                correct_answer="B", analysis="原文提到 closed this Saturday。",
                score=5, sort_order=0, q_type=QuestionType.ONE_TO_ONE,
            ))

            # 一对多：多人对话，含角色标记
            t2 = ListeningText(
                title="机场对话（一对多）",
                content="【A】Good morning! May I see your passport and ticket, please? "
                        "【B】Sure, here you are. 【A】Thank you. Are you checking any bags today? "
                        "【B】Yes, just one suitcase. 【A】All right. Your flight boards at gate 12 at 9:30.",
                difficulty="medium", grade="高中", remark="多人对话示例（含角色标记）",
                audio_status=AudioStatus.NONE,
                content_hash=compute_hash(""),
            )
            db.session.add(t2)
            db.session.flush()
            db.session.add(ListeningQuestion(
                text_id=t2.id, stem="How many bags does the passenger check?",
                option_a_text="None", option_b_text="One suitcase",
                option_c_text="Two bags", option_d_text="Three bags",
                correct_answer="B", analysis="乘客说 just one suitcase。",
                score=5, sort_order=0, q_type=QuestionType.ONE_TO_MANY,
            ))
            db.session.add(ListeningQuestion(
                text_id=t2.id, stem="What time does the flight board?",
                option_a_text="8:30", option_b_text="9:00",
                option_c_text="9:30", option_d_text="10:30",
                correct_answer="C", analysis="工作人员说 boards at gate 12 at 9:30。",
                score=5, sort_order=1, q_type=QuestionType.ONE_TO_MANY,
            ))
            print("✓ 演示听力素材（1 个一对一 + 1 个一对多，音频需在后台生成）")

        db.session.commit()
        print("\n初始化完成！启动后可用 teacher/teacher123 登录后台，学生可模拟微信登录。")


if __name__ == "__main__":
    main()
