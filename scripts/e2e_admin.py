"""管理员后台端到端验证：登录、教师CRUD、统计、权限隔离、creator归属、PV。"""
import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.extensions import db
from app.models import (
    User, ListeningText, ListeningQuestion,
    UserPracticeRecord, UserErrorBook,
)

app = create_app()

def check(name, cond):
    print(("  ✓ " if cond else "  ✗ ") + name)
    assert cond, name

TEA_USER = "e2e_admin_tea"

# 预清理
with app.app_context():
    u = User.query.filter_by(username=TEA_USER).first()
    if u:
        ListeningText.query.filter_by(creator_id=u.id).update({"creator_id": None})
        ListeningQuestion.query.filter_by(creator_id=u.id).update({"creator_id": None})
        db.session.delete(u)
        db.session.commit()

admin = app.test_client()
print("== 1. 管理员登录 ==")
r = admin.post("/api/auth/admin_login", json={"username": "admin", "password": "admin123"})
check("admin 登录 code=0", r.status_code == 200 and r.get_json()["code"] == 0)
r2 = admin.post("/api/auth/admin_login", json={"username": "admin", "password": "bad"})
check("错误密码被拒(400)", r2.status_code == 400)

print("== 2. 用教师账号走 admin 登录应失败 ==")
r = admin.post("/api/auth/admin_login", json={"username": "teacher", "password": "teacher123"})
check("教师不能从管理员入口登录", r.status_code == 400)

print("== 3. 权限隔离：学生/教师不能访问 admin 接口 ==")
stu = app.test_client()
stu.post("/api/auth/wechat_mock", json={"openid": "e2e_admin_stu", "nickname": "S"})
check("学生访问 admin 统计被拒(403)", stu.get("/admin/api/stats/overview").status_code == 403)
tea = app.test_client()
tea.post("/api/auth/teacher_login", json={"username": "teacher", "password": "teacher123"})
check("教师访问 admin 教师列表被拒(403)", tea.get("/admin/api/teachers").status_code == 403)

print("== 4. 创建教师 ==")
r = admin.post("/admin/api/teachers", json={"username": TEA_USER, "password": "pass123", "nickname": "E2E老师"})
check("创建教师 code=0", r.get_json()["code"] == 0)
new_tid = r.get_json()["data"]["id"]
# 重复账号
r = admin.post("/admin/api/teachers", json={"username": TEA_USER, "password": "pass123"})
check("重复账号被拒", r.status_code == 400)
# 密码太短
r = admin.post("/admin/api/teachers", json={"username": "e2e_x", "password": "123"})
check("短密码被拒", r.status_code == 400)

print("== 5. 新教师能登录并建原文/题目（creator 归属）==")
tea2 = app.test_client()
r = tea2.post("/api/auth/teacher_login", json={"username": TEA_USER, "password": "pass123"})
check("新教师登录成功", r.get_json()["code"] == 0)
r = tea2.post("/teacher/api/texts", json={"title": "E2E管理测试原文", "content": "Hello world.", "grade": "初中", "difficulty": "easy"})
tid = r.get_json()["data"]["id"]
tea2.post(f"/teacher/api/texts/{tid}/questions", data={
    "stem": "Q?", "correct_answer": "A", "score": "5", "enabled": "true",
    "option_a_text": "a", "option_b_text": "b", "option_c_text": "c", "option_d_text": "d"})
with app.app_context():
    t = db.session.get(ListeningText, tid)
    q = ListeningQuestion.query.filter_by(text_id=tid).first()
    check("原文 creator_id = 新教师", t.creator_id == new_tid)
    check("题目 creator_id = 新教师", q.creator_id == new_tid)

print("== 6. 教师列表含工作量 ==")
data = admin.get("/admin/api/teachers").get_json()["data"]
me = [x for x in data if x["id"] == new_tid][0]
check("新教师原文数=1", me["text_count"] == 1)
check("新教师题目数=1", me["question_count"] == 1)

print("== 7. 修改教师（改昵称+重置密码）==")
r = admin.put(f"/admin/api/teachers/{new_tid}", json={"nickname": "E2E老师改", "password": "newpass1"})
check("修改 code=0", r.get_json()["code"] == 0)
tea3 = app.test_client()
r = tea3.post("/api/auth/teacher_login", json={"username": TEA_USER, "password": "newpass1"})
check("新密码可登录", r.get_json()["code"] == 0)

print("== 8. 统计看板字段完整 ==")
d = admin.get("/admin/api/stats/overview").get_json()["data"]
check("含访问量字段", all(k in d["access"] for k in ("total_pv","today_pv","week_pv","active_users")))
check("含内容规模", d["content"]["text"] >= 1 and d["content"]["question"] >= 1)
check("含作答量字段", "total" in d["answer"])
check("PV 已被记录(total_pv>0)", d["access"]["total_pv"] > 0)

print("== 9. 教师工作量明细 ==")
wl = admin.get("/admin/api/stats/teacher_workload").get_json()["data"]
check("工作量含新教师", any(r["teacher_id"] == new_tid for r in wl["rows"]))

print("== 10. 删除教师（内容保留、解除归属）==")
r = admin.delete(f"/admin/api/teachers/{new_tid}")
check("删除 code=0", r.get_json()["code"] == 0)
with app.app_context():
    check("教师已删除", User.query.filter_by(id=new_tid).first() is None)
    t = db.session.get(ListeningText, tid)
    check("原文仍在但 creator_id 置空", t is not None and t.creator_id is None)

print("== 11. 清理测试数据 ==")
with app.app_context():
    q = ListeningQuestion.query.filter_by(text_id=tid).first()
    if q:
        UserErrorBook.query.filter_by(question_id=q.id).delete()
        UserPracticeRecord.query.filter_by(question_id=q.id).delete()
    t = db.session.get(ListeningText, tid)
    if t:
        db.session.delete(t)
    su = User.query.filter_by(openid="e2e_admin_stu").first()
    if su:
        db.session.delete(su)
    db.session.commit()
check("清理完成", True)

print("\n🎉 管理员后台 全部端到端检查通过")
