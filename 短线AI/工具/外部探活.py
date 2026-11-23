# -*- coding: utf-8 -*-
"""外部探活 / 自愈 watchdog —— **独立于服务进程**（v2.10.18，2026-10-07）

## 为什么需要它
自检（`src/调度/自检.py`）是 apscheduler 任务、**跑在服务进程内**：
**服务死 → 进程退出 → 自检代码根本不执行 → 永远发不出告警**。
（2026-09-23 就发现过这个问题，当时加的"服务死活检查"逻辑上同样不成立，已删。）

本脚本由 **Windows 任务计划每 10 分钟**拉起一次，**完全不依赖服务进程**，
所以服务死了它还活着，才能发现并（可选）拉起。

## 设计要点（都是踩过的坑）
1. **零依赖**：不 import 任何 `src.*` 模块 —— 那些 import 可能建库/起调度器，
   在这里会引入副作用甚至互相干扰。token 直接从 `settings.py` 文本里正则取。
2. **自己的日志**：写 `日志/watchdog.log`，**绝不动 `system.log`**
   —— 否则就是"自己把自己的证据擦掉"（2026-10-07 踩过：
   跑 `模拟盘/自检.py` 刷新了 system.log 的 mtime，导致停写检查失真）。
3. **防刷屏**：同一天最多推 1 次微信；连续 2 次拉起都失败就不再重试（避免疯狂重启）。
4. **防误判**：服务启动要 20~30 秒，拉起后必须等够时间再复检，不能立刻判死。

## 用法
- 任务计划：`schtasks /create /tn 短线AI探活 /tr "python 工具/外部探活.py" /sc minute /mo 10`
- 手动跑一次：`python 工具/外部探活.py`
- 演练（只报不拉起、不推微信）：`python 工具/外部探活.py --dry-run`
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ── 常量 ───────────────────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent.parent          # .../短线AI
LOG_DIR = ROOT / "日志"
WATCH_LOG = LOG_DIR / "watchdog.log"
SYS_LOG = LOG_DIR / "system.log"
STATE_FILE = ROOT / "src" / "配置" / ".watchdog_state.json"
SETTINGS = ROOT / "src" / "配置" / "settings.py"

PORT = 8000
HEALTH_URL = f"http://127.0.0.1:{PORT}/api/v1/health"
LOG_STALE_MIN = 30        # system.log 超过这么久没写 = 服务"活着但不工作"
BOOT_WAIT_S = 75          # 拉起后等待服务就绪的秒数
# v2.10.106（2026-10-20）：35 → 75。**实测冷启动要 50 秒**（22:50 那次：50 秒才 200），
#   等 35 秒复检必然"❌ 复检仍不通" ⇒ 每天白白消耗 fail_count，两次之后就不再自动拉起了。
PYTHON = r"C:\Users\44924\AppData\Local\Programs\Python\Python311\python.exe"
BEIJING = timezone(timedelta(hours=8))


def _now() -> datetime:
    return datetime.now(BEIJING)


def _log(msg: str) -> None:
    line = f"[{_now():%Y-%m-%d %H:%M:%S}] {msg}"
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(WATCH_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    print(line, flush=True)


def _load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state(st: dict) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        _log(f"⚠ 状态写入失败: {e}")


def _token() -> str:
    """从 settings.py 文本里取 token（避免 import 项目模块）。"""
    try:
        m = re.search(r'PUSHPLUS_TOKEN\s*:\s*str\s*=\s*"([^"]+)"', SETTINGS.read_text(encoding="utf-8"))
        return m.group(1) if m else ""
    except Exception:
        return ""


def _notify(title: str, content: str) -> bool:
    """pushplus 推送（urllib 直发，零依赖）。"""
    tok = _token()
    if not tok:
        _log("⚠ 未取到 PUSHPLUS_TOKEN，跳过推送")
        return False
    body = json.dumps({"token": tok, "title": title, "content": content,
                       "template": "markdown"}).encode("utf-8")
    req = urllib.request.Request(
        "http://www.pushplus.plus/send",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            resp = json.loads(r.read().decode("utf-8"))
        if resp.get("code") == 200:
            return True
        # 🔴 2026-10-07 踩坑：**漏传 token** → pushplus 返回 {"code":999,"data":"token不能为空"}，
        #    但 HTTP 状态仍是 200 —— 只看 HTTP 会误判成"推送成功"，告警就静默丢了。
        #    所以必须校验业务 code，并把响应原文记进日志。
        _log(f"⚠ 推送被拒：{resp}")
        return False
    except Exception as e:
        _log(f"⚠ 推送异常：{type(e).__name__}: {e}")
        return False


def _port_open() -> bool:
    """端口是否有人监听（比 HTTP 更直接：服务可能活着但路由挂了）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(3)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def _http_ok() -> bool:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=8) as r:
            return r.status == 200
    except Exception:
        return False


