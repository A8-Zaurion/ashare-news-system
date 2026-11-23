# -*- coding: utf-8 -*-
"""同花顺板块体系（**行业板块 + 概念板块**）—— 全链路板块名的唯一口径。

## 铁律（2026-10-21 左总）
板块**只有同花顺的两类**：行业板块（90 个）+ 概念板块（375 个），与手机版同花顺一致。
**申万三级一律不许出现**，从消息到板块、板块到个股全用这两套。

## 两类数据分开存（关键）
| 用途 | 数据 | 文件 | 说明 |
|---|---|---|---|
| **合法板块名**（白名单/校验） | 行业 keys + 概念 keys | `ths_components.json` / `ths_concepts.json` | 概念清单 375 个**一次就全有**，不依赖成分股 |
| **板块→个股**（查成分股） | 各板块 stocks | `ths_components.json` / `ths_concept_components.json` | 概念成分股由 playwright 每天 15:30 抓 |

⚠️ 为什么分开：白名单必须是「AI 说得对就能过」，不能因为成分股还没抓到就把正确板块名判非法；
   但查成分股时确实只有抓到的才有票 ⇒ 查不到就返回 []，下游跳过该板块（不展示空板块）。

## 用法
```
from src.工具.ths_sector import (ths_sector_names, is_ths_sector, is_concept,
                                 codes_of, stocks_of, normalize_by_codes)
ths_sector_names()        # 行业 90 + 概念 375 全部合法名
is_ths_sector("机器人")    # True（概念，即使成分股还没抓也算合法）
codes_of("机器人")         # ['300024', ...]；没抓到成分股 → []
```
"""
from __future__ import annotations

import json
from pathlib import Path

_CFG = Path(__file__).resolve().parent.parent / "配置"

_IND_NAMES: set[str] = set()      # 行业 90（白名单）
_CON_NAMES: set[str] = set()      # 概念 375（白名单）
_IND_CODES: dict[str, list[dict]] = {}
_CON_CODES: dict[str, list[dict]] = {}
_LOADED = False

MIN_HIT = 2        # 成分股反查：至少命中 2 只
MIN_RATIO = 0.5    # 成分股反查：至少一半的票落在同一板块


def _json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _sectors_with_stocks(path: Path, key: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for name, v in ((_json(path).get(key) or {})).items():
        st = v.get("stocks") if isinstance(v, dict) else None
        if isinstance(st, list) and st:
            out[name] = [{"code": str(s.get("code")), "name": s.get("name") or ""}
                         for s in st if s.get("code")]
    return out


def reload() -> None:
    """清缓存（成分股/清单文件更新后调用）。"""
    global _LOADED
    _LOADED = False


def _ensure() -> None:
    global _LOADED, _IND_NAMES, _CON_NAMES, _IND_CODES, _CON_CODES
    if _LOADED:
        return
    # 行业：ths_components.json（keys = 90 行业，sectors[x].stocks = 成分股）
    ind = _json(_CFG / "ths_components.json").get("sectors") or {}
    _IND_NAMES = {k for k in ind.keys() if not k.startswith("_")}
    _IND_CODES = _sectors_with_stocks(_CFG / "ths_components.json", "sectors")
    # 概念：ths_concepts.json（keys = 375 概念清单）；成分股另存 ths_concept_components.json
    con = _json(_CFG / "ths_concepts.json").get("concepts") or {}
    _CON_NAMES = {k for k in con.keys() if not k.startswith("_")}
    _CON_CODES = _sectors_with_stocks(_CFG / "ths_concept_components.json", "concepts")
    _LOADED = True


def industry_names() -> list[str]:
    _ensure()
    return sorted(_IND_NAMES)


def concept_names() -> list[str]:
    _ensure()
    return sorted(_CON_NAMES)


def ths_sector_names() -> list[str]:
    """行业 90 + 概念 375 的**全部合法板块名**（白名单用，不依赖成分股是否已抓）。"""
    _ensure()
    return sorted(_IND_NAMES | _CON_NAMES)


def is_ths_sector(name: str) -> bool:
    """是否同花顺板块（行业或概念，精确匹配，不做模糊）。"""
    if not name:
        return False
    _ensure()
    return name in _IND_NAMES or name in _CON_NAMES


def is_industry(name: str) -> bool:
    _ensure()
    return name in _IND_NAMES


def is_concept(name: str) -> bool:
    _ensure()
    return name in _CON_NAMES


def has_stocks(name: str) -> bool:
    """该板块是否已抓到成分股（决定「板块→个股」能不能做）。"""
    _ensure()
    return bool(_IND_CODES.get(name) or _CON_CODES.get(name))


def codes_of(name: str) -> list[str]:
    """板块名 → 成分股代码列表（本地文件，零外部请求）；没抓到 → []。"""
    if not name:
        return []
    _ensure()
    st = _IND_CODES.get(name) or _CON_CODES.get(name) or []
    return [s["code"] for s in st]


def stocks_of(name: str) -> list[dict]:
    """板块名 → [{"code","name"}]。"""
    if not name:
        return []
    _ensure()
    return list(_IND_CODES.get(name) or _CON_CODES.get(name) or [])


def normalize_by_codes(codes, scope: str = "industry") -> tuple[str | None, int, float]:
    """用成分股反查同花顺板块。

    Args:
        scope: "industry"（默认，只查行业 90）/ "concept"（只查概念）/ "all"

    ⚠️ 默认只查行业：概念名常与行业名重合（"证券"/"电力"），
       混着查会把一个行业板块映射成同名概念，语义变窄。
    Returns: (板块名 | None, 命中数, 占比)
    """
    cs = {str(c).strip() for c in (codes or []) if str(c or "").strip()}
    if not cs:
        return None, 0, 0.0
    _ensure()
    pools: list[dict[str, list[dict]]] = []
    if scope in ("industry", "all"):
        pools.append(_IND_CODES)
    if scope in ("concept", "all"):
        pools.append(_CON_CODES)
    best_name, best_hit = None, 0
    for pool in pools:
        for name, st in pool.items():
            hit = len(cs & {s["code"] for s in st})
            if hit > best_hit:
                best_name, best_hit = name, hit
    if not best_name:
        return None, 0, 0.0
    ratio = best_hit / len(cs)
    if best_hit >= MIN_HIT and ratio >= MIN_RATIO:
        return best_name, best_hit, ratio
    return None, best_hit, ratio
