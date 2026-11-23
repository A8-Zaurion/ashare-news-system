"""
AI 推断过程记录（v2.7.32）— 边推断边把文字写进记录文件，用户随时可看。
v2.7.33：加内存缓冲——推断文字同时存内存，供实时看板接口读取（3秒轮询）。
v2.7.34：晚开机/服务重启后从当天存档文件自动恢复 + 跨天内存清空——
  用户任何时候打开看板，都能看到当天完整的推断过程（"以前遇到的问题一次处理好"）。
v2.7.37：按交易日严格隔离（用户："第二天的时候才都没有了，都消失了，然后第二天再重新开始"）——
  * 跨天/非交易日（周末/节假日）一律清空内存、重置恢复标志——第二天看板显示"等待"，不显示昨天的
  * 非交易日（周末/节假日）不恢复文件、返回空——周日打开看板推断流永远"等待"，不显示任何内容
  * 交易日：9:00 选股写入 → 左边开始显示；晚开机/服务重启仍能从当天文件恢复（v2.7.34 保留）

文件位置：短线AI/日志/推断记录/YYYY-MM-DD.md（按天分文件，追加不覆盖）
实时看板：GET /api/v1/inference_log（dashboard.py 提供）
用户需求："你边推断的时候边形成文字，我可以看到"（2026-08-29）
"""
import datetime
from collections import deque
from pathlib import Path

_LOG_DIR = Path(__file__).parent.parent.parent / "日志" / "推断记录"

# v2.7.33：内存缓冲（最近 1000 条，最新在前由接口反转），看板实时读
_RECENT: deque = deque(maxlen=1000)
_last_date: str = ""   # v2.7.34：跨天清空标记（昨天的记录不混进今天看板）
_loaded: bool = False  # v2.7.34：是否已从当天文件恢复过（只恢复一次）


def _today_file() -> Path:
    _LOG_DIR.mkdir(parents=True, exist_ok=True)
    return _LOG_DIR / f"{datetime.datetime.now():%Y-%m-%d}.md"


def _is_trading_day() -> bool:
    """今天是否交易日（周一~周五且非节假日，北京时间）。"""
    try:
        from src.工具.trading_window import is_trading_day
        return is_trading_day(datetime.datetime.now())
    except Exception:
        return True  # 判断失败不阻塞（保守：当作交易日）


def _reset_day() -> None:
    """跨天/非交易日清空内存 + 重置恢复标志（v2.7.37）。

    用户规则："第二天的时候才都没有了，都消失了，然后第二天再重新开始"。
    """
    global _last_date, _loaded
    today = datetime.datetime.now().strftime("%Y-%m-%d")
    if _last_date != today:
        _RECENT.clear()
        _last_date = today
        _loaded = False  # 允许从新一天的文件恢复（v2.7.34 晚开机场景）


def _load_from_file() -> None:
    """内存空时从当天存档文件恢复——晚开机/服务重启后，看板仍能看到当天推断过程。

    文件格式（本模块自己写的，可靠解析）：
        ## HH:MM:SS 阶段名
        - 内容行

    v2.7.37：非交易日（周末/节假日）不恢复——用户"第二天都消失，重新开始"。
    """
    global _loaded
    if _loaded:
        return
    _loaded = True
    if not _is_trading_day():
        return  # v2.7.37：周末/节假日不显示任何推断记录
    try:
        path = _today_file()
        if not path.exists():
            return
        cur = None
        for ln in path.read_text(encoding="utf-8").splitlines():
            if ln.startswith("## "):
                rest = ln[3:].strip()
                ts, _, stage = rest.partition(" ")
                cur = {"ts": ts, "stage": stage, "lines": []}
                if cur["stage"]:
                    _RECENT.append(cur)
            elif ln.startswith("- ") and cur is not None:
                cur["lines"].append(ln[2:])
    except Exception:
        pass  # 恢复失败不影响看板（只是暂时空白）


def append_inference(stage: str, lines: list[str]) -> None:
    """追加一段推断记录。

    Args:
        stage: 阶段名，如 "AI初筛" / "AI深读（推断受益股）" / "六问穿透"
        lines: 内容行（每行会自动加 "- " 前缀）
    """
    if not lines:
        return
    try:
        now = datetime.datetime.now()
        ts = now.strftime("%H:%M:%S")
        today = now.strftime("%Y-%m-%d")
        # v2.7.34/37：跨天清空内存（文件已按天存档，昨天的记录不混进今天看板）
        _reset_day()
        # 文件存档（按天，追加不覆盖）
        path = _today_file()
        block = [f"\n## {ts} {stage}"] + [f"- {line}" for line in lines]
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n".join(block) + "\n")
        # v2.7.33：内存缓冲（实时看板）
        _RECENT.append({"ts": ts, "stage": stage, "lines": list(lines)})
    except Exception:
        pass  # 记录失败不影响选股主流程


def recent_inferences(limit: int = 100) -> list[dict]:
    """最近 N 条推断记录（最新在前），供实时看板接口。

    v2.7.34：内存为空时先从当天存档文件恢复——晚开机/服务重启后看板不空白。
    v2.7.37：跨天/非交易日先清空（第二天全部消失）；非交易日直接返回空（周末显示"等待"）。
    """
    _reset_day()  # v2.7.37：跨天清空——"第二天都消失，重新开始"
    if not _is_trading_day():
        _RECENT.clear()  # v2.7.37：非交易日彻底清空（周末/节假日显示"等待"）
        return []  # v2.7.37：周末/节假日推断流永远"等待"
    if not _RECENT:
        _load_from_file()
    return [{"ts": r["ts"], "stage": r["stage"], "lines": r["lines"]}
            for r in reversed(_RECENT)][:max(1, limit)]
