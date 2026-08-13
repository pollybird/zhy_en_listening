# 钟毓英语听力系统（Flask + MySQL）

面向师生的在线英语听力练习系统。教师后台批量/单独录入听力原文与题目，
通过 Edge-TTS 自动生成听力音频并本地缓存；学生微信授权登录、在线收听、作答练习；
管理员后台管理教师账号并查看全局统计。首次访问提供图形化初始化向导，无需手工建库建表。

## 技术栈

- **后端**：Flask 3 + SQLAlchemy + Flask-Migrate
- **数据库**：MySQL / MariaDB（utf8mb4）
- **音频**：Edge-TTS（多角色分段合成）+ ffmpeg（拼接为单个 ogg）
- **异步任务**：Celery + Redis（音频生成、状态机、失败重试）
- **登录**：微信网页授权登录（真实 OAuth，未配置时回退本地模拟）+ 教师/管理员账号密码登录
- **富文本**：CKEditor 5（大题说明支持表格/图片，图片本地落盘）
- **初始化**：首次访问图形化安装向导（数据库配置、账号创建、微信设置）

## 角色与入口

- **学生**：`/login`，微信授权登录（真实 OAuth，未启用时回退本地模拟登录）。
- **教师**：`/admin/login`（教师 Tab），账号密码登录，进入题库管理后台。
- **管理员**：`/admin/login`（管理员 Tab），账号密码登录，进入管理后台 `/admin/`。

## 功能模块

1. 用户登录与权限（学生微信登录 / 教师、管理员账号登录 / 三角色隔离）
2. 教师后台题库管理（原文录入含【A】【B】角色标记、大题说明富文本、图文选项题目、
   一对一/一对多题型、空题干音频题、音频试听、排序启停）
3. 音频异步生成与缓存（Edge-TTS → ogg、防重复生成、失败重试、缓存清理）
4. 学生前端练习（播放次数限 2 次、禁拖拽/循环、共用音频计数、作答解析、按学段筛选）
5. 练习记录与错题本（统计、历史回溯、错题归集、订正机制、复盘无限回放）
6. 管理员后台（教师账号 CRUD、全局统计：访问量 / 内容规模 / 作答量 / 教师工作量）
7. 首次访问初始化向导（数据库连接、微信登录、管理员/教师账号、一键建表）

## 目录结构

```
enListening/
├── app/
│   ├── __init__.py          # 应用工厂 + Celery 绑定 + 安装守卫 + 访问日志
│   ├── extensions.py        # db / migrate / celery 实例
│   ├── models/              # 6 张核心数据表
│   ├── blueprints/          # auth / teacher / student / media / admin / install 蓝图
│   ├── services/            # 音频、认证、上传、角色标记解析、微信 OAuth、安装向导
│   ├── templates/           # 教师后台 + 学生前端 + 管理后台 + 安装向导页面
│   └── static/              # css / js（含听力播放器、本地 CKEditor）
├── config.py                # 配置（环境变量）
├── run.py                   # Flask 入口
├── celery_worker.py         # Celery worker 入口
├── scripts/
│   ├── db_setup.sql         # 创建数据库与应用账号（需管理员执行，向导可替代）
│   ├── init_db.py           # 建表 + 种子数据（向导可替代）
│   └── e2e_*.py             # 端到端测试脚本（安装/后台/题库/学段筛选等）
├── requirements.txt
├── .env.example             # 环境变量模板
├── wechat_config.example.json  # 微信登录配置模板（真实值写入 wechat_config.json）
└── install.lock             # 安装完成标记（运行时生成，不入库）
```

## 快速启动

### 1. 安装依赖（已使用虚拟环境）

```bash
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

系统需已安装 `ffmpeg`、`redis-server`、`mysql/mariadb`。

### 2. 首次访问初始化向导（推荐）

无需手工建库建表。直接启动服务（见下一步），首次访问任意页面会自动跳转到
**初始化向导** `http://127.0.0.1:5000/install`，按分步表单填写：

1. **数据库连接**：主机、端口、账号、密码、库名（可点「测试连接」实时校验；
   库不存在会自动创建）。
2. **微信登录**：勾选是否启用真实微信登录，启用则填 AppID / Secret /
   回调地址 / 授权作用域。
3. **管理员账号**：设置初始管理员用户名与密码（密码≥6 位）。
4. **教师账号**：可选，勾选后填写教师账号与密码。

