"""安装向导 + 登录入口拆分 端到端/分支验证。

不依赖真实数据库连接：通过临时移走 install.lock 验证守卫与表单校验分支；
不执行真正的建库建表（那需要 MySQL，已在现有环境中手工验证）。
用法： venv/bin/python scripts/e2e_install.py
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.services import install_service

LOCK = install_service.INSTALL_LOCK_PATH
PASS, FAIL = [], []


def check(name, cond):
    (PASS if cond else FAIL).append(name)
    print(("✓" if cond else "✗"), name)


def main():
    app = create_app()
    app.config["TESTING"] = True
    c = app.test_client()

    # 备份并移走 install.lock，模拟“未安装”
    backup = None
    if os.path.exists(LOCK):
        with open(LOCK, "r", encoding="utf-8") as f:
            backup = f.read()
        os.remove(LOCK)

    try:
        # 1. 未安装：守卫应把页面请求 302 到 /install
        r = c.get("/login", follow_redirects=False)
        check("未安装时 /login 302 到 /install",
              r.status_code == 302 and "/install" in r.headers.get("Location", ""))

        # 2. 未安装：API 请求返回 503 JSON
        r = c.get("/api/auth/wechat/config")
        check("未安装时普通 API 返回 503", r.status_code == 503)

        # 3. /install 白名单可访问
        r = c.get("/install")
        check("/install 未安装可访问 (200)", r.status_code == 200)

        # 4. /static 白名单可访问
        r = c.get("/static/js/common.js")
        check("/static 白名单可访问", r.status_code in (200, 304))

        # 5. 安装接口：管理员为空 -> 校验失败
        r = c.post("/api/install", json={
            "db_host": "127.0.0.1", "db_port": "3306", "db_user": "x",
            "db_password": "y", "db_name": "z",
            "admin_username": "", "admin_password": "",
        })
        d = r.get_json()
        check("管理员为空返回 code=1", d and d.get("code") == 1)

        # 6. 安装接口：管理员密码过短 -> 校验失败（在测连之前）
        r = c.post("/api/install", json={
            "db_host": "127.0.0.1", "db_port": "3306", "db_user": "x",
            "db_password": "y", "db_name": "z",
            "admin_username": "admin", "admin_password": "123",
        })
        d = r.get_json()
        check("管理员密码过短返回 code=1", d and d.get("code") == 1 and "6" in (d.get("msg") or ""))

        # 7. 安装接口：启用微信但缺 appid -> 校验失败
        r = c.post("/api/install", json={
            "db_host": "127.0.0.1", "db_port": "3306", "db_user": "x",
            "db_password": "y", "db_name": "z",
            "admin_username": "admin", "admin_password": "admin123",
            "wechat_enabled": True, "wechat_appid": "", "wechat_secret": "",
        })
        d = r.get_json()
        check("启用微信缺 AppID 返回 code=1", d and d.get("code") == 1)

        # 8. 安装接口：勾选加教师但缺账号 -> 校验失败
        r = c.post("/api/install", json={
            "db_host": "127.0.0.1", "db_port": "3306", "db_user": "x",
            "db_password": "y", "db_name": "z",
            "admin_username": "admin", "admin_password": "admin123",
            "add_teacher": True, "teacher_username": "", "teacher_password": "",
        })
        d = r.get_json()
        check("加教师缺账号返回 code=1", d and d.get("code") == 1)

        # 9. test-db：错误密码返回可读错误（依赖本机 MySQL；无则接受连接失败提示）
        r = c.post("/api/install/test-db", json={
            "host": "127.0.0.1", "port": "3306", "user": "___nouser___",
            "password": "___bad___", "dbname": "enlistening",
        })
        d = r.get_json()
        check("test-db 错误凭证返回 code=1", d and d.get("code") == 1 and bool(d.get("msg")))

    finally:
        # 恢复 install.lock，避免影响正在运行的服务
        if backup is not None:
            with open(LOCK, "w", encoding="utf-8") as f:
                f.write(backup)

    # 10. 已安装态：guard 放行，/admin/login 可访问，/login 学生页可访问
    if backup is not None:
        r = c.get("/admin/login")
        check("已安装 /admin/login 可访问", r.status_code == 200 and b"admin_login" in r.data or r.status_code == 200)
        r = c.get("/login")
        html = r.data.decode("utf-8", "replace")
        check("学生登录页无教师/管理员默认账号备注",
              r.status_code == 200 and "teacher123" not in html and "admin123" not in html)
        check("学生登录页含教师/管理员入口链接", "/admin/login" in html)
    else:
        print("（当前无 install.lock，跳过已安装态检查）")

    print(f"\n结果：通过 {len(PASS)} / 失败 {len(FAIL)}")
    if FAIL:
        print("失败项：", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    main()
