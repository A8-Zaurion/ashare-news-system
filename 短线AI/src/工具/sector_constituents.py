# -*- coding: utf-8 -*-
"""板块 → 成分股（**只认同花顺**，v2.10.111 · 2026-10-21）。

## 背景（左总 2026-10-21："申万三级全部取消"）
本模块原来有 4 级兜底：内存缓存 → **新浪申万接口** → **东财 BK 接口** → 本地
`sector_constituents.json`（213 个申万板块）。全是**申万口径**，而且每次要打外部网络。

现在板块体系只有**同花顺两类**（行业 90 + 概念 375），成分股都存本地：
  · 行业 → `src/配置/ths_components.json`
  · 概念 → `src/配置/ths_concept_components.json`
  ⇒ 本模块退化成 `src.工具.ths_sector.codes_of()` 的薄封装，**零外部请求、零申万**。

## 语义（重要）
- 板块名**不在同花顺两类里** → 返回 `[]`（不再去申万/东财凑）
- 板块名合法但**成分股还没抓到**（概念每天 15:30 增量抓）→ 也返回 `[]`
- 调用方（`ai_penetration` / `manual_deep`）拿到空就跳过该板块，**不产票**
"""
from __future__ import annotations

from src.工具.ths_sector import codes_of

_MAX_PER_SECTOR = 100      # 单板块最多取多少只（与选股侧保持一致）


def load_from_local() -> int:
    """启动预热：返回「有成分股的同花顺板块数」（只为日志，不发网络请求）。"""
    try:
        from src.工具.ths_sector import industry_names, concept_names, has_stocks
        names = industry_names() + concept_names()
        return sum(1 for n in names if has_stocks(n))
    except Exception:
        return 0


async def get_sector_constituents(sector: str) -> list[str]:
    """板块名 → 成分股代码列表（**同花顺本地文件，零外部请求**）。

    查不到（不在同花顺两类里 / 成分股还没抓）→ `[]`，调用方跳过该板块。
    """
    try:
        codes = codes_of(sector)
    except Exception:
        return []
    return codes[:_MAX_PER_SECTOR] if codes else []