提交后向导会：测试数据库 → 写入 `.env`（DB 配置）→ 建表并创建账号 →
写入 `wechat_config.json` → 生成 `install.lock` 安装标记。

> ⚠️ 完成后需**重启 Flask 服务**，使应用加载新的数据库配置（`config.py`
> 在启动时一次性读取 `.env`）。重启后向导入口自动关闭。

> 如需重新初始化：删除项目根目录的 `install.lock` 后重启服务即可再次进入向导。

#### 命令行初始化（备用）

也可跳过向导、手工用脚本初始化（需自行准备 `.env` 与数据库）：

```bash
sudo mysql < scripts/db_setup.sql   # 创建库与应用账号（可选）
./venv/bin/python scripts/init_db.py # 建表 + 种子数据
```

### 3. 启动服务

需开两个终端：

```bash
# 终端 1：Celery worker（处理音频异步生成）
./venv/bin/celery -A celery_worker.celery_app worker --loglevel=info --pool=solo

# 终端 2：Flask 应用
./venv/bin/python run.py
```

访问 http://127.0.0.1:5000

- 首次访问自动跳转初始化向导 `/install`（未安装时）。
- 学生登录：`/login`，点击「微信登录」（真实 OAuth）或「微信一键登录」（未配置时的本地模拟）。
- 教师 / 管理员登录：`/admin/login`（账号密码为初始化向导中自行设置的值）。

### 4. 配置真实微信登录（可选）

学生端默认使用本地模拟登录。要启用真实微信网页授权：

1. 复制配置模板：`cp wechat_config.example.json wechat_config.json`
2. 编辑 `wechat_config.json`（该文件已被 `.gitignore` 忽略，不会入库）：

   ```json
   {
     "enabled": true,
     "appid": "你的AppID",
     "secret": "你的AppSecret",
     "redirect_uri": "https://你的域名/api/auth/wechat/callback",
     "scope": "snsapi_userinfo"
   }
   ```

   - `redirect_uri` 必须是公网可访问的完整地址，且已在微信开放平台/公众号后台
     配置为「网页授权域名」，路径固定为 `/api/auth/wechat/callback`。
   - `scope`：`snsapi_userinfo`（可获取昵称/头像，需用户确认）或
     `snsapi_base`（静默授权，仅拿 openid）。
3. 重启 Flask 服务。登录页学生 Tab 会自动切换为「微信登录」按钮，点击后跳转微信授权，
   授权成功回调后自动登录并进入学生首页。

> 授权流程：`/api/auth/wechat/authorize`（生成带 state 的授权跳转）→ 微信授权页 →
> `/api/auth/wechat/callback`（校验 state、用 code 换 openid/用户信息、落库登录）。
> 配置读取与接口调用见 `app/services/wechat_service.py`（使用标准库 urllib，无需 requests）。

## 关键业务规则

- **音频生成**：仅新增/修改原文内容触发；修改题目/选项/答案不触发。多角色对话
  用 `【A】`/`【B】` 标记，其中 **A/C/E 固定男声、B/D/F 固定女声**（与出现顺序无关，
  由 `config.py` 的 `ROLE_GENDER` + `MALE_VOICE`/`FEMALE_VOICE` 决定），
  后端分配 Edge-TTS 音色分段合成后拼接为单个 ogg。
- **题型**：支持一对一、一对多（共用大题说明 + 多个空）。题干可为空（`stem` 可空），
  用于「问题在音频里、只给选项」的题；前端对空题干显示占位提示。
- **大题说明**：`ListeningText.instruction` 富文本（CKEditor 5），可含表格/图片；
  图片经 `POST /teacher/api/ckeditor/upload` 落盘，学生练习页以 HTML 渲染。
- **播放次数**：单套题共享 2 次，暂停不计入，刷新不重置（存 session）；
  提交后解锁无限回放；错题复盘无限回放。
- **错题本**：答错/未作答自动归集，重复错误叠加次数；重做做对标记订正。
- **学段筛选**：初中 / 高中 / 大学四级 / 大学六级 / 专业四级 / 专业八级。
- **管理后台**：教师账号 CRUD（删除教师保留其内容，`creator_id` 置空计入「未分配」）；
  全局统计基于 `AccessLog`（页面 PV）与内容/作答表聚合。

## 无外网环境说明

Edge-TTS 需联网访问微软服务器。若无外网，音频生成任务会失败并标记 `failed`，
教师可在后台「重试」。种子数据默认不自动生成音频（状态 `none`），需在后台手动
新增/编辑原文触发，或对示例点击重试。
