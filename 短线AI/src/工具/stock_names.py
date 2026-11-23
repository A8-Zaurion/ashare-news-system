"""
股票名称→代码映射 — 启动时从东方财富拉取，缓存到本地JSON。
定时更新保持同步。
"""

import json
import re
from pathlib import Path
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_CACHE_FILE = Path(__file__).parent.parent / "配置" / "stock_names.json"
_name_to_code: dict[str, str] = {}  # 全名 → 代码
_short_to_code: dict[str, str] = {}  # 简称 → 代码

# 2字简称黑名单（太常见的词，避免误匹配）
_SHORT_BLACKLIST = {
    "科技", "银行", "证券", "保险", "国际", "电子", "智能", "新材", "光电",
    "医药", "股份", "集团", "控股", "实业", "产业", "能源", "建设", "发展",
    "投资", "材料", "化工", "机械", "重工", "电力", "交通", "文化", "传媒",
    "食品", "汽车", "地产", "房产", "生物", "软件", "信息", "通信", "环保",
    "物流", "贸易", "零售", "百货", "酒店", "旅游", "钢铁", "煤炭", "石油",
    "燃气", "水务", "航天", "航空", "军工", "黄金", "有色", "纺织", "服装",
    "农业", "养殖", "畜牧", "水泥", "建材", "建筑", "装饰", "工程",
    "中国", "控股集团", "新能源", "太阳能", "风电", "光伏",
    # v2.7.18：泛词误匹配实锤——"统一大市场"政策误匹配 600506 统一股份（简称"统一"）
    "统一", "振兴", "自贸",
}


def _normalize_name(name: str) -> str:
    """全角字符转半角（万科Ａ→万科A）。A股名称含全角字符。"""
    result = []
    for ch in name:
        o = ord(ch)
        if o == 0x3000:  # 全角空格
            result.append(" ")
        elif 0xFF01 <= o <= 0xFF5E:  # 全角ASCII（Ａ→A, １→1）
            result.append(chr(o - 0xFEE0))
        else:
            result.append(ch)
    return "".join(result)


def _clean_name(name: str) -> str:
    """去后缀：股份/科技/集团/控股... + A股"A"后缀（万科A→万科）"""
    suffixes = ["股份", "科技", "集团", "有限", "控股", "实业", "产业",
                "电气", "医疗", "医药", "光电", "电子", "智能", "新材", "国际"]
    short = name
    for sfx in suffixes:
        short = short.removesuffix(sfx)
    # A股末尾"A"后缀（万科A→万科，京东方A→京东方），长度>=3才去
    if short.endswith("A") and len(short) >= 3:
        short = short[:-1]
    return short


async def _fetch_from_sina() -> list:
    """从新浪拉取全部沪深A股（分页，每页100只）。东财API不稳定，新浪更稳。"""
    import asyncio
    from src.工具.http_client import curl_get_json
    all_stocks = []
    page = 1
    while True:
        data = await curl_get_json(
            f"https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
            f"Market_Center.getHQNodeData?page={page}&num=100&sort=symbol&asc=1&node=hs_a",
            timeout=20,
            referer="https://finance.sina.com.cn/",
        )
        if not data or not isinstance(data, list) or not data:
            break
        all_stocks.extend(data)
        if not data:
            break
        page += 1
        await asyncio.sleep(0.1)
    return all_stocks


