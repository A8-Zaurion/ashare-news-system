"""
HTTP 请求工具 — httpx 连接池，proxy=None 绕过代理，复用连接。

v2.10.38（2026-10-13 左总"短线看板又没啦"）：**连接池自愈**。
  故障现象：服务跑久了（1~2 小时）后，`/api/v1/board/links`、`/api/v1/board/summary`
  一律卡 25~35 秒后超时 → 看板全空。实测取证：
    · 卡住期间服务进程**零对外连接**（netstat 无 SYN_SENT）⇒ 不是在拨号，是**在等连接池槽位**
    · 耗时恰是「每请求超时 × 域名数 × 波次」的整数倍（8s×2×2=32s，与实测 32.13s 吻合）
    · 全新进程 0.3 秒就成功 ⇒ 上游腾讯没问题，是**本进程的连接池坏了**
  根因：看板接口被浏览器 30 秒 `AbortController` 取消时，正在 `await` 的请求被 task 取消，
  httpcore 连接池的槽位（`anyio.Semaphore`）**没被归还** → 泄漏累积 → 池子彻底卡死
  （前端每 15 秒轮询一轮，接口一旦 >30s 就每轮必被取消 ⇒ 雪崩）。
  修法：连续失败到阈值就**重建客户端**（换一个干净的池子），让系统自己缓过来。
  ⚠️ 同时补上失败日志 —— 原来 `curl_get` 把异常吞成 `(-1, err)` 且不记日志，
     导致这次故障在 `system.log` 里**一条线索都没有**，只能靠 netstat 反推。
"""

import json
import random
from typing import Any
import httpx

from src.工具.logging_config import get_logger

logger = get_logger(__name__)

# User-Agent 轮换池
_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:128.0) Gecko/20100101 Firefox/128.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/17.5 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Edg/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
]

# 全局连接池（复用以提高性能）
_client: httpx.AsyncClient | None = None

# ══════════════════════════════════════════════════════════════════
# 🔴 v2.10.120（2026-10-21 看板闪烁/卡死的"放大器"）：
#   原来是**全局**一个 `_CONSEC_FAIL`：任何域名连错 3 次就 `aclose()` 整个 client。
#   后果：腾讯行情连不上（今天 1,695 次失败）→ 每隔几秒重建一次整个池子
#   （今日实测 412 次）→ **打断 cls/新浪/每经等正在进行的请求** → 它们也失败
#   → 又触发重建 ⇒ 一个域名的病，被放大成全部抓取源+看板的病。
#   现在：① 失败按**域名**独立计数；② 单域名失败到 8 次 → **只熔断该域名 60 秒**
#        （期间直接返回失败，不再发请求、不占连接、不刷日志）；
#        ③ 只有当**≥2 个不同域名同时**在失败时，才判定是池子/链路坏了去重建 client
#        （这才是 v2.10.38 真正要兜的场景）。
# ══════════════════════════════════════════════════════════════════
_FAILS: dict[str, int] = {}          # host -> 连续失败次数
_FAIL_UNTIL: dict[str, float] = {}   # host -> 熔断到期时间戳
_FAIL_LIMIT = 8                      # 单域名连续失败几次 → 熔断该域名
_BREAK_SECS = 60.0                   # 熔断时长
_RESET_NEED_HOSTS = 2                # ≥2 个域名同时失败 ≥3 次 → 认定池子坏了，重建 client


def _host_of(url: str) -> str:
    """从 URL 取 host（失败就给前 40 字符，够区分了）。"""
    try:
        return url.split("//", 1)[1].split("/", 1)[0]
    except Exception:
        return url[:40]


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            timeout=15,
            proxy=None,
            follow_redirects=True,
            # v2.10.38：显式限制 + 保活过期 —— 半死连接到点自动淘汰，不会一直占着池子
            limits=httpx.Limits(max_connections=50, max_keepalive_connections=20,
                                keepalive_expiry=30.0),
            headers={
                "User-Agent": random.choice(_USER_AGENTS),
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Accept-Encoding": "gzip, deflate",
            },
        )
    return _client


