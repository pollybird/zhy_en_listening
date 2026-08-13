"""微信网页授权（OAuth2）服务。

配置来自项目根目录的独立文件 ``wechat_config.json``（便于真实环境手工修改，
不入库；模板见 ``wechat_config.example.json``）。venv 未安装 requests，
因此统一使用标准库 ``urllib`` 发起 HTTP 请求。

网页授权标准流程：
1. 引导用户跳转到 authorize 地址（携带 appid/redirect_uri/scope/state）。
2. 用户同意后微信重定向回 redirect_uri，附带 ``code`` 与 ``state``。
3. 用 code 调用 ``sns/oauth2/access_token`` 换取 access_token + openid。
4. （scope=snsapi_userinfo 时）调用 ``sns/userinfo`` 拉取昵称/头像。
"""
import json
import os
import urllib.parse
import urllib.request

# wechat_config.json 位于项目根目录（本文件位于 app/services/ 下，向上两级）
_BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_CONFIG_PATH = os.path.join(_BASE_DIR, "wechat_config.json")

AUTHORIZE_URL = "https://open.weixin.qq.com/connect/oauth2/authorize"
ACCESS_TOKEN_URL = "https://api.weixin.qq.com/sns/oauth2/access_token"
USERINFO_URL = "https://api.weixin.qq.com/sns/userinfo"

_HTTP_TIMEOUT = 8


class WechatError(RuntimeError):
    """微信授权流程中的可预期错误（配置缺失、接口报错等）。"""


def load_config():
    """读取独立 JSON 配置。文件缺失或解析失败时返回安全的默认（未启用）。"""
    default = {
        "enabled": False,
        "appid": "",
        "secret": "",
        "redirect_uri": "",
        "scope": "snsapi_userinfo",
    }
    try:
        with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, ValueError, OSError):
        return default
    # 仅取需要的键，忽略注释类字段（以下划线开头）
    for k in default:
        if k in data:
            default[k] = data[k]
    return default


def is_enabled():
    """是否已启用真实微信登录（enabled 且 appid/secret 均已填写）。"""
    cfg = load_config()
    return bool(cfg["enabled"] and cfg["appid"] and cfg["secret"])


def write_config(cfg: dict):
    """覆盖式写入 wechat_config.json（供安装向导使用）。

    仅保存需要的字段，未提供的键使用安全默认（enabled=False）。
    """
    default = {
        "enabled": False,
        "appid": "",
        "secret": "",
        "redirect_uri": "",
        "scope": "snsapi_userinfo",
    }
    out = {k: cfg.get(k, default[k]) for k in default}
    out["enabled"] = bool(out["enabled"])
    with open(_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


def build_authorize_url(state: str) -> str:
    """构造引导用户授权的跳转地址。"""
    cfg = load_config()
    if not is_enabled():
        raise WechatError("微信登录未启用或未配置 AppID/Secret")
    if not cfg["redirect_uri"]:
        raise WechatError("未配置 redirect_uri（授权回调地址）")
    params = {
        "appid": cfg["appid"],
        "redirect_uri": cfg["redirect_uri"],
        "response_type": "code",
        "scope": cfg.get("scope") or "snsapi_userinfo",
        "state": state,
    }
    # 微信要求 authorize 链接以 #wechat_redirect 结尾
    return f"{AUTHORIZE_URL}?{urllib.parse.urlencode(params)}#wechat_redirect"


def _get_json(url: str, params: dict) -> dict:
    """GET 请求并解析 JSON；网络异常统一抛 WechatError。"""
    full = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(full, headers={"User-Agent": "enListening/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001 网络/超时统一转业务异常
        raise WechatError(f"请求微信接口失败：{exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise WechatError("微信接口返回非 JSON 数据") from exc
    if isinstance(data, dict) and data.get("errcode"):
        raise WechatError(
            f"微信接口错误 errcode={data.get('errcode')} errmsg={data.get('errmsg')}"
        )
    return data


def exchange_code(code: str) -> dict:
    """用 code 换取 access_token + openid（含 scope）。"""
    cfg = load_config()
    if not is_enabled():
        raise WechatError("微信登录未启用或未配置 AppID/Secret")
    return _get_json(ACCESS_TOKEN_URL, {
        "appid": cfg["appid"],
        "secret": cfg["secret"],
        "code": code,
        "grant_type": "authorization_code",
    })


def fetch_userinfo(access_token: str, openid: str) -> dict:
    """拉取用户昵称/头像（需 scope=snsapi_userinfo）。失败时返回空信息。"""
    return _get_json(USERINFO_URL, {
        "access_token": access_token,
        "openid": openid,
        "lang": "zh_CN",
    })
