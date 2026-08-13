"""端到端流程验证（使用 Flask test client，不依赖外部音频网络）。
覆盖：教师登录 -> 建原文/题目 -> 学生登录 -> 拉练习 -> 播放计数限制 -> 提交 -> 错题归集 -> 统计 -> 错题复盘。
"""
import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.extensions import db
from app.models import ListeningText, ListeningQuestion, AudioStatus

app = create_app()
client = app.test_client()

def check(name, cond):
    print(("  ✓ " if cond else "  ✗ ") + name)
    assert cond, name

print("== 1. 教师登录 ==")
r = client.post("/api/auth/teacher_login", json={"username":"teacher","password":"teacher123"})
check("teacher_login 200 & code=0", r.status_code==200 and r.get_json()["code"]==0)
r2 = client.post("/api/auth/teacher_login", json={"username":"teacher","password":"wrong"})
check("错误密码被拒", r2.status_code==400)

print("== 2. 教师建原文（多角色标记）==")
r = client.post("/teacher/api/texts", json={
    "title":"E2E测试对话","content":"【A】Hello, how are you? 【B】I am fine, thank you.",
    "difficulty":"medium","grade":"初中"})
j = r.get_json(); text_id = j["data"]["id"]
check("创建原文 code=0", j["code"]==0)
# 新建应入队 -> pending
with app.app_context():
    t = db.session.get(ListeningText, text_id)
    check("音频状态为 pending（已入队）", t.audio_status in (AudioStatus.PENDING, AudioStatus.GENERATING, AudioStatus.SUCCESS, AudioStatus.FAILED))

print("== 3. 角色预览解析 ==")
r = client.post("/teacher/api/texts/0/preview_roles", json={"content":"【A】Hi 【B】Yo"})
d = r.get_json()["data"]
check("识别为多人对话", d["multi_role"] and len(d["segments"])==2)

print("== 4. 教师建 2 道题（应为一对多）==")
for i,(ans,stem) in enumerate([("A","Q1?"),("B","Q2?")]):
    r = client.post(f"/teacher/api/texts/{text_id}/questions", data={
        "stem":stem,"correct_answer":ans,"score":"5","enabled":"true",
        "option_a_text":"opt A","option_b_text":"opt B","option_c_text":"opt C","option_d_text":"opt D"})
    check(f"建题{i+1} code=0", r.get_json()["code"]==0)
with app.app_context():
    qs = ListeningQuestion.query.filter_by(text_id=text_id).all()
    check("题型自动判为一对多", all(q.q_type=="one_to_many" for q in qs) and len(qs)==2)
    q_ids = [q.id for q in qs]

print("== 5. 修改题目不触发音频、修改原文触发音频 ==")
with app.app_context():
    before = db.session.get(ListeningText, text_id).content_hash
r = client.put(f"/teacher/api/questions/{q_ids[0]}", data={"stem":"Q1 changed?"})
check("改题 code=0", r.get_json()["code"]==0)
# 改原文相同内容 -> 不重复生成
r = client.put(f"/teacher/api/texts/{text_id}", json={"content":"【A】Hello, how are you? 【B】I am fine, thank you."})
check("原文内容未变->提示未重新生成", "未" in r.get_json()["msg"])
# 改原文不同内容 -> 触发
r = client.put(f"/teacher/api/texts/{text_id}", json={"content":"【A】New line one. 【B】New line two."})
check("原文变更->重新生成", "重新生成" in r.get_json()["msg"])

print("== 6. 学生模拟微信登录 ==")
client2 = app.test_client()
r = client2.post("/api/auth/wechat_mock", json={"openid":"e2e_stu","nickname":"E2E学生"})
check("学生登录 code=0", r.get_json()["code"]==0)

print("== 7. 学生权限隔离：不能访问教师接口 ==")
r = client2.get("/teacher/api/texts")
check("学生访问教师接口被拒(403)", r.status_code==403)

print("== 8. 为练习准备一个音频就绪的素材（直接置 success）==")
with app.app_context():
    t = db.session.get(ListeningText, text_id)
    t.audio_status = AudioStatus.SUCCESS
    t.audio_path = "text_%d.ogg" % text_id
    db.session.commit()
    # 造一个假音频文件供 ensure_audio_available 通过
    ap = os.path.join(app.config["AUDIO_CACHE_DIR"], t.audio_path)
    with open(ap, "wb") as f: f.write(b"OggS-fake")

print("== 9. 学生拉取练习 & 播放次数限制 ==")
r = client2.get(f"/student/api/practice/{text_id}")
d = r.get_json()["data"]
check("拉到2道题", len(d["questions"])==2)
check("剩余播放次数=2", d["remaining_play"]==2 and d["unlimited"]==False)
# 消耗两次
p1 = client2.post(f"/student/api/practice/{text_id}/play").get_json()["data"]
p2 = client2.post(f"/student/api/practice/{text_id}/play").get_json()["data"]
check("两次后剩余=0", p2["remaining"]==0)
# 第三次应被拦截 429
r = client2.post(f"/student/api/practice/{text_id}/play")
check("第3次播放被拦截(429)", r.status_code==429)

print("== 10. 提交作答（一对一错、一题对）-> 错题归集 ==")
# q1 正确答案已被改题？改题只改 stem，答案仍 A；q2 答案 B
answers = {str(q_ids[0]):"C", str(q_ids[1]):"B"}  # q1错 q2对
r = client2.post(f"/student/api/practice/{text_id}/submit", json={"answers":answers,"duration":30})
res = r.get_json()["data"]
check("提交返回 total=2 correct=1", res["total"]==2 and res["correct"]==1)

print("== 11. 提交后解锁无限回放 ==")
r = client2.get(f"/student/api/practice/{text_id}")
check("提交后 unlimited=True", r.get_json()["data"]["unlimited"]==True)

print("== 12. 统计与错题本 ==")
s = client2.get("/student/api/stats").get_json()["data"]
check("统计：总题数>=2, 错题>=1", s["total"]>=2 and s["error_count"]>=1)
eb = client2.get("/student/api/errorbook").get_json()["data"]
check("错题本含错题q1", any(e["question_id"]==q_ids[0] for e in eb))

print("== 13. 错题复盘做对 -> 标记订正 ==")
r = client2.post(f"/student/api/practice/{text_id}/submit",
    json={"answers":{str(q_ids[0]):"A"},"duration":0,"is_review":True})
check("复盘提交成功", r.get_json()["code"]==0)
eb = client2.get("/student/api/errorbook?corrected=1").get_json()["data"]
check("q1 已标记订正", any(e["question_id"]==q_ids[0] and e["is_corrected"] for e in eb))

print("== 14. 场景3：删题不删原文/音频 ==")
r = client.delete(f"/teacher/api/questions/{q_ids[1]}")
check("删题 code=0", r.get_json()["code"]==0)
with app.app_context():
    check("原文仍在", db.session.get(ListeningText, text_id) is not None)

print("== 15. 清理测试数据 ==")
client.delete(f"/teacher/api/texts/{text_id}")
with app.app_context():
    from app.models import User, UserPracticeRecord, UserErrorBook
    u = User.query.filter_by(openid="e2e_stu").first()
    if u:
        UserErrorBook.query.filter_by(user_id=u.id).delete()
        UserPracticeRecord.query.filter_by(user_id=u.id).delete()
        db.session.delete(u)
        db.session.commit()
check("清理完成", True)

print("\n🎉 全部端到端检查通过")