async def load_stock_names() -> int:
    """从新浪拉取全部A股名称（分页获取5000+只），返回股票数量。"""
    global _name_to_code, _short_to_code

    try:
        import asyncio

        _name_to_code.clear()
        _short_to_code.clear()

        # 主数据源：新浪（东财API不稳定，2026-08-24实测返回空）
        try:
            all_stocks = await _fetch_from_sina()
            logger.info(f"新浪股票列表: {len(all_stocks)}只")
        except Exception as e:
            logger.warning(f"新浪拉取失败，尝试东财: {e}")
            all_stocks = []
            # 备选：东财
            from src.工具.http_client import curl_get_json
            PAGE_SIZE = 100
            page = 1
            while True:
                data = await curl_get_json(
                    f"https://push2.eastmoney.com/api/qt/clist/get?"
                    f"pn={page}&pz={PAGE_SIZE}&po=1&np=1&fltt=2&invt=2&fid=f12&"
                    f"fs=m:0+t:6,m:0+t:80,m:1+t:2&fields=f12,f14",
                    timeout=30,
                    referer="https://www.eastmoney.com/",
                )
                stocks = data.get("data", {}).get("diff", [])
                total = data.get("data", {}).get("total", 0)
                if not stocks:
                    break
                all_stocks.extend(stocks)
                if len(all_stocks) >= total or len(stocks) < PAGE_SIZE:
                    break
                page += 1
                await asyncio.sleep(0.15)

        if not all_stocks:
            logger.warning("Stock list API returned empty, falling back to cache")
            raise ValueError("API returned empty")

        for s in all_stocks:
            # 新浪格式: {"symbol":"sh600000","code":"600000","name":"浦发银行"}
            # 东财格式: {"f12":"600000","f14":"浦发银行"}
            name = str(s.get("f14") or s.get("name") or "").strip()
            code = str(s.get("f12") or s.get("code") or "").strip()
            if not name or not code:
                continue
            name = _normalize_name(name).replace(" ", "")  # 全角转半角+去空格（万 科A→万科A）
            # 过滤无效代码：必须是6位且符合A股代码规则（排除北交所8/4/920开头）
            if not re.match(r'^(6\d{5}|0\d{5}|3\d{5}|688\d{3})$', code):
                continue
            if re.match(r'^[\d.]+$', name):
                continue
            if len(name) < 3 or len(name) > 16:
                continue
            _name_to_code[name] = code

            short = _clean_name(name)
            if short != name and len(short) >= 2 and short not in _SHORT_BLACKLIST:
                # 简称不重复才加，避免多只股票抢同一个简称
                if short not in _short_to_code:
                    _short_to_code[short] = code
                else:
                    _short_to_code[short] = "*"  # 冲突标记

        # 缓存
        cache = {"full": _name_to_code, "short": _short_to_code, "count": len(all_stocks)}
        _CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        logger.info(f"Loaded {len(_name_to_code)} stock names ({len(_short_to_code)} short)")
        return len(_name_to_code)
    except Exception as e:
        # 回退到缓存文件
        if _CACHE_FILE.exists():
            try:
                cache = json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
                _name_to_code = cache.get("full", {})
                _short_to_code = cache.get("short", {})
                logger.info(f"Loaded {len(_name_to_code)} names from cache")
                return len(_name_to_code)
            except Exception:
                pass
        logger.warning(f"Failed to load stock names: {e}")
        return 0


def extract_stock_codes_from_text(text: str) -> list[str]:
    """从文本中提取公司名对应的股票代码。

    匹配优先级：全名 > 简称 > 正则代码
    """
    codes = []
    matched_full = []  # 已匹配的全名（用于排除子串简称误匹配）

    # 1. 全名匹配
    for name, code in _name_to_code.items():
        if name in text and code not in codes:
            codes.append(code)
            matched_full.append(name)
            if len(codes) >= 10:
                return codes

    # 2. 简称匹配（长度>=2，2字简称也匹配；黑名单词跳过；子串简称跳过避免误伤）
    if len(codes) < 10:
        for short, code in _short_to_code.items():
            if code == "*" or len(short) < 2 or short in _SHORT_BLACKLIST:
                continue
            # 跳过"药明康德"里的"康德"这类子串简称（全名已匹配时）
            if any(short in fn for fn in matched_full):
                continue
            if short in text and code not in codes:
                codes.append(code)
                if len(codes) >= 10:
                    break

    # 3. 正则匹配6位代码作为补充
    code_pattern = re.findall(r'\b(6\d{5}|0\d{5}|3\d{5})\b', text)
    for c in code_pattern:
        if c not in codes:
            codes.append(c)

    return codes