def _log_stale_min() -> float:
    try:
        if not SYS_LOG.exists():
            return -1.0
        return (time.time() - SYS_LOG.stat().st_mtime) / 60
    except Exception:
        return -1.0


def _spawn_service() -> bool:
    """以**分离进程**拉起主服务。

    ⚠️ 必须 detached：否则本脚本退出后子进程被连带回收
    （2026-10-07 事故的根因就是用会话级临时后台任务起服务）。
    """
    if not os.path.exists(PYTHON):
        _log(f"✗ 找不到 python: {PYTHON}")
        return False
    out = open(LOG_DIR / "main_restart.log", "a", encoding="utf-8")
    flags = 0
    for name in ("DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW"):
        flags |= getattr(subprocess, name, 0)
    try:
        subprocess.Popen(
            [PYTHON, "-u", "-m", "src.main"],
            cwd=str(ROOT), stdout=out, stderr=subprocess.STDOUT,
            creationflags=flags, close_fds=True,
        )
        _log("→ 已发起拉起命令（detached）")
        return True
    except Exception as e:
        _log(f"✗ 拉起失败: {type(e).__name__}: {e}")
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只检测，不拉起不推送")
    args = ap.parse_args()

    st = _load_state()
    today = _now().strftime("%Y-%m-%d")
    if st.get("date") != today:                 # 每天重置
        st = {"date": today}
    st["last_run"] = _now().strftime("%H:%M:%S")

    port_ok = _port_open()
    stale = _log_stale_min()
    _log(f"巡检：端口 {'通' if port_ok else '不通'}｜system.log {stale:.1f} 分钟前写入")

    # ── 情况 1：一切正常 ──
    if port_ok and (stale < LOG_STALE_MIN or stale < 0):
        if st.get("recovered_today"):
            st.pop("recovered_today")
            st["alerted"] = today            # 今天已提醒过恢复，不再重复
        st["fail_count"] = 0
        _save_state(st)
        return 0

    # ── 情况 2：服务死了 / 卡住了 ──
    reason = "服务未监听 :8000" if not port_ok else f"端口在但日志停写 {stale:.0f} 分钟（服务可能卡死）"
    _log(f"🔴 异常：{reason}")

    if args.dry_run:
        _log("（dry-run：跳过拉起与推送）")
        return 2

    st["fail_count"] = int(st.get("fail_count", 0)) + 1

    # 防疯狂重试：同一天已经连续失败 2 次就不再自动拉起（可能是配置坏了，重启也没用）
    if st["fail_count"] <= 2:
        _spawn_service()
        _log(f"等待 {BOOT_WAIT_S} 秒后复检…")
        time.sleep(BOOT_WAIT_S)
        if _port_open() and _http_ok():
            _log("✅ 复检通过：服务已恢复")
            st["fail_count"] = 0
            st["recovered_today"] = True
            _save_state(st)
            return 0
        _log("❌ 复检仍不通")
    else:
        _log(f"⏭ 今天已连续失败 {st['fail_count']} 次，不再自动拉起（直接告警）")

    st["fail_count"] = st["fail_count"]  # 保持计数，用于告警文案
    _save_state(st)

    # ── 推送（每天最多 1 次）──
    if st.get("alerted") != today:
        ok = _notify(
            "🔴 短线AI 服务异常",
            f"**时间**：{_now():%m-%d %H:%M}\n\n"
            f"### 异常\n{reason}\n\n"
            f"- 自动拉起：{'已尝试' if st['fail_count'] <= 2 else '今日已连续失败 ≥3 次，未再尝试'}\n"
            f"- `netstat -ano | grep :8000` 确认端口\n"
            f"- 手动拉起：双击桌面 `总看板.vbs`\n\n"
            "---\n（外部 watchdog · 与服务进程无关）",
        )
        if ok:
            st["alerted"] = today
            _save_state(st)
            _log("📤 已推送微信")
        else:
            _log("📤 推送失败（明日再试）")
    else:
        _log("今天已告警过，不重复推送")
    return 1


if __name__ == "__main__":
    sys.exit(main())
