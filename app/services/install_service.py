"""首次安装向导服务：安装状态、数据库连通性测试、配置写入、建表与账号创建。

设计要点（避免鸡生蛋）：
- 安装标记用项目根 ``install.lock``（JSON），未安装时数据库不可用，标记不能依赖 DB。
- 建库/建表/写账号一律使用向导提交的参数**临时新建 SQLAlchemy engine**，
  不复用全局 ``db``（其 URI 在应用启动时已按旧/空 .env 绑定）。
- 配置写回 ``.env``（DB_*）；应用启动时才读取，故完成后需**重启 Flask** 生效。
"""
import json
import os
import time

import pymysql
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from werkzeug.security import generate_password_hash

# 本文件位于 app/services/ 下，向上两级为项目根
_BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
INSTALL_LOCK_PATH = os.path.join(_BASE_DIR, "install.lock")
_ENV_PATH = os.path.join(_BASE_DIR, ".env")


def is_installed() -> bool:
    """是否已完成安装（存在 install.lock）。"""
    return os.path.exists(INSTALL_LOCK_PATH)


def _build_uri(db_conf: dict) -> str:
    return (
        f"mysql+pymysql://{db_conf['user']}:{db_conf['password']}"
        f"@{db_conf['host']}:{db_conf['port']}/{db_conf['dbname']}?charset=utf8mb4"
    )


def test_connection(host, port, user, password, dbname):
    """测试数据库连通性；库不存在则尝试创建。返回 (ok: bool, message: str)。"""
    try:
        port = int(port)
    except (TypeError, ValueError):
        return False, "端口号必须为数字"
    conn = None
    try:
        # 先连服务（不选库），确保库存在
        conn = pymysql.connect(
            host=host, port=port, user=user, password=password,
            charset="utf8mb4", connect_timeout=6,
        )
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{dbname}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()
    except pymysql.err.OperationalError as exc:
        code = exc.args[0] if exc.args else ""
        if code == 1045:
            return False, "账号或密码错误（Access denied）"
        if code in (2003, 2002):
            return False, f"无法连接到数据库服务：{host}:{port}（服务未启动或地址错误）"
        return False, f"数据库连接失败：{exc}"
    except pymysql.err.MySQLError as exc:
        return False, f"数据库错误：{exc}"
    except Exception as exc:  # noqa: BLE001 统一转可读错误
        return False, f"数据库连接异常：{exc}"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return True, "连接成功，数据库可用"


def write_env(db_conf: dict):
    """把 DB_* 写回 .env，保留其它既有配置行（Redis/目录/SECRET 等不受影响）。"""
    keys = {
        "DB_HOST": str(db_conf["host"]),
        "DB_PORT": str(db_conf["port"]),
        "DB_USER": str(db_conf["user"]),
        "DB_PASSWORD": str(db_conf["password"]),
        "DB_NAME": str(db_conf["dbname"]),
    }
    lines = []
    if os.path.exists(_ENV_PATH):
        with open(_ENV_PATH, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()

    seen = set()
    out = []
    for line in lines:
        stripped = line.strip()
        matched = None
        if stripped and not stripped.startswith("#") and "=" in stripped:
            name = stripped.split("=", 1)[0].strip()
            if name in keys:
                matched = name
        if matched:
            out.append(f"{matched}={keys[matched]}")
            seen.add(matched)
        else:
            out.append(line)
    # 追加缺失的键
    for name, value in keys.items():
        if name not in seen:
            out.append(f"{name}={value}")

    with open(_ENV_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


def create_tables_and_accounts(db_conf: dict, admin: dict, teacher: dict = None):
    """用向导参数临时建 engine，建表并写入管理员/可选教师账号。

    - admin: {"username","password","nickname"?}
    - teacher: 可选 {"username","password","nickname"?}
    幂等：账号已存在则报错（返回抛异常由蓝图捕获）。
    """
    # 延迟导入，避免顶层依赖 app 包初始化顺序
    from ..models import User, Role
    from ..extensions import db

    uri = _build_uri(db_conf)
    engine = create_engine(uri, pool_pre_ping=True)
    try:
        # 建表（基于全局 metadata，与运行时模型一致）
        db.metadata.create_all(engine)

        with Session(engine) as sess:
            # 管理员必建
            if sess.query(User).filter_by(username=admin["username"]).first():
                raise ValueError(f"账号已存在：{admin['username']}")
            sess.add(User(
                username=admin["username"],
                password_hash=generate_password_hash(admin["password"]),
                nickname=admin.get("nickname") or admin["username"],
                role=Role.ADMIN,
            ))
            # 可选教师
            if teacher:
                if teacher["username"] == admin["username"]:
                    raise ValueError("教师账号不能与管理员账号相同")
                if sess.query(User).filter_by(username=teacher["username"]).first():
                    raise ValueError(f"账号已存在：{teacher['username']}")
                sess.add(User(
                    username=teacher["username"],
                    password_hash=generate_password_hash(teacher["password"]),
                    nickname=teacher.get("nickname") or teacher["username"],
                    role=Role.TEACHER,
                ))
            sess.commit()
    finally:
        engine.dispose()


def write_lock(meta: dict):
    """写 install.lock（JSON），记录安装信息便于排查。"""
    payload = {
        "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        **meta,
    }
    with open(INSTALL_LOCK_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
