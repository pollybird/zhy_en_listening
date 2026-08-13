"""验证学生端新增功能：学段设置 + 默认按学段过滤 + 已作答/未作答筛选。"""
import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.extensions import db
from app.models import (
    ListeningText, ListeningQuestion, AudioStatus,
    User, UserPracticeRecord, UserErrorBook,
)

app = create_app()
client = app.test_client()

def check(name, cond):
    print(("  ✓ " if cond else "  ✗ ") + name)
    assert cond, name

OPENID = "e2e_grade_stu"

# 预清理
with app.app_context():
    u = User.query.filter_by(openid=OPENID).first()
    if u:
        UserErrorBook.query.filter_by(user_id=u.id).delete()
        UserPracticeRecord.query.filter_by(user_id=u.id).delete()
        db.session.delete(u)
        db.session.commit()

print("== 0. 准备：教师建两套不同学段素材（初中/高中）==")
tc = app.test_client()
tc.post("/api/auth/teacher_login", json={"username": "teacher", "password": "teacher123"})
def make_text(title, grade):
    r = tc.post("/teacher/api/texts", json={
        "title": title, "content": "Hello. This is a listening test sentence.",
        "difficulty": "easy", "grade": grade})
    tid = r.get_json()["data"]["id"]
    tc.post(f"/teacher/api/texts/{tid}/questions", data={
        "stem": "Q?", "correct_answer": "A", "score": "5", "enabled": "true",
        "option_a_text": "a", "option_b_text": "b", "option_c_text": "c", "option_d_text": "d"})
    # 直接置 success 以便进入列表
    with app.app_context():
        t = db.session.get(ListeningText, tid)
        t.audio_status = AudioStatus.SUCCESS
        t.audio_path = f"text_{tid}.ogg"
        db.session.commit()
        ap = os.path.join(app.config["AUDIO_CACHE_DIR"], t.audio_path)
        with open(ap, "wb") as f:
            f.write(b"OggS-fake")
    return tid
tid_mid = make_text("E2E初中素材", "初中")
tid_high = make_text("E2E高中素材", "高中")
check("两套素材创建成功", tid_mid and tid_high)

print("== 1. 学生登录 ==")
r = client.post("/api/auth/wechat_mock", json={"openid": OPENID, "nickname": "学段同学"})
check("登录 code=0", r.get_json()["code"] == 0)

print("== 2. 默认无学段：profile.grade 为空 ==")
p = client.get("/student/api/profile").get_json()["data"]
check("初始学段为空", not p["grade"])
check("返回可选学段列表", p["grades"] == ["初中", "高中", "大学四级", "大学六级", "专业四级", "专业八级"])

print("== 3. 设置学段=初中 ==")
r = client.post("/student/api/profile", json={"grade": "初中"})
check("保存成功且回显初中", r.get_json()["data"]["grade"] == "初中")
p = client.get("/student/api/profile").get_json()["data"]
check("再次读取为初中", p["grade"] == "初中")

print("== 4. 默认按学段过滤（不传 grade）==")
data = client.get("/student/api/texts").get_json()["data"]
ids = [t["id"] for t in data]
check("默认只出现初中素材", tid_mid in ids and tid_high not in ids)
check("列表项带 answered 字段=未作答", all(t["answered"] is False for t in data))

print("== 5. 显式传 grade='' 查看全部 ==")
data = client.get("/student/api/texts?grade=").get_json()["data"]
ids = [t["id"] for t in data]
check("全部学段包含初中和高中", tid_mid in ids and tid_high in ids)

print("== 6. 显式传 grade=高中 ==")
data = client.get("/student/api/texts?grade=高中").get_json()["data"]
ids = [t["id"] for t in data]
check("只出现高中素材", tid_high in ids and tid_mid not in ids)

print("== 7. 作答初中素材后，answered 标记与筛选 ==")
with app.app_context():
    q = ListeningQuestion.query.filter_by(text_id=tid_mid).first()
    qid_mid = q.id
client.post(f"/student/api/practice/{tid_mid}/submit", json={"answers": {str(qid_mid): "A"}, "duration": 5})
# 全部学段下：初中已作答，高中未作答
data = client.get("/student/api/texts?grade=").get_json()["data"]
by_id = {t["id"]: t for t in data}
check("初中素材 answered=True", by_id[tid_mid]["answered"] is True)
check("高中素材 answered=False", by_id[tid_high]["answered"] is False)

print("== 8. answered=1 只看已作答 ==")
data = client.get("/student/api/texts?grade=&answered=1").get_json()["data"]
ids = [t["id"] for t in data]
check("已作答筛选含初中、不含高中", tid_mid in ids and tid_high not in ids)

print("== 9. answered=0 只看未作答 ==")
data = client.get("/student/api/texts?grade=&answered=0").get_json()["data"]
ids = [t["id"] for t in data]
check("未作答筛选含高中、不含初中", tid_high in ids and tid_mid not in ids)

print("== 10. 无效学段被拒 ==")
r = client.post("/student/api/profile", json={"grade": "研究生"})
check("非法学段返回 400", r.status_code == 400)

print("== 11. 清空学段（浏览全部）==")
r = client.post("/student/api/profile", json={"grade": ""})
check("清空后 grade 为空", not r.get_json()["data"]["grade"])
data = client.get("/student/api/texts").get_json()["data"]  # 不传 grade -> 学段空 -> 全部
ids = [t["id"] for t in data]
check("清空后默认展示全部", tid_mid in ids and tid_high in ids)

print("== 12. 清理测试数据 ==")
tc.delete(f"/teacher/api/texts/{tid_mid}")
tc.delete(f"/teacher/api/texts/{tid_high}")
with app.app_context():
    u = User.query.filter_by(openid=OPENID).first()
    if u:
        UserErrorBook.query.filter_by(user_id=u.id).delete()
        UserPracticeRecord.query.filter_by(user_id=u.id).delete()
        db.session.delete(u)
        db.session.commit()
check("清理完成", True)

print("\n🎉 学段设置 / 作答状态筛选 全部检查通过")