async def _reset_client(reason: str) -> None:
    """丢掉当前客户端、重建一个干净的（连接池槽位泄漏自愈）。

    ⚠️ 必须 `await aclose()`：不关就丢引用会把旧池子的 socket 泄漏在系统里。
    """
    global _client
    old, _client = _client, None
    if old is not None:
        try:
            await old.aclose()
        except Exception:
            pass
    logger.warning(f"http 客户端已重建（{reason}）—— 疑似连接池槽位泄漏，已自愈")


def _rotate_ua() -> None:
    c = _get_client()
    c.headers["User-Agent"] = random.choice(_USER_AGENTS)


async def curl_get(url: str, timeout: int = 15, referer: str = "",
                   headers: dict[str, str] | None = None) -> tuple[int, str]:
    """GET 请求，返回 (status_code, text)。

    v2.9.50：新增可选 headers —— 部分接口要求自定义请求头
    （如金十 flash-api 必须带 x-app-id / x-version，缺则恒 502）。

    v2.10.38：失败记日志 + 连续失败触发连接池自愈（见文件头）。
    v2.10.120：失败计数**按域名隔离** + 单域名熔断 60 秒（见上方说明）。
    """
    import time as _t
    host = _host_of(url)

    # ③ 熔断中 → 直接返回失败，不发请求、不占连接、不刷日志（避免日志洪水）
    _until = _FAIL_UNTIL.get(host, 0)
    if _until and _t.time() < _until:
        return (-1, f"circuit-open({host})")

    client = _get_client()
    _rotate_ua()
    h = dict(headers or {})
    if referer:
        h["Referer"] = referer
    try:
        resp = await client.get(url, timeout=timeout, headers=h or None)
        _FAILS[host] = 0              # ① 只清本域名
        _FAIL_UNTIL.pop(host, None)
        return (resp.status_code, resp.text)
    except Exception as e:
        # ① 只累本域名
        _n = _FAILS.get(host, 0) + 1
        _FAILS[host] = _n
        logger.warning(f"GET 失败[{_n}] {type(e).__name__}: {e} | {url[:90]}")

        # ② 单域名到阈值 → 熔断它，不影响任何其他域名
        if _n >= _FAIL_LIMIT:
            _FAIL_UNTIL[host] = _t.time() + _BREAK_SECS
            _FAILS[host] = 0
            logger.warning(f"[{host}] 连续 {_FAIL_LIMIT} 次失败 → 熔断 {int(_BREAK_SECS)}s"
                           f"（仅该域名，其他源不受影响）")

        # ③ 只有"多个域名同时在失败"才重建 client —— 那才是池子/链路整体坏了
        if sum(1 for v in _FAILS.values() if v >= 3) >= _RESET_NEED_HOSTS:
            for _k in list(_FAILS):
                _FAILS[_k] = 0
            await _reset_client(f"多个域名同时连续失败：{type(e).__name__}")
        return (-1, str(e))


async def curl_get_json(url: str, timeout: int = 15, referer: str = "",
                        headers: dict[str, str] | None = None) -> dict[str, Any]:
    """GET 请求并解析为 JSON。支持 JSONP (jsonpCallback({...}))。"""
    _, text = await curl_get(url, timeout, referer, headers)
    if text:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            import re
            # JSONP 回调格式：callback({...})
            match = re.search(r'\{.*\}', text, re.DOTALL)
            if match:
                try:
                    return json.loads(match.group())
                except json.JSONDecodeError:
                    pass
    return {}


async def curl_post_form(url: str, data: dict, timeout: int = 15, referer: str = "") -> dict[str, Any]:
    """POST 表单请求并解析为 JSON。"""
    from urllib.parse import urlencode
    client = _get_client()
    _rotate_ua()
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if referer:
        headers["Referer"] = referer
    try:
        resp = await client.post(url, data=urlencode(data), timeout=timeout, headers=headers)
        if resp.status_code == 200:
            return resp.json()
        return {}
    except Exception:
        return {}


async def close_client() -> None:
    global _client
    if _client and not _client.is_closed:
        await _client.aclose()
        _client = None
