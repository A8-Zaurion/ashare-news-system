# -*- coding: utf-8 -*-
"""
微信推送 —— 买入/卖出即时通知左总（v2.9.7）
通道：PushPlus（个人微信，pushplus.plus，扫码登录拿 token）
规则：
  ① token 配在 模拟盘/配置.yaml 的「推送token」（自包含，不依赖主系统 settings）
  ② 未配置 token 或关闭开关 → 静默跳过（绝不影响交易本身）
  ③ 买入成交立刻推：买什么、多少钱、竞价涨幅
  ④ 卖出成交立刻推：卖什么、赚/亏多少、什么原因卖的
"""
import os
import urllib.request
import urllib.parse

_CFG = None


def _cfg():
    global _CFG
    if _CFG is None:
        try:
            import sys
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            from 每日运行 import load_cfg
            _CFG = load_cfg()
        except Exception:
            _CFG = {}
    return _CFG


def _token_from_env():
    """回退：从 src/配置/secrets.env 读 PUSHPLUS_TOKEN（该文件不入库）"""
    try:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "..", "src", "配置", "secrets.env")
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("PUSHPLUS_TOKEN"):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass
    return ""


def _send(title: str, content: str) -> bool:
    """发 PushPlus；任何失败都吞掉（推送绝不能影响交易）。"""
    cfg = _cfg()
    if not cfg.get("微信推送启用"):
        return False
    token = str(cfg.get("推送token") or "").strip()
    if not token or token.lower() in ("null", "none"):
        token = _token_from_env()   # 回退：yaml 中的 token 已置空，改读 secrets.env
    if not token or token.lower() in ("null", "none"):
        return False
    try:
        data = urllib.parse.urlencode(
            {"token": token, "title": title, "content": content, "template": "txt"}
        ).encode("utf-8")
        req = urllib.request.Request("https://www.pushplus.plus/send", data=data)
        req.add_header("User-Agent", "Mozilla/5.0")
        resp = urllib.request.urlopen(req, timeout=8).read().decode("utf-8", "ignore")
        return '"code":200' in resp
    except Exception:
        return False


def push_buy(code, name, price, shares, amount, gap):
    """买入成交 → 立即推送"""
    nm = name or code
    title = f"📥 模拟盘买入 {nm}({code})"
    content = (
        f"【模拟盘 · 买入成交】\n"
        f"股票：{nm}（{code}）\n"
        f"成交价：{price:.2f} 元\n"
        f"数量：{shares} 股\n"
        f"金额：{amount:,.0f} 元\n"
        f"竞价涨幅：{gap:+.2f}%\n"
        f"策略：持有2天 ｜ 止盈20% ｜ 止损5%\n"
        f"（虚拟交易，未下真实订单）"
    )
    return _send(title, content)


def push_sell(code, name, sell_price, pnl, pnl_pct, reason, hold_days, buy_price):
    """卖出成交 → 立即推送（含盈亏）"""
    nm = name or code
    emoji = "📈" if pnl > 0 else ("📉" if pnl < 0 else "➖")
    title = f"{emoji} 模拟盘卖出 {nm}({code}) {pnl_pct:+.2f}%"
    content = (
        f"【模拟盘 · 卖出成交】\n"
        f"股票：{nm}（{code}）\n"
        f"买入价：{buy_price:.2f} 元\n"
        f"卖出价：{sell_price:.2f} 元\n"
        f"持有：{hold_days} 天（{reason}）\n"
        f"{'─' * 22}\n"
        f"盈亏：{pnl:+,.0f} 元（{pnl_pct:+.2f}%）\n"
        f"（虚拟交易，未下真实订单）"
    )
    return _send(title, content)


def push_sell_review(code, name, pnl_pct, content):
    """卖出复盘 → 推送（v2.9.31 新增：无论盈亏，每笔成交都给左总一份复盘）"""
    nm = name or code
    try:
        pct = float(pnl_pct)
    except Exception:
        pct = 0.0
    emoji = "📈" if pct > 0 else ("📉" if pct < 0 else "➖")
    title = f"{emoji} 模拟盘复盘 {nm}({code}) {pct:+.2f}%"
    return _send(title, content)


def push_text(title: str, content: str) -> bool:
    """通用推送（每日总结等场景用）"""
    return _send(title, content)


if __name__ == "__main__":
    # 自测：python 微信推送.py
    cfg = _cfg()
    print(f"推送开关: {cfg.get('微信推送启用')}")
    print(f"token: {'已配置' if str(cfg.get('推送token') or '').strip() else '未配置'}")
    ok = _send("🧪 模拟盘推送测试", "如果你收到这条，说明微信推送已打通。")
    print("测试发送:", "✅ 成功，请查微信" if ok else "❌ 失败（检查 token / 网络）")
