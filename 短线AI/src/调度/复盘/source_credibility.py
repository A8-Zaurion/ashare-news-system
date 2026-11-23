"""
消息源可信度追踪 — 记录每个源的消息准确率，自动调整权重。
"""
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
CRED_FILE = Path(__file__).parent.parent.parent.parent / "config" / "credibility.json"


def _load() -> dict:
    if not CRED_FILE.exists():
        return {}
    return json.loads(CRED_FILE.read_text(encoding="utf-8")) or {}


def _save(data: dict) -> None:
    CRED_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


async def update_credibility(source_id: str, was_accurate: bool) -> None:
    """记录一条消息的准确与否。was_accurate=True表示消息后来被验证为真。"""
    data = _load()
    if source_id not in data:
        data[source_id] = {"total": 0, "accurate": 0, "false": 0, "score": 100}
    data[source_id]["total"] += 1
    if was_accurate:
        data[source_id]["accurate"] += 1
    else:
        data[source_id]["false"] += 1
    data[source_id]["score"] = round(
        data[source_id]["accurate"] / data[source_id]["total"] * 100, 1
    )
    _save(data)


async def get_credibility_report() -> str:
    """返回各源可信度排行。"""
    data = _load()
    if not data:
        return "暂无数据，系统运行2天后自动生成"

    ranked = sorted(data.items(), key=lambda x: x[1]["score"], reverse=True)
    lines = ["## 📊 消息源可信度", ""]
    for source, stats in ranked:
        icon = "🟢" if stats["score"] >= 80 else "🟡" if stats["score"] >= 60 else "🔴"
        lines.append(f"{icon} {source}: {stats['score']}% ({stats['accurate']}/{stats['total']})")
    return "\n".join(lines)
