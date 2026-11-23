"""
AI单点穿透六问 — 手册第五步实现。
DeepSeek逐只判断候选股票，推断不出受益逻辑就淘汰。

v2.9.32（2026-09-22）：**候选池唯一来源**
- 路1「消息直接点名个股」已下线（左总定案：胜率低、盈亏比小）→ 见 stock_picker.get_picks
- 本模块的「消息→受益链→板块→AI挑个股」（_merge_sector_candidates）成为唯一候选通路
v2.7.6（2026-08-25）：
- A：六问上下文新增「窗口内另被提及」历史（该股近3日被其他消息提过几次+关联板块），
  AI 判断"首次vs兑现"不再只靠措辞，有真实消息历史可依
- B：受益股发现扩展：重要消息上限10→15条、标题/正文双指纹去重、按重要性排序、
  max_tokens 3000→4000，漏网更少
v2.5.0（2026-08-24）：
- 方向B：六问结构化输出（q1-q6 逐问一句话），理由可审计；reason 自动拼接"受益/周期/风险"
- 方向C：discover_beneficiaries() — AI 从高重要性消息直接推断受益股，补打标签环节的漏网，
  严格校验（主板正则+名称库确认真实存在+非ST+is_buyable_code）后并入候选
- 方向D：分析师一致预期上下文喂给 AI（超预期/不及预期判断）
- v2.4.0 保留：实时价格上下文（现价/当日/3日/换手/流通市值）+ 定价过高自动降档 + temperature=0
"""
import re

from src.工具.logging_config import get_logger

logger = get_logger(__name__)

# 定价过高 → 降一档
_GRADE_DOWN = {"S": "A", "A": "B", "B": "C"}
# v2.10.20（2026-10-08 左总"别把其他板块当作另类，A股所有板块都走同一个通道"）：
#   **放开创业板(300/301) / 科创板(688)，只排除北交所(8x/4x)**。
#   依据《回测结论汇总》第三十二节（统一通道回测，182 天）：
#     放开后 dd≥30 收益 +0.79% ≈ 只主板 +0.81%（几乎不变），但票量 20 → 59.7 只/天（3 倍）；
#     科创板最强（dd≥30 +1.12%、盈亏比 1.67）。
#   ⚠️ 同时必须改：ai_thinking.yaml「只选主板」+ trader_profile.yaml「买不了创业板/科创板」，
#      否则 AI prompt 里仍写着只挑主板，代码放开了也没用。
#   回滚：改回 r'^(60\d{4}|00\d{4})$'
_VALID_CODE = re.compile(r'^(60\d{4}|00\d{4}|300\d{3}|301\d{3}|688\d{3})$')

# ── v2.7.97：出口收紧（用户 9/17 反馈"今天 12 个板块 80 只票太散、太难看"）──
# 昨天（v2.7.94~96）做的是"放量"：挑股名单 40→100、初筛上限 40→60、删收紧措辞。
# 放完后 9/17 实盘：初筛 56 条 → 精读 56 条 → 12 个板块 / 100 只票（B 档占 91%），
# 广撒网撒成了大杂烩。故在**出口**加两个闸门（入口保持放量，保证候选够、排序准）：
#   ① 板块严选：所有候选板块按"共振度"（被几条消息点名）降序，只取前 N 个
#   ② 每板块挑股：AI 按受益强度降序输出，只取前 M 只
# ⚠️ 这两个数是"收得紧不紧"的总开关，想放宽/收紧改这里即可。
_SECTOR_TOP_N = 999        # v2.10.128（2026-10-21 20:25 左总"AI 推出什么板块就是什么板块呀"）：
                           #   **取消板块数上限**。左总的意思很直接——AI 判出哪些板块，就处理哪些，
                           #   没有理由人为砍掉后面的。这个"前 N 个"是申万时代遗留
                           #   （当时只有 90 个板块、怕票太多才收窄成前 3/5/10）。
                           #   999 = 实际不截断，只留一个防死循环的哨兵值。
                           #   **真正的闸门只剩一条**：`_COARSE_TOP_PER_SECTOR`（每板块 8 只）
                           #   ⇒ 20 个板块 = 160 只、30 个 = 240 只，量级可控。
                           # 历史（都不要再改回去）：
                           #   v2.10.127 25→40 ｜ v2.10.117 10→25（第 11 名后一段代码都不跑 ⇒ 全 0 票）
                           #   v2.10.22 5→10 ｜ v2.9.38 3→5 ｜ 最初 3（9/17"前3就够了"）
_PICK_TOP_PER_SECTOR = 10  # v2.10.22（2026-10-08 左总"票应该增多啊"）：6 → 10，每板块多挑 4 只。
                           #   ⚠️ 这是 **AI精挑模式**的下限；当前生产是 `挑股.模式: 粗筛直通`，
                           #      走的是下面 `_COARSE_TOP_PER_SECTOR`，不用这个值。
                           #   回滚：改回 6。
_COARSE_TOP_PER_SECTOR = 8  # v2.10.117（2026-10-21）：**粗筛直通模式**下每个板块最多进多少只候选。
                           #   为什么需要：粗筛直通只做「排利空 + 市值 + 位置」三道硬筛，
                           #   顺手把整个板块（常 30~46 只）全塞进六问 ⇒ 放开板块数到 25 后
                           #   候选会冲到 500+ 只（六问 25 批，纯烧钱）。
                           #   8 只 = 板块覆盖 ×2.5 的同时，候选总量（≈200）几乎不变。
                           #   排序：★当天自身有利好的优先 → 小市值优先（弹性大、符合 25 万/笔体量）。
                           #   回滚：改大（如 30 = 等于不限）。


async def _fetch_price_context(codes: list[str]) -> dict[str, dict]:
    """给候选查实时价格+3日涨幅（六问⑤"市场定价"的数据源）。

    现价/当日涨幅/换手率/流通市值来自腾讯批量API（一次调用），
    3日涨幅来自东财K线（check_price_trajectory，最多20只）。
    """
    from src.工具.price_check import check_prices
    from src.分析.质控.signal_quality import check_price_trajectory

    prices = await check_prices(codes) if codes else {}
    traj = await check_price_trajectory(codes) if codes else {}

    ctx = {}
    for code in codes:
        p = prices.get(code, {})
        t = traj.get(code, {})
        ctx[code] = {
            "price": p.get("price", 0),
            "pct": p.get("pct", 0),
            "turnover": p.get("turnover_rate", 0),
            "cap": p.get("circulating_market_cap", 0),
            "pct_3d": t.get("pct_3d", 0),
            "traj_verdict": t.get("verdict", ""),
            "name": p.get("name", ""),  # v2.7.70：补名称，板块传导候选 name 为空时兜底
        }
    return ctx


def _strength_summary_for(p: dict) -> str:
    """对候选的最佳消息做"消息力度七维度"评估（P8，判断能不能撑1-3天），返回一行摘要。

    复用 src/分析/质控/news_strength.py 的 evaluate_strength（纯函数，无IO）。
    对应手册第九节：催化剂级别/预期差/落地周期/产业链深度/资金持续性/后续催化/市场共鸣。
    """
    try:
        from src.分析.质控.news_strength import evaluate_strength

        title = ""
        content = ""
        for t in p.get("titles", []):
            if isinstance(t, dict):
                title = t.get("text", "")
            else:
                title = str(t)
            if title:
                break
        for c in p.get("contents", []):
            if c:
                content = c
                break
        if not title:
            return ""
        # v2.10.60（2026-10-17 SAB 彻底清除）：不再用 grade 推 importance / tier —— 固定中性值，
        #   力度完全由**正文内容**评估决定（evaluate_strength 内部本来就看正文，不靠档位）。
        r = evaluate_strength(
            title=title[:100],
            content=content[:300],  # 力度评估用正文，不只标题
            tags=None,
            tier=None,
            importance=5,
        )
        sustain = "撑3天" if r.get("can_sustain_3d") else ("仅1天" if r.get("can_sustain_1d") else "无持续")
        return f"消息力度{r.get('total_score', 0):.1f}/10 [{sustain}]"
    except Exception:
        return ""


# v2.7.68：discover_beneficiaries（AI直接一步推股票）已删——被三步分层（消息精读→受益链→查表）取代。
# _discover_cache 也随 discover 一起删除。


# v2.7.71 方案一：板块成分股 → AI 挑真受益个股（不再机械取前15只整板空降）
# 代码→名称 反查表（从 stock_names.json 反转，模块级缓存）
_CODE_NAME_MAP: dict[str, str] = {}


def _load_code_name_map() -> dict[str, str]:
    """加载 代码→名称 映射（从 stock_names.json 反转），模块级缓存。"""
    global _CODE_NAME_MAP
    if _CODE_NAME_MAP:
        return _CODE_NAME_MAP
    try:
        import json
        from pathlib import Path
        cache_file = Path(__file__).resolve().parent.parent.parent / "配置" / "stock_names.json"
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        for name, code in data.get("full", {}).items():
            _CODE_NAME_MAP[code] = name
    except Exception as e:
        logger.warning(f"加载代码名称映射失败: {e}")
    return _CODE_NAME_MAP


# ── v2.10.61（2026-10-18）：喂「主营构成」给 AI，让 biz_ok 有依据 ──
# 背景：左总质疑"你到底怎么判断业务纯正度的"。排查发现 ctx 里从来没有公司主营数据，
#   AI 只能靠公司名猜 → biz_ok 与真实主营吻合率仅 48.7%（≈随机）。
# 数据：src/配置/stock_business.json，1186 只，来自东财 F10 主营构成
#   （产品名+收入占比）+ 新浪 F10 兜底（主营一句话）。
#   抓取脚本：工具/抓取_主营构成.py、工具/补抓_主营一句话_新浪.py
# 成本：每票多 30-50 字，20 只/批 ≈ 多 800 字，token 约 +5-8%。
# 回滚：删掉 ctx 里 f"{_biz_line(...)}" 那一行即可（本函数留着不影响）。
_BUSINESS: dict = {}


def _load_business() -> dict:
    """加载 代码→主营构成，模块级缓存（首次调用约 0.1s，之后走内存）。"""
    global _BUSINESS
    if _BUSINESS:
        return _BUSINESS
    try:
        import json
        from pathlib import Path
        p = Path(__file__).resolve().parent.parent.parent / "配置" / "stock_business.json"
        _BUSINESS = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning(f"加载主营构成失败（不影响主流程）: {e}")
    return _BUSINESS


def _biz_line(code: str) -> str:
    """拼一行「主营: 机制纸59%、化工产品30% | 经营范围: …」给 AI 判 biz_ok 用。

    为什么需要：AI 没有主营数据时判"业务是否正宗"等于猜公司名（实测吻合率 48.7%）。
    """
    b = _load_business().get(code)
    if not b:
        return ""
    parts = []
    prods = b.get("p") or []
    if prods:
        parts.append("、".join(f"{n}{r * 100:.0f}%" for n, r in prods[:3]))
    elif b.get("m"):
        parts.append(str(b["m"])[:60])
    line = f"   主营: {parts[0]}" if parts else ""
    if b.get("s"):
        line += f" | 经营范围: {str(b['s'])[:90]}"
    return line


def _build_stock_day_signals(news_items) -> dict:
    """v2.7.76 板块挑股前置：当天消息里每只股票被哪些【好消息点名】/是否【被利空点名】。
    供 _ai_pick_sector_stocks 判断"这只票当天自身有没有利好"（用户三条标准之一：当天有利好）。
    返回 {代码: {"pos":[利好标题...], "neg":是否利空}}。
    """
    try:
        from src.分析.核心.stock_picker import NEG_PRE, NEGATIVE_KW
    except Exception:
        NEG_PRE, NEGATIVE_KW = [], []
    sig: dict[str, dict] = {}
    for item in news_items or []:
        title = (item.title or "")[:60]
        if not title:
            continue
        codes = set()
        for t in (item.tags or []):
            if t.startswith("stock:"):
                codes.add(t[6:])
        if not codes:
            continue
        is_neg = any(kw in title for kw in NEG_PRE) or any(kw in title for kw in NEGATIVE_KW)
        for code in codes:
            d = sig.setdefault(code, {"pos": [], "neg": False})
            if is_neg:
                d["neg"] = True
            elif len(d["pos"]) < 2:
                d["pos"].append(title)
    return sig


async def _ai_pick_sector_stocks(sec: str, ctx_line: str, members: list[str], day_signals: dict | None = None) -> list[str]:
    """v2.7.76：让 AI 从板块成员里挑"真受益+当天有催化+消息够强"的个股（三条标准同时满足才选）。

    Args:
        sec: 板块名
        ctx_line: 受益上下文（原始消息标题 + 受益链）
        members: 板块成分股代码列表
        day_signals: 当天个股利好/利空表（_build_stock_day_signals 输出）

    Returns:
        AI 挑中的、真正受益的股票代码列表（已过滤为有效成员）
    """
    from src.分析.核心.llm_client import llm_client
    from src.分析.核心.personalized import get_personalized_prefix

    if not members:
        return []

    # ── v2.10.28（2026-10-10 左总）：AI 预计算旁路（板块挑股）──
    # WorkBuddy 已判好"该板块挑哪几只" → 直取、不调 LLM。
    # ⚠️ 两道校验：必须在该板块成分股内 + 代码合法（不在名单的一律丢弃）；
    #    未命中 → 走下面原逻辑（最坏 = 没改）。
    from src.分析.核心.预计算 import get as _pre
    _sp = _pre("sector_picks")
    if _sp and sec in _sp:
        _picked = [c for c in (_sp.get(sec) or [])
                   if c in members and _VALID_CODE.match(str(c))]
        if _picked:
            logger.info(f"挑股[{sec}]：用预计算结果 {len(_picked)} 只（未调 LLM）")
            return _picked

    name_map = _load_code_name_map()
    day_signals = day_signals or {}

    # 喂给 AI 的成员名单：只列主板有效成员，带上名称 + 当天利好/利空标记，限制数量防 prompt 过长
    # v2.7.94：40 → 100。原值配合"接口原始顺序"截断，会把成分股多的板块里
    # 当天有催化的票切在名单外（实测机器人板块 249 只只喂前 40 只）→ AI 看不到 ★
    # 就判"无当天催化 → 不选" → 该板块直接挑中 0 只（9/15 实测 20 个板块 11 个空手）。
    _FEED_LIMIT = 100
    feed_lines = []
    valid_members = []
    # v2.9.45（2026-09-24 左总"硬性要求固定筛选出来的全部剔除"）：
    #   **ST 股直接剔除** —— 退市风险 + 涨跌幅 5% 限制 + 机构不碰，属"一眼就知道不买"的硬性项。
    #   依据（36 天 816 条候选，回测/分析_初筛硬性项验证.py）：
    #     ST 5 条 → day3 **−2.91%**、**0% 上涨**；非 ST → day3 +0.87%、53.0% 上涨。
    #   ⚠️ 样本仅 5 条（主板 ST 本就少），故统计上不显著；但**逻辑硬 + 实测方向一致 + 零误杀风险** → 加。
    _st_drop = 0
    for code in members:
        if not _VALID_CODE.match(code):     # v2.10.20：不再单独排 688（科创板已放开）
            continue
        if "ST" in (name_map.get(code) or "").upper():
            _st_drop += 1
            continue
        valid_members.append(code)
    if _st_drop:
        logger.info(f"板块[{sec}]ST 剔除 {_st_drop} 只（v2.9.45 硬性项）")

    # ══════════════════════════════════════════════════════════════
    # v2.9.34（2026-09-22 左总"治本"）：喂 AI 前先按【配置的市值区间】筛名单
    # ──────────────────────────────────────────────────────────────
    # 实盘问题（2026-09-22）：AI 按"业务最正宗"挑股 → 必然挑龙头 →
    # 封测挑出长电科技(1293亿)/华天科技(609亿)/通富微电(975亿)，全是千亿大盘股，
    # 与"只做 20-100 亿小盘"的定位完全冲突（当天涨幅榜前排的小盘弹性票一只没抓到）。
    # 治本做法：名单先按市值筛，AI 挑出来天然落在区间内，不靠事后砍。
    # ⚠️ 查不到市值的票【保留】（与 cap_ok「取不到就放行」语义一致，避免误杀）。
    # 区间读 选股策略.yaml 的 市值.下限/上限，改配置即生效，不硬编码。
    # ══════════════════════════════════════════════════════════════
    if valid_members:
        try:
            from src.工具.策略配置 import get_strategy, cap_ok
            from src.工具.price_check import check_prices
            _cfg = get_strategy()
            _cap_map: dict[str, float] = {}
            _CHUNK = 60
            for _i in range(0, len(valid_members), _CHUNK):
                _px = await check_prices(valid_members[_i:_i + _CHUNK])
                for _c, _info in (_px or {}).items():
                    _cap_map[_c] = float(_info.get("circulating_market_cap") or 0)
            if _cap_map:
                _kept_m, _drop_m = [], 0
                for _c in valid_members:
                    _cap = _cap_map.get(_c, 0)
                    if _cap and not cap_ok(_cap, _cfg):
                        _drop_m += 1
                        continue
                    _kept_m.append(_c)
                if _drop_m:
                    logger.info(
                        f"板块[{sec}]市值筛选(治本): {len(valid_members)} → {len(_kept_m)} 只"
                        f"（剔除 {_drop_m} 只区间外，区间 "
                        f"{_cfg['市值']['下限']}-{_cfg['市值']['上限']}亿）")
                # 🔴 v2.10.94（2026-10-20 09:33 左总"有板块没股票，你再怎么也要给我选几只"）：
                #   市值区间 20-100 亿把整类板块筛空 —— 钨(4只)/黄金(10只)/面板/半导体设备
                #   的成分股全都是百亿以上，筛完 0 只 ⇒ 看板显示"受益个股 0、今日无票"。
                #   **筛空时不接受空结果**：退回用原成员、按市值升序取前 5 只（小市值优先），
                #   并在日志标注"超额市值"。宁可给左总几只大票看，也不给空板。
                if not _kept_m and valid_members and _cap_map:
                    _sorted_all = sorted(valid_members,
                                         key=lambda c: _cap_map.get(c, 0) or 9e9)
                    _kept_m = _sorted_all[:5]
                    logger.info(
                        f"板块[{sec}]市值筛空 → 兜底取市值最小 5 只"
                        f"（{', '.join(f'{c}:{_cap_map.get(c,0):.0f}亿' for c in _kept_m)}）")
                valid_members = _kept_m
        except Exception as _e:
            logger.warning(f"板块[{sec}]市值筛选失败（跳过，不影响挑股）: {type(_e).__name__} {_e}")
    if not valid_members:
        return []

    # v2.7.94：把"当天有信号"的票排到名单最前 —— ★利好最优先、⚠️利空次之、无信号最后。
    # （稳定排序，同档内保持接口原序）这样即使触发 _FEED_LIMIT 截断，催化票也必在 AI 视野内。
    def _sig_rank(_c: str) -> int:
        _d = day_signals.get(_c) if day_signals else None
        if _d and _d.get("pos"):
            return 0
        if _d and _d.get("neg"):
            return 1
        return 2
    valid_members.sort(key=_sig_rank)

    # ══════════════════════════════════════════════════════════════
    # v2.9.42（2026-09-24 左总）：**初筛只做粗筛** —— 只排"利空 + 市值不对"，
    #   精挑（业务真受益/催化/强度）彻底交给《06》深筛。
    # 左总原话："初筛太少了，按道理说初筛筛完以后只是把利空的和市值不对的排除而已，
    #   深筛才是真正去筛选的，就像选消息的初筛深筛一样。"
    # 依据（9/24 真实数据实验，只做市值粗筛、不跑 AI 挑股）：
    #   AI 精挑只留 14 只 → 排雷砍 6 → **0 票**（6/6=100% 被判有风险）；
    #   只做市值粗筛则有 **248 只** → 六问过 40 分线 **201 只** → no_risk=0 仅 **18%**
    #   → **不可能全灭**（池子大 = 抗单点全灭）。
    # 回滚：`选股策略.yaml` 的 `挑股.模式` 改 "AI精挑" 即恢复旧行为。
    # ══════════════════════════════════════════════════════════════
    try:
        from src.工具.策略配置 import get_strategy as _gs
        _pick_mode = str(_gs().get("挑股", {}).get("模式", "粗筛直通")).strip()
    except Exception as _e:
        _pick_mode = "粗筛直通"          # 取不到配置 → 与 yaml 默认一致
        logger.warning(f"读挑股模式失败，按默认粗筛直通: {type(_e).__name__} {_e}")
    if _pick_mode != "AI精挑":
        # 只排掉"当天有利空"的（day_signals 的 neg 标记）—— 其余全部放行给深筛
        _coarse = [c for c in valid_members if not (day_signals.get(c) or {}).get("neg")]
        # ══════════════════════════════════════════════════════════════
        # v2.9.44（2026-09-24 左总"固定数值先除筛，剩下的很少再深筛"）：
        #   **位置过滤前置到初筛** —— 距 60 日高点回撤 ≤ `位置.初筛门槛` → 不进深筛。
        #   为什么前移：位置是纯 K 线算的**固定数值**（不用 AI），本该跟市值一起在初筛做掉；
        #     原来它只放在《06》出口 → 深筛仍要评一堆高位票，白烧 AI。
        #   依据（36 天回测 + 9/24 实测，两口径一致）：
        #     248 只粗筛池 → dd>25% 后 **33 只**（砍 87%），且 33 只里过 40 分线的 26 只
        #     **全部 no_risk=1（无风险）** → 排雷不会再砍它们（治掉"排雷全灭→0 票"）。
        #     第3日超额：现状 +1.547% → **dd>25 得 +3.004%**（|z|=2.65 **显著**）；
        #     dd>10 得 +2.175%（|z|=1.24）→ v2.9.44 当时取 25%。
        #   🆕 v2.9.52（2026-10-02 左总"看板票量放大、深筛放宽"）：门槛 **25% → 10%**。
        #     依据 `回测/分析_放宽深筛.py`（678 条/9 天，开盘价买/持2天/10%tp/5%sl）：
        #       票量 16.4 → **40.1 只/天（+144%）**；期望 +1.784% → +1.247%（−0.54pp）
        #       但 **t 值 4.17 → 5.01 反而更强**（样本大）；模拟盘层仍有 32 只、
        #       胜率 65.6% → 后段 5 关兜得住，故放宽。
        #   ⚠️ 取不到回撤（None）→ **放行**，不误杀（与 cap_ok「取不到就放行」同语义）。
        #   回滚：`位置.初筛门槛` 改回 25（或 0 = 完全不筛）。
        # ══════════════════════════════════════════════════════════════
        try:
            _dd_floor = float(_gs().get("位置", {}).get("初筛门槛", 0) or 0)
        except Exception:
            _dd_floor = 0.0
        # v2.10.141（2026-10-24）：技术面开关（配置 `选股策略.yaml` 的 `技术面` 段）
        #   · 剔除均线空头：MA5<MA10<MA20 → 不进候选（50 万样本 + 候选池两套验证，
        #     次日≥5% 概率 4.83% vs 多头 7.49%；候选池 0.7x，是整套结论里最稳的一条）
        #   · 位置U型排序：只改**排序权重**，不硬砍（硬砍会把日均票量 79→11，还出现 0 票天）
        try:
            _tech = _gs().get("技术面", {}) or {}
        except Exception:
            _tech = {}
        _drop_bear = bool(_tech.get("剔除均线空头", False))
        _u_sort = bool(_tech.get("位置U型排序", False))

        _posmap: dict = {}
        if (_dd_floor > 0 or _drop_bear) and _coarse:
            try:
                import asyncio as _aio
                from src.工具.kline import batch_position_and_ma
                _win = int(_gs().get("低位", {}).get("回撤窗口", 60) or 60)
                # v2.10.141：改成一次拉K线同时拿「回撤 + 均线」（原来只拿回撤，多算均线不增加请求）
                _posmap = await _aio.to_thread(batch_position_and_ma, list(_coarse), _win)

                # ① 位置门槛（v2.9.44 原有，取自 `位置.初筛门槛`）
                if _dd_floor > 0:
                    _b4 = len(_coarse)
                    _coarse = [c for c in _coarse
                               if ((_posmap.get(c) or {}).get("dd") is None
                                   or _posmap[c]["dd"] > _dd_floor)]
                    logger.info(f"挑股位置过滤[{sec}]: {_b4}只 → dd>{_dd_floor:g}% 后 {len(_coarse)}只"
                                f"（v2.9.44 位置前置·取不到回撤放行）")

                # ② v2.10.141 剔除均线空头（取不到均线 → 放行，不误杀）
                if _drop_bear and _coarse:
                    _b6 = len(_coarse)
                    _coarse = [c for c in _coarse
                               if ((_posmap.get(c) or {}).get("ma") != "空头")]
                    if _b6 != len(_coarse):
                        logger.info(f"挑股均线过滤[{sec}]: {_b6}只 → 剔除空头后 {len(_coarse)}只"
                                    f"（v2.10.141）")
            except Exception as _e:
                logger.warning(f"板块[{sec}]技术面过滤失败（跳过，不影响挑股）: {type(_e).__name__} {_e}")
        # 🔴 v2.10.117（2026-10-21 左总"很多板块推不出个股"）：
        #   板块数从 10 放开到 25 之后，**必须给每板块候选封顶**，否则 25 个板块 × 常 30~46 只
        #   ≈ 750 只全塞进六问（25 批，纯烧钱），而六问实际只能给出「利好强度分」，
        #   200 只和 750 只对最终票单的质量没有增量。
        #   排序：★当天自身有利好优先 → 小市值优先（小盘弹性大，符合 25 万/笔的资金体量）。
        #   ⚠️ 只在"粗筛直通"生效；`挑股.模式: AI精挑` 走 _PICK_TOP_PER_SECTOR，不受影响。
        #
        # 🔴 v2.10.141（2026-10-24 左总"太死板、筛不出好票"）：
        #   原排序第二键是「市值升序」——市值本身从未被回测验证过，结果就是每板块永远推
        #   同一批"最小市值"的票，出来长得一模一样。
        #   ⇒ 在「自身利好」之后插入**位置 U 型权重**（`位置U型排序` 开关）：
        #     深跌50%+ +2.0 / 40-50% +1.5 / 贴新高(<5%) +1.2 / 30-40% +0.3 / **10-30% -1.0**
        #     依据 50.4 万样本：贴新高次日≥5% 8.84%、深跌50%+ 15.76%、中间10-30% 仅 4.84%。
        #   ⚠️ **只改排序、不硬砍** —— 硬砍会把日均票量 79→11 且出现 0 票天（见回测）。
        #   回滚：`技术面.位置U型排序` 改 false → 完全回到"利好优先 + 小市值"。
        _b5 = len(_coarse)
        try:
            _capm = _cap_map            # 复用上面市值筛选算好的流通市值（省一次接口）
        except NameError:
            _capm = {}
        if _u_sort:
            from src.工具.kline import position_weight
            _coarse.sort(key=lambda c: (
                0 if (day_signals.get(c) or {}).get("pos") else 1,
                -position_weight((_posmap.get(c) or {}).get("dd")),
                _capm.get(c, 0) or 9e9,
            ))
        else:
            _coarse.sort(key=lambda c: (0 if (day_signals.get(c) or {}).get("pos") else 1,
                                        _capm.get(c, 0) or 9e9))
        _coarse = _coarse[:_COARSE_TOP_PER_SECTOR]
        logger.info(f"挑股粗筛直通[{sec}]: 名单{len(valid_members)}只 → 排利空后{_b5}只"
                    f" → 每板块封顶{_COARSE_TOP_PER_SECTOR}只，进深筛{len(_coarse)}只"
                    f"（v2.9.42 粗筛直通 / v2.10.117 封顶"
                    f"{' / v2.10.141 位置U型排序' if _u_sort else ''}）")
        return _coarse

    for code in valid_members[:_FEED_LIMIT]:
        nm = name_map.get(code, "")
        d = day_signals.get(code)
        extra = ""
        if d and d["neg"]:
            extra = " ⚠️当天有利空"
        elif d and d["pos"]:
            extra = " ★当天利好:" + "；".join(d["pos"])
        feed_lines.append(f"{code} {nm}{extra}")
    if not feed_lines:
        return []

    valid_set = set(valid_members)
    persona = get_personalized_prefix()

    try:
        result = await llm_client.chat_json(
            system_prompt=(
                f"{persona}\n"
                + "你是板块受益分析官。有一条消息带动了某个板块，现在给你这个板块的成分股名单，"
                "你的唯一任务：从名单里挑出【真正受益】的股票。\n"
                "\n"
                "挑选标准（三条同时满足才选）：\n"
                "1. 业务真受益：这家公司的主营业务和这条消息的利好方向【直接相关】，消息能实际改善它的业绩/订单/收入，不是蹭概念。\n"
                "2. 当天有催化：名单里标★的（当天自身也有利好）优先保留；没标记、但业务确实直接受益的也可以选。\n"
                "3. 消息够强：这条消息对该股是实质利好，不是空泛的行业情绪。\n"
                "4. 当天有利空（标⚠️的）一律不选。\n"
                f"⚠️【数量上限，v2.7.97】最多挑 {_PICK_TOP_PER_SECTOR} 只，必须**按受益强度降序**输出"
                "（业务最直接相关、催化最强的排第一）。\n"
                "  名单已把 ★（当天自身也有利好）排在最前面，★ 的票优先保留；\n"
                "  超过上限时只留最强的那几只，不要多选。底线始终是「业务直接受益」。\n"
                "\n"
                "输出要求：\n"
                "- codes：挑中的股票代码数组（必须从给定名单里选，不能编造）\n"
                "- reason：一句话说明为什么选这几只（≤40字）\n"
                'JSON: {"codes":["代码1","代码2"],"reason":"一句话"}'
            ),
            user_prompt=(
                f"消息/受益链：{ctx_line}\n"
                f"受益板块：{sec}\n\n"
                f"板块成分股名单（★=当天有利好，⚠️=当天有利空；从中挑真受益的）：\n" + "\n".join(feed_lines)
            ),
            # 2000 → 8000：MiMo 等推理型模型 reasoning 占大头，
            # 2000 会只剩极少额度给正文 → 输出被截断 → 解析出 0 只（2026-09-22 实测：
            # 回测用 MiMo 时所有板块都"挑中0只"）。给足对 DeepSeek 同样安全。
            max_tokens=8000,
            temperature=0,
        )
        picked = []
        for c in (result.get("codes") or []):
            c = str(c).strip()
            if c in valid_set and c not in picked:
                picked.append(c)
        # v2.7.97：出口闸门 —— AI 已按受益强度降序输出，只取前 N 只（防止又推成一大片）
        if len(picked) > _PICK_TOP_PER_SECTOR:
            picked = picked[:_PICK_TOP_PER_SECTOR]
        logger.info(f"AI挑板块[{sec}]受益股: 名单{len(valid_members)}只 → 挑中{len(picked)}只 "
                    f"(上限{_PICK_TOP_PER_SECTOR}) - {result.get('reason','')[:30]}")
        return picked
    except Exception as e:
        logger.warning(f"AI挑板块[{sec}]受益股失败: {e}")
        return []


async def _merge_sector_candidates(picks: list[dict], chains: list[dict],
                                   news_items=None) -> list[dict]:
    """v2.7.76：受益链板块 → 查成分股表 → AI挑真受益个股（当天利好+业务相关+消息够强）→ 并入 picks。

    Args:
        picks: 现有候选（v2.9.32 起恒为空 —— 路1「消息直接点名个股」已下线，
               候选池全部由本函数的板块传导产出）
        chains: infer_benefit_chain 的输出，每条含 {"title","chain","sectors":[...]}
        news_items: 当天消息（供构建"当天个股利好/利空表"，判断个股当天有没有自己利好，v2.7.76）

    逻辑：
    1. 收集所有受益板块（去重），记录板块对应的 landing/档位/受益上下文
    2. 构建当天个股利好/利空表（news_items → 每只股票当天被利好点名/被利空点名）
    3. 对每个板块查成分股表
    4. ★ AI 挑"真受益+当天有催化+消息够强"的个股（不空降整板、不选蹭概念）
    5. 挑中的个股作为板块传导候选并入 picks（带 landing/档位）
    """
    if not chains:
        return picks

    from src.工具.sector_constituents import get_sector_constituents

    # v2.7.76：构建当天个股利好/利空表，供挑股判断"当天自身有没有利好"
    day_signals = _build_stock_day_signals(news_items)

    # 收集所有受益板块，记录板块 → landing（取最不利）
    _LANDING_PRIORITY = {"routine": 0, "landing": 1, "preview": 2, "first": 3}
    sector_landing: dict[str, str] = {}
    # v2.7.72：板块 → 触发它的最高档消息（S>A>B）。一个板块可能被多条消息推到，
    # 取最高档，让传导候选继承触发消息的档位（政策消息传导的股进 S，不再全落 B）。
    _TIER_PRIORITY = {"S": 3, "A": 2, "B": 1}
    sector_tier: dict[str, str] = {}
    # v2.7.99：共振度从「被几条消息点名」改为「被几个独立驱动事件点名」。
    # 背景（2026-09-18 实盘教训）：一夜之间 6 条同方向的算力消息（英伟达芯片翻倍 / 美股光通信 /
    # 美股科技七巨头 / 华为新架构 / SK海力士 / Nebius算力租赁）按条数累加，把「印制电路板」
    # 顶到共振度第一、看好度 75 分推为首选，当日该板块 -0.96% 全市场垫底；而医药链 5 个细分
    # （其他医疗服务 +7.87% / 诊断服务 +7.04% / 医疗研发外包 +5.40% …）消息分散、每个板块只被
    # 1 条点名，被挤出前 3 一个没推。
    # → 同一驱动源的重复/追踪报道不该重复计分，只有「独立驱动事件」才算一次共振。
    # 事件编号由 benefit_chain 的 AI 给出（event_id）；缺失时回退按标题各自独立计数（≈旧行为，不误合并）。
    sector_events: dict[str, set] = {}
    sector_hits: dict[str, int] = {}   # 原始消息条数，仅用于日志核对（不参与排序）
    for c in chains:
        _landing = c.get("landing", "") or "first"
        _tier = c.get("tier", "") or "B"
        _eid = c.get("event_id")
        _ev_key = f"E{_eid}" if isinstance(_eid, int) else f"T:{c.get('title', '')}"
        for sec in (c.get("sectors") or []):
            cur = sector_landing.get(sec)
            if cur is None or _LANDING_PRIORITY.get(_landing, 3) < _LANDING_PRIORITY.get(cur, 3):
                sector_landing[sec] = _landing
            _cur_t = sector_tier.get(sec) or "B"
            if _TIER_PRIORITY.get(_tier, 1) > _TIER_PRIORITY.get(_cur_t, 1):
                sector_tier[sec] = _tier
            sector_events.setdefault(sec, set()).add(_ev_key)
            sector_hits[sec] = sector_hits.get(sec, 0) + 1

    # v2.7.97：按共振度排序（**这里不截断**）。
    # ⚠️ 不能"先截断再挑股"：实测共振度最高的板块未必挑得出票——今天 9/17
    # "其他电源设备Ⅲ"共振度 7 条消息，AI 却挑 0 只；而"消费电子零部件及组装"共振度仅 1，
    # 反而挑出 12 只。硬截断会把票砍光（推演只剩 6 只）。
    # 故改为：按共振度顺序挑股 → 跳过挑不出票的 → 凑够 _SECTOR_TOP_N 个【有票的】板块就停。
    ranked_sectors = sorted(
        sector_landing.keys(),
        key=lambda s: (
            -len(sector_events.get(s) or ()),   # v2.7.99：独立驱动事件数（原为"消息条数"）
            -_TIER_PRIORITY.get(sector_tier.get(s, "B"), 1),
            s,
        ),
    )
    if not ranked_sectors:
        return picks
    logger.info(
        f"板块严选: {len(ranked_sectors)} 个候选板块按【独立事件数】排序"
        f"（同源重复报道已去重、不重复计分），只取前 {_SECTOR_TOP_N} 个【挑得出票】的"
    )
    # v2.7.99：打印前几名的「独立事件数 / 消息条数」，用户可直接核对去重是否生效
    logger.info("板块共振度前5: " + "，".join(
        f"{s}(事件{len(sector_events.get(s) or ())}/消息{sector_hits.get(s, 0)})"
        for s in ranked_sectors[:5]
    ))

    # 板块 → 受益上下文（原始消息标题 + 受益链），供 AI 挑股时知道"为什么受益"
    sector_ctx: dict[str, str] = {}
    for c in chains:
        _title = c.get("title", "")
        _chain = c.get("chain", "")
        _secs = c.get("sectors") or []
        _ctx_line = f"{_title}" + (f"（受益链:{_chain}）" if _chain else "")
        for sec in _secs:
            if sec not in sector_ctx:
                sector_ctx[sec] = _ctx_line

    existing = {p["code"] for p in picks}
    added = 0

    _kept = 0
    for sec in ranked_sectors:
        # v2.7.97：已凑够 _SECTOR_TOP_N 个【有票的】板块 → 停止
        # （既收口，也省掉后面板块的查表 + AI 挑股调用）
        if _kept >= _SECTOR_TOP_N:
            break
        _landing = sector_landing.get(sec, "first")
        _why = sector_ctx.get(sec, f"{sec}板块受益")
        try:
            members = await get_sector_constituents(sec)
        except Exception as e:
            logger.warning(f"板块 {sec} 成分股查询失败: {e}")
            continue
        if not members:
            continue

        # ★ v2.7.76：AI 挑"真受益+当天有催化+消息够强"的个股（带当天利好表，不空降整板）
        picked = await _ai_pick_sector_stocks(sec, _why, members, day_signals)
        if not picked:
            # 🔴 v2.10.95（2026-10-20 09:55 左总"有板块没股票，你再怎么也要给我选几只"）：
            #   原来 AI 挑股返回空 → **整个板块直接 continue**，看板就成了"受益个股 0 / 今日无票"。
            #   实测：钨(4只)/黄金(10只)/面板(38只)/半导体设备(26只) 都有成分股，
            #   但 AI 判"没有当天催化" → 全空手 → 左总看到有板块没票。
            #   改为**兜底**：取该板块市值最小的 3 只（小市值弹性优先），并标注"兜底"。
            #   宁可给几只票让他自己判断，也不给一个空板块。
            try:
                from src.工具.price_check import check_prices
                _cand = members[:30]
                _px0 = await check_prices(_cand)
                _cap0 = {c: float(((_px0 or {}).get(c) or {}).get("circulating_market_cap") or 0)
                         for c in _cand}
                _ok0 = [c for c in _cand if _cap0.get(c, 0) > 0]
                picked = (sorted(_ok0, key=lambda c: _cap0[c])[:3] if _ok0 else _cand[:3])
                logger.info(f"挑股[{sec}]：AI 空手 → 兜底取 {len(picked)} 只"
                            f"（{'市值最小' if _ok0 else '原始顺序'}）")
            except Exception as _e:
                picked = members[:3]
                logger.info(f"挑股[{sec}]：AI 空手 → 兜底取前 {len(picked)} 只（{type(_e).__name__}）")
        _kept += 1  # v2.7.97：本板块挑出票 → 计入"保留板块数"

        for code in picked:
            if code in existing:
                continue
            _mtier = sector_tier.get(sec, "B")
            picks.append({
                "code": code,
                "name": "",
                "score": 25,
                "grade": "B",  # 中性占位，最终由 AI 打分定档
                "sources": ["板块传导"],
                "titles": [f"{sec}板块受益：{_why}"],
                "is_policy": _mtier == "S",
                "msg_tier": _mtier,  # v2.7.72：继承触发消息档位（政策传导→S，不再硬编码 B）
                "mentions": 1,
                "ai_discovered": True,
                "conduction_sector": sec,
                "landing": _landing,
            })
            existing.add(code)
            added += 1

    if added:
        logger.info(f"受益链板块查表+AI挑股并入候选: +{added}只"
                    f"（{_kept}个有票板块 / 共{len(ranked_sectors)}个候选板块）")
    return picks


def _dump_board_links(chains: list, picks: list, source_news: list) -> None:
    """v2.10.0：为短线看板「消息源 → 板块 → 个股」三列链路落盘。

    纯追加：只写 配置/.board_links.json，**不改动任何选股判断**；任何异常只记日志、
    绝不影响主流程（与 closing_scan._write_morning_snapshot 同风格）。

    定价档直接复用消息精读的 landing：
        first首次→零定价 ｜ preview预告→半定价 ｜ landing落地兑现→已定价 ｜ routine例行→不上板
    """
    try:
        import json
        from datetime import datetime
        from pathlib import Path

        from src.工具.shared import BEIJING_TZ

        _PRICING = {"first": "零定价", "preview": "半定价",
                    "landing": "已定价", "routine": "例行"}

        # 标题 → 原始新闻（拿 url / 来源 / 发布时间 / 档位）
        by_title: dict = {}
        for it in (source_news or []):
            t = (getattr(it, "title", "") or "")[:100]
            if t and t not in by_title:
                by_title[t] = it

        messages: list = []
        links: list = []
        deep_ids: list = []
        for c in (chains or []):
            title = c.get("title", "") or ""
            it = by_title.get(title)
            # v2.10.34：这条消息推出了受益链 = 参与了选板块 = 「进深筛」（含例行公告，
            #   与"是否上看板"无关 —— 左总口径："进了深筛也就是参与了选板块的"）
            nid = str(getattr(it, "id", "") or "") if it is not None else ""
            if nid and nid not in deep_ids:
                deep_ids.append(nid)
            landing = (c.get("landing") or "first").strip() or "first"
            if landing == "routine":          # 例行公告无交易价值，不上看板
                continue
            messages.append({
                "id": len(messages),
                "news_id": nid,               # v2.10.34：补真实消息 id（消息看板打标签认亲用）
                "title": title,
                "landing": landing,
                "pricing": _PRICING.get(landing, landing),
                "source": (getattr(it, "source_id", "") or "") if it else "",
                "url": (getattr(it, "url", "") or "") if it else "",
                "published_at": str(getattr(it, "published_at", "") or "") if it else "",
                "tier": (getattr(it, "tier", "") or "") if it else "",
                "chain": c.get("chain", "") or "",
            })
            mid = messages[-1]["id"]
            for sec in (c.get("sectors") or []):
                links.append({"msg": mid, "sector": sec})

        stocks: dict = {}
        for p in (picks or []):
            sec = p.get("conduction_sector") or ""
            if not sec:
                continue
            stocks.setdefault(sec, []).append({
                "code": p.get("code", ""),
                "name": p.get("name", ""),
                "ai_score": p.get("ai_score", 0),
            })
        for v in stocks.values():
            v.sort(key=lambda x: -(x.get("ai_score") or 0))

        cnt: dict = {}
        sec_pr: dict = {}
        _RANK = {"零定价": 3, "半定价": 2, "已定价": 1}     # 数值越大越好；板块取"最不利"档（与 sector_landing 同口径）
        _msg_pr = {m["id"]: m["pricing"] for m in messages}
        for l in links:
            s = l["sector"]
            cnt[s] = cnt.get(s, 0) + 1
            pr = _msg_pr.get(l["msg"], "")
            if pr and (s not in sec_pr or _RANK.get(pr, 9) < _RANK.get(sec_pr[s], 9)):
                sec_pr[s] = pr
        for sec in stocks:
            cnt.setdefault(sec, 0)

        # v2.10.1：给每个板块补它的【申万一级显示名】—— 看板靠它把
        #   「消息 → 一级板块 → 申万三级行业 → 个股」上下对齐（纯追加字段）。
        # 🔴 v2.10.97（2026-10-20 全链路统一同花顺）：同花顺行业名**本身就是"一级"**
        #   （同花顺没有"三级行业"概念）⇒ 直接用原名，不再走 `sw3_to_sw1()`
        #   （它对同花顺名返回空串 ⇒ sw1 字段全空 ⇒ 看板"消息→板块→个股"对齐失败）。
        def _sw1(s: str) -> str:
            return s

        def _sw1d(s: str) -> str:
            return s

        sectors = [{"name": s, "msg_count": cnt[s], "stock_count": len(stocks.get(s, [])),
                    "pricing": sec_pr.get(s, ""),
                    "sw1": _sw1(s), "sw1_display": _sw1d(s)}
                   for s in sorted(cnt, key=lambda s: (-cnt[s], s))]

        now = datetime.now(BEIJING_TZ)
        out = {"date": now.date().isoformat(),
               "updated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
               "source": "live",
               "messages": messages, "links": links,
               "sectors": sectors, "stocks": stocks}
        f = Path(__file__).resolve().parent.parent.parent / "配置" / ".board_links.json"
        f.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        logger.info(f"看板链路已落盘: 消息{len(messages)} 连线{len(links)} "
                    f"板块{len(sectors)} 个股{sum(len(v) for v in stocks.values())} → {f.name}")

        # 🔴 v2.10.88（2026-10-20 09:20 左总"全部入选了深筛，怎么回事"）：**停止写这个文件**。
        #   原来把"进过受益链的消息"全部写成深筛集合（v2.10.34 自动深筛时代的语义）。
        #   现在深筛 = 人工点「入选」（`.manual_deep_news.json` 唯一来源），这个文件已经没有正确语义：
        #   今早 08:55 它被写入 24 条（= 看板全部消息），前端据此把**每一条**都标成"已入选深筛"。
        #   而 news.py 的兜底逻辑是"人工清单为空/过期 → 回退读它"，正好被这个脏集合命中。
        #   要恢复旧行为：把下面整段取消注释即可。
        # try:
        #     df = Path(__file__).resolve().parent.parent.parent / "配置" / ".deep_filtered_news.json"
        #     df.write_text(
        #         json.dumps({"date": now.date().isoformat(), "ids": sorted(set(deep_ids))},
        #                    ensure_ascii=False),
        #         encoding="utf-8",
        #     )
        #     logger.info(f"深筛结果已落盘: {len(set(deep_ids))}条 → {df.name}")
        # except Exception as e:
        #     logger.warning(f"深筛结果落盘失败(不影响选股): {e}")
        if deep_ids:
            logger.debug(f"进受益链消息 {len(set(deep_ids))} 条（不再写深筛集合文件）")
    except Exception as e:
        logger.warning(f"看板链路落盘失败(不影响选股): {e}")


def _deep_screen_enabled() -> bool:
    """v2.10.53（2026-10-15 左总"人工深筛"）：深筛（AI 精读 + 六问打分）是否启用。

    配置在 `配置/选股策略.yaml` 的 `深筛.启用`（默认 **false = 停用**，深筛暂由人工替代）。
    停用时：**只跳过 ① 消息精读**（原始消息直接转格式喂受益链）。
    ⚠️ 2026-10-18 更正（原注释写"跳过①和④"，与代码不符）：
       v2.10.37 起 ④ 六问打分**不再跟着停** —— 它的 ai_score 是选股排序/筛股的唯一依据，
       停了就没分数。所以"深筛停用" ≠ "个股不打分"，两件事已经解耦。
    读不到配置 → 返回 True（**最坏 = 没改**，不影响旧行为）。
    回滚：把 `深筛.启用` 改回 true。
    """
    try:
        from src.工具.策略配置 import get_strategy
        cfg = get_strategy() or {}
        v = (cfg.get("深筛") or {}).get("启用")
        return True if v is None else bool(v)
    except Exception:
        return True


async def ai_penetration(picks: list[dict], news_items: list, hours: int | None = None) -> tuple[list, bool]:
    """AI单点穿透六问 — DeepSeek逐只判断，推断不出受益逻辑就淘汰。

    返回 (filtered, ai_ok)：
    - ai_ok=True：六问正常完成（可能全淘汰，调用方应尊重 AI 判断）
    - ai_ok=False：LLM 技术性失败（异常/超时），filtered 为原候选放行

    流程：
    1. v2.9.32：路1已下线 → 候选池由「消息→受益链→板块→AI挑个股」产出（见下 2~5 步）
    2. 实时价格上下文（六问⑤市场定价）
    3. 分析师一致预期上下文（超预期/不及预期）
    4. 六问结构化穿透（q1-q6 逐问）——v2.6.9 分批：每批20只，最多4批（80只）
    5. 定价过高 → 自动降档（S→A, A→B, B→C），降成C直接淘汰；预警 → 加警告
    """
    # ── v2.7.67 三步分层：初筛 → 消息精读 → 受益链 → 查表 → 候选股 ──
    # 取代旧的 discover（AI直接推股票，一步跨太大推不准）
    # v2.10.0：_board_chains/_board_news 只为「看板三列链路落盘」留存（见末尾 _dump_board_links）
    _board_chains: list = []
    _board_news: list = []
    if news_items:
        try:
            from src.分析.核心.ai_news_filter import ai_news_filter
            good_news = await ai_news_filter(news_items)
        except Exception as e:
            logger.warning(f"AI初筛失败，退回全量: {e}")
            good_news = []
        source_news = good_news if good_news else news_items
        _board_news = source_news

        if source_news:
            try:
                # ① 消息精读（AI调用A：读透消息本身，落地性检验）
                # v2.10.53（左总"人工深筛"）：深筛停用时**跳过精读**，原始消息直接喂给受益链
                if _deep_screen_enabled():
                    from src.分析.核心.news_deep_read import deep_read_news
                    deep_read = await deep_read_news(source_news)
                else:
                    # ⚠️ 受益链要的是"精读格式"的 dict（它会 .get('q1') 等）→ 必须转换，
                    #    不能直接传 NewsItem 对象（那样会 AttributeError）。
                    from src.分析.核心.benefit_chain import news_to_deep_read
                    deep_read = news_to_deep_read(source_news)
                    logger.info(f"深筛已停用（人工替代）→ 跳过① 消息精读（{len(deep_read)} 条转原文直喂受益链）")

                # ② 受益链推断（AI调用B：消息 → 受益链 + 板块）
                from src.分析.核心.benefit_chain import infer_benefit_chain
                chains = await infer_benefit_chain(deep_read)
                _board_chains = chains

                # ③ 受益链板块 → 查成分股表 → 候选股（数据层）
                picks = await _merge_sector_candidates(picks, chains, news_items)
            except Exception as e:
                logger.warning(f"三步分层推断异常，回退: {e}")

    if not picks:
        _dump_board_links(_board_chains, picks, _board_news)
        return picks, True

    from src.配置.settings import settings
    if not settings.LLM_API_KEY:
        logger.warning("AI穿透跳过：无API Key")
        _dump_board_links(_board_chains, picks, _board_news)
        return picks, False

    # ── v2.7.70 恢复广撒网：分批打分（每批20只，最多8批=160只），合并各批结果 ──
    # 票量恢复：不再靠精筛压数量，利好就打分留下，量大交给市场。
    batch_size = 20
    # v2.9.42（2026-09-24）：8 → 20（上限 160 → **400 只**）。
    # 原因：《05》改成"粗筛直通"后候选池从 ~14 只涨到 80~248 只，
    #   原 160 只上限会把后面的候选整批丢掉（静默截断）。
    max_batches = 20
    batches = [
        picks[i : i + batch_size]
        for i in range(0, min(len(picks), batch_size * max_batches), batch_size)
    ]
    all_filtered: list[dict] = []
    all_ok = True
    # ── v2.10.37（2026-10-17 左总"取消 SAB，只看分数"）──
    # 六问打分**始终执行**：只为拿 ai_score 做排序/筛股；**grade 不再使用、不再展示**。
    # 预计算命中时零 LLM 调用（`_penetrate_batch` 内走预计算旁路读 grades）。
    # 与 v2.10.53 的关系：`_deep_screen_enabled()` 仍只管「① 消息精读」（见上文 746 行），
    #   不再连带把「④ 个股打分」一起关掉 —— 否则 ai_score 缺失、无法按分数筛股。
    # 回滚：恢复 `if not _deep_screen_enabled(): all_filtered = list(picks)` 分支。
    for batch in batches:
        filtered, ok = await _penetrate_batch(batch, news_items, hours=hours)
        if not ok:
            all_ok = False  # 有一批技术失败 → 整体按"部分失败"处理（放行该批）
        all_filtered.extend(filtered)

    if len(batches) > 1:
        logger.info(f"AI穿透分批完成: {len(picks)}只分{len(batches)}批 → 合并{len(all_filtered)}只")

    _dump_board_links(_board_chains, all_filtered, _board_news)
    return all_filtered, all_ok


async def picks_from_chains(chains: list[dict], news_items: list) -> list[dict]:
    """v2.10.75（2026-10-18 左总"入选并分析的同时就把股票选出来"）：**给定受益链直接出票**。

    场景：看板点「🔗 分析」→ 受益链已算出 sectors → 本函数立刻出票 → 写看板快照，
          不再等 09:15 的全量扫描。

    与 `ai_penetration()` 的区别：**跳过初筛 / 精读 / 受益链**（人工路径已完成），
    只做「板块 → 成分股 → AI 挑真受益 → 六问打分」。

    Args:
        chains: 受益链结果，每条 {"title","chain","sectors":[...],"landing"}（`sectors` 为空表示 AI 判定不落地）
        news_items: 当天消息（供构建"个股当天利好/利空表"；可为空）

    Returns:
        打分后的候选列表（字段与主链路一致：code/name/price/ai_score/conduction_sector …）
    """
    chains = [c for c in (chains or []) if (c or {}).get("sectors")]
    if not chains:
        logger.info("人工出票：受益链无板块（判为不落地/已定价）→ 不出票")
        return []

    picks = await _merge_sector_candidates([], chains, news_items)
    if not picks:
        logger.info("人工出票：板块没挑出候选股 → 不出票")
        return []

    # 六问打分（批大小/批数与主链路一致，见 ai_penetration 内的说明）
    batch_size, max_batches = 20, 20
    batches = [
        picks[i: i + batch_size]
        for i in range(0, min(len(picks), batch_size * max_batches), batch_size)
    ]
    out: list[dict] = []
    for batch in batches:
        filtered, _ok = await _penetrate_batch(batch, news_items, hours=None)
        out.extend(filtered)

    # v2.10.75：补股票名 —— `_merge_sector_candidates` 产的候选不带 name，
    #   不补的话看板上只显示代码（左总最烦"看不出是啥票"）。
    try:
        _nm = _load_code_name_map()
        for p in out:
            if not p.get("name"):
                p["name"] = _nm.get(str(p.get("code")), "")
    except Exception as e:
        logger.warning(f"补股票名失败（不影响出票）: {e}")

    logger.info(f"人工出票：受益链 {len(chains)} 条 → 候选 {len(picks)} 只 → 六问后 {len(out)} 只")
    return out


def _fetch_mention_history(codes: list[str], news_items: list, current_titles: dict[str, set]) -> dict[str, dict]:
    """窗口内每只候选被"其他消息"提及的历史（A：AI 判断首次vs兑现的真实依据）。

    排除候选自身催化标题（当前消息不算历史，前缀模糊匹配防截断差异）；
    顺带收集与这些消息关联的板块标签。
    返回 {code: {"count": int, "titles": [...], "sectors": set()}}
    """
    hist: dict[str, dict] = {c: {"count": 0, "titles": [], "sectors": set()} for c in codes}
    # v2.7.29：公司小消息（cat:公司 且无大订单词）不算"另被提及"历史——
    # 回购/担保/章程这类噪音不该让 AI 误判"预期已消化"
    try:
        from src.分析.核心.stock_picker import BIG_ORDER_KW
    except Exception:
        BIG_ORDER_KW = []
    for item in news_items:
        title = (item.title or "").strip()
        tags = item.tags or []
        if any(t == "cat:公司" for t in tags) and not any(kw in title for kw in BIG_ORDER_KW):
            continue  # 公司小消息不参与历史提及统计
        mentioned = [t[6:] for t in tags if isinstance(t, str) and t.startswith("stock:")]
        if not mentioned:
            continue
        sectors = [t[7:] for t in tags if isinstance(t, str) and t.startswith("sector:")]
        for code in mentioned:
            if code not in hist:
                continue
            if title:
                _cur = current_titles.get(code, set())
                if any(title.startswith(ct[:20]) or ct.startswith(title[:20]) for ct in _cur):
                    continue  # 当前催化不算历史
            hist[code]["count"] += 1
            if title and len(hist[code]["titles"]) < 5:
                hist[code]["titles"].append(title[:60])
            hist[code]["sectors"].update(sectors)
    return hist


# v2.7.17：S级政策/A级"有实质关联"候选的保留判断（AI判放弃/跳过时的规则层兜底）。
# 保护对象：S级政策（is_policy）或 A级；排除硬性利空 / 无实质关联垃圾 / 严重抢跑。
_HARD_KW = ["风险", "立案", "退市", "减持", "问询", "监管", "处罚", "诉讼", "质押", "利空", "ST"]
_JUNK_KW = ["无实质关联", "与公司无关", "非公司", "无关联", "不相关", "与股票无关", "非该股", "非公司催化"]
_CHASE_KW = ["抢跑", "涨停", "连板", "超15%", "超15", "涨幅过大", "追高"]
# v2.7.69：弱关联兜底词表已删除——弱关联判定标准改由定档 AI 的 prompt 写死，
# 不再用关键词事后纠偏（用户：安全网前置，AI 一次判准，不搞两套裁判）。


def _should_keep(grade: str, is_policy: bool, reason: str) -> bool:
    """是否把 AI 判放弃/跳过的候选保留为观察。"""
    if not ((is_policy and grade == "S") or grade == "A"):
        return False
    if any(kw in reason for kw in _HARD_KW):
        return False
    if any(kw in reason for kw in _JUNK_KW):
        return False
    if any(kw in reason for kw in _CHASE_KW):
        return False
    return True


async def _penetrate_batch(batch: list[dict], news_items: list, hours: int | None = None) -> tuple[list, bool]:
    """单批六问穿透（≤20只）。逻辑与旧版 ai_penetration 主体一致。"""
    from src.配置.settings import settings
    from src.分析.核心.llm_client import llm_client
    from src.分析.核心.personalized import get_personalized_prefix

    # 实时价格上下文（现价/当日涨幅/3日涨幅/换手率/流通市值）
    price_ctx = await _fetch_price_context([p["code"] for p in batch])

    # v2.7.54: 规则层硬性拦截——3日涨幅>15%直接排除（取消警告机制，含S级；
    # 连续涨停股买预期卖事实，追高即接盘）。
    _pct3d = lambda c: price_ctx.get(c, {}).get("pct_3d", 0) or 0
    _chased = [p for p in batch if _pct3d(p["code"]) > 15]
    if _chased:
        for p in _chased:
            logger.warning(f"轨迹硬排除(3日+{_pct3d(p['code']):.0f}%超15%拦截): {p['code']} {p.get('name', '')}")
        batch = [p for p in batch if _pct3d(p["code"]) <= 15]
        if not batch:
            return [], False

    # ── v2.10.28（2026-10-10 左总）：AI 预计算旁路（六问定档）──
    # WorkBuddy 已判好每只的 grade/score/reason → 直接组装返回、不调 LLM。
    # ⚠️ 规则层拦截（3 日涨幅 >15%）已在上面跑完并生效，这里**只替代"AI 打分"这一步**；
    #    未命中 / 我给的某只没有结果 → 走下面原逻辑（**最坏 = 没改**）。
    from src.分析.核心.预计算 import get as _pre
    _grades = _pre("grades")
    _pre_hit: list = []
    if _grades:
        # 🔴 v2.10.117（2026-10-21 左总"很多板块推不出个股"）：**部分命中不再整批丢弃**。
        #   原写法：命中不足时 `continue` 跳过未命中的票，只要批内有 1 只命中就
        #   `return _out, True` ⇒ **未命中的票既不走 AI、也不放行、还不打警告**。
        #   实测（2026-10-20 真实 7 批）：14/20、8/20、19/20、5/20、20/20、20/20、2/20
        #   ⇒ 140 只候选静默丢 52 只（37%），这是"板块有票池却选不出票"的第二大原因。
        #   现在与受益链（v2.10.84）同口径：**命中的用我的、未命中的回退真跑 AI**，最后合并。
        _miss = []
        for p in batch:
            g = _grades.get(str(p.get("code")))
            if isinstance(g, dict):
                _pre_hit.append({**p, **g})      # 我的判断覆盖 AI 字段，其余保留
            else:
                _miss.append(p)
        if not _miss:
            logger.info(f"六问定档：用预计算结果 {len(_pre_hit)} 只（未调 LLM，全命中）")
            return _pre_hit, True
        logger.info(f"六问定档：预计算命中 {len(_pre_hit)}/{len(batch)} 只，"
                    f"未命中 {len(_miss)} 只 → 回退 AI 打分（v2.10.117）")
        batch = _miss          # 只对未命中的跑 AI，命中的不重复烧钱

    # A: 窗口内该股被其他消息提及的历史（AI 判断首次vs兑现）
    try:
        cur_titles = {}
        for p in batch:
            cur_titles[p["code"]] = {
                (t.get("text", "") if isinstance(t, dict) else str(t)).strip()
                for t in p.get("titles", [])
            }
        hist = _fetch_mention_history([p["code"] for p in batch], news_items, cur_titles)
    except Exception:
        hist = {}

    # 分析师一致预期上下文（方向D：超预期/不及预期判断）
    expect_ctx = ""
    try:
        from src.分析.核心.personalized import get_expectation_context_for_stocks
        expect_ctx = get_expectation_context_for_stocks([p["code"] for p in batch[:12]])
    except Exception:
        expect_ctx = ""

    # 构建候选上下文（v2.7.1：标注预告措辞，供AI判断"首次vs兑现"）
    ctx_parts = []
    for i, p in enumerate(batch, 1):
        name = p.get("name", "") or price_ctx.get(p["code"], {}).get("name", "")
        display = f"{name}({p['code']})" if name else p['code']
        titles = "；".join(p.get("titles", [])[:3])
        contents = "；".join(p.get("contents", [])[:2])[:300]  # 正文细节（六问④⑤⑥需要）
        srcs = "、".join(p.get("sources", [])[:3])
        pc = price_ctx.get(p["code"], {})
        price_line = (
            f"   现价 {pc.get('price', 0):.2f} | 今日 {pc.get('pct', 0):+.2f}% | "
            f"3日 {pc.get('pct_3d', 0):+.2f}% | 换手 {pc.get('turnover', 0):.1f}% | "
            f"流通 {pc.get('cap', 0):.0f}亿"
        )
        # v2.7.25: K线两源都失败时明确告知AI"抢跑风险未知"，不再静默
        if pc.get("traj_verdict") == "数据不足":
            price_line += "\n   ⚠️3日涨幅数据获取失败（K线接口异常），抢跑风险未知，注意连续涨停可能"
        strength_line = _strength_summary_for(p)
        src_line = f"   来源: {srcs}" if srcs else ""
        content_line = f"   内容: {contents}" if contents else ""
        # v2.7.1：预告措辞标注（预计/拟/预告/计划/有望/或将 = 预期形成阶段）
        _yu_gao_kw = ["预计", "拟", "预告", "计划", "有望", "或将", "准备", "意向", "筹备", "据传", "传闻"]
        if any(kw in (titles + contents) for kw in _yu_gao_kw):
            content_line += "\n   ⚠️含预告/传闻措辞（预计/拟/预告等）——判断这是『首次预期』还是『之前预告过的落地兑现』"
        # v2.7.6 A：窗口内另被提及的历史（次数多=可能已被炒作/预期消化）
        # v2.7.8：S级豁免——S级=政策级"单点穿透即推"，按昨天(v2.7.5)逻辑不受历史提及干扰
        mh = hist.get(p["code"]) if hist else None
        # v2.10.60（SAB 彻底清除）：原「S 级豁免历史提及干扰」→ 改为「**政策级**豁免」（判据从 tags 推，语义等价）
        if mh and mh.get("count") and not p.get("is_policy"):
            span = f"近{hours}小时" if hours else "窗口内"
            mh_txt = f"{span}另被提及{mh['count']}次"
            if mh.get("titles"):
                mh_txt += "；" + "；".join(mh["titles"][:4])
            if mh.get("sectors"):
                mh_txt += "；板块:" + "、".join(sorted(mh["sectors"])[:5])
            content_line += f"\n   📜 {mh_txt}"
        # v2.7.69 任务②：候选股携带消息精读层的 landing 字段（routine/landing/preview/first）
        _landing = p.get("landing", "")
        if _landing:
            _landing_txt = {
                "first": "首次利好",
                "preview": "预告阶段",
                "landing": "落地兑现(利好出尽)",
                "routine": "例行公告(无交易价值)",
            }.get(_landing, _landing)
            content_line += f"\n   🎯落地性:{_landing_txt}"
        ctx_parts.append(
            f"{i}. {display} [候选待定档]\n"
            f"{price_line}\n"
            f"{_biz_line(p['code'])}\n"      # v2.10.61：主营构成（AI 判 biz_ok 的唯一依据）
            f"{('   ' + strength_line) if strength_line else ''}\n"
            f"{src_line}\n   标题: {titles}"
            f"{content_line}"
        )

    ctx = "\n\n".join(ctx_parts)
    if expect_ctx:
        ctx += f"\n\n【分析师一致预期】\n{expect_ctx[:1500]}"

    try:
        persona = get_personalized_prefix()
        result = await llm_client.chat_json(
            system_prompt=(
                f"{persona}\n"
                + "你是选股评分官。对每只候选股票，只回答一个问题：**这条消息带动的利好，强度有多大？**\n\n"
                "唯一职责：判断【利好强度】，打 0-100 分。\n"
                "不判断涨不涨、不判断抢跑、不判断落地兑现、不判断关联强弱——那些交给市场，不是你的职责。\n\n"
                "评分标准（利好强度，只分三档边界，中间自由给分）：\n"
                "- 强利好（80-100 分）：国务院/央行/政治局级政策、产业拐点、超预期业绩、重大突破、超大订单\n"
                "- 中等利好（60-79 分）：部委级政策、明确涨价、中标大单、业绩预增、战略合作落地\n"
                "- 弱利好（40-59 分）：一般性利好、金额不大订单、普通合作、行业景气（非独家）\n"
                "- 非利好（<40 分）：例行公告、金额极小订单、纯蹭概念、无实质利好 → 给低分（系统会按分数线淘汰）\n\n"
                "只有【明确利空】（减持/立案/退市/预亏/暴雷）才直接放 skip，其余一律打分（不淘汰）。\n"
                "例行公告/小订单/蹭概念 → 不打高分即可（给 <40 分），不用特别标注。\n\n"
                "输出要求：\n"
                "- score=0-100 的利好强度分（唯一核心字段）\n"
                "- reason=一句话（这消息利好什么、多强，≤40字）\n"
                "- 另外给三个 0/1 标记（v2.8.0 新增，**只用于排序与排雷，不影响 score 的打分口径**）：\n"
                "  biz_ok：受益是否与该公司【主营业务】直接相关（**依据提示里给出的『主营:』一行判断**——"
                "主营产品/经营范围对得上这条消息的受益环节 = 1；蹭概念/仅板块联动/只是配套衍生 = 0；"
                "主营写的是行业大类（如『电气机械及器材制造业』）时，看经营范围里有没有该受益环节）\n"
                "  has_catalyst：是否有【尚未兑现】的明确催化（利好已兑现/纯跟风/力度弱 = 0）\n"
                "  no_risk：逻辑里是否【没有】暴露风险（协议未敲定/落地不确定/传闻阶段/已高位炒作 = 0）\n"
                "- logic=推断链，用箭头→串成一条通顺连贯的推理，按「催化→受益→力度→时效→风险」五段写，≤140字：\n"
                "  每段要写具体、写完整（谁/什么变化/传导路径），段与段之间用因果衔接词（因为/从而/因此/但/所以）承前启后，不能是五个孤立短语。\n"
                "  催化=消息到底带来了什么具体变化；受益=变化通过什么路径传导给谁；力度=利好的量级多大；时效=多久兑现、中间有哪些验证节点；风险=什么前提下这条逻辑不成立。\n"
                "  示例：「免税政策加码，直接提高离岛免税购物额度 → 政策抬高居民免税消费需求，免税运营商营收预期改善 → 国家级政策、额度提升幅度大，属强催化 → 短期情绪先行，业绩兑现需看后续销售数据 → 若销售数据不及预期或政策落地打折，逻辑转弱」\n"
                'JSON: {"picks":[{"code":"代码","score":整数0-100,"reason":"一句话",'
                '"logic":"催化→受益→力度→时效→风险",'
                '"biz_ok":0/1,"has_catalyst":0/1,"no_risk":0/1}],'
                '"skip":[{"code":"代码","reason":"明确利空原因"}]}'
            ),
            user_prompt=f"候选股票（已含实时价格与消息，逐一打利好强度分）：\n{ctx}\n\n请逐一打分，只有明确利空才 skip，其余都给分。",
            max_tokens=8000,
            temperature=0,
        )

        passed = {p["code"]: p for p in (result.get("picks") or []) if p.get("code")}
        skip_info = {s["code"]: str(s.get("reason", "") or "")[:40] for s in (result.get("skip") or []) if s.get("code")}

        # v2.7.70：档位按消息性质定（政策→S/行业→A/其他→B，与消息看板同源），
        # AI 分数只用于【档内排序】+【分数线以下淘汰】。低于40分不上榜。
        # v2.7.75 实验记录：曾提分到50（"当天口径"优化），9/3 重跑实锤——当天胜率 53%→54%
        # 几乎不变、票量 128→50 砍61%、S档只剩1只过度收敛。结论：分数≠当天涨跌，卡分数是
        # 砍票不涨胜率的负优化，回退30保持广撒网（票多才是胜率保障=用户原则）。
        # v2.7.86：门槛 30→40。根因：9/14 复盘 30 只里 15 只 AI 明确判"逻辑不成立/误关联/纯蹭"
        # 却拿 30 分（保底最低分）卡线过关推给用户，当天全亏。提到 40 后这 15 只（全是≤40分垃圾）
        # 被淘汰，且仍保留 15 只真受益票（中国巨石72/德赛62/山东玻纤58等），不违背广撒网原则。
        _SCORE_FLOOR = 40

        filtered = []
        for p in batch:
            if p["code"] in skip_info:
                # 明确利空（减持/立案/退市/预亏/暴雷）→ 淘汰
                logger.info(f"AI判利空淘汰: {p['code']} {p.get('name', '')} - {skip_info[p['code']]}")
                continue
            if p["code"] in passed:
                info = passed[p["code"]]
                # 读 AI 给的利好强度分
                try:
                    ai_score = int(str(info.get("score", "")).strip())
                except (TypeError, ValueError):
                    ai_score = 0
                p["ai_score"] = ai_score
                p["ai_reason"] = str(info.get("reason", "")).strip()
                p["ai_logic"] = str(info.get("logic", "")).strip()  # v2.7.74 推断链（催化→受益→力度→时效→风险）
                # v2.8.0：三个 0/1 标记（用于综合分排序 + 排雷；解析失败存 None，下游按"中性"处理不误杀）
                for _k in ("biz_ok", "has_catalyst", "no_risk"):
                    try:
                        p[_k] = int(float(str(info.get(_k, "")).strip()))
                    except (TypeError, ValueError):
                        p[_k] = None
                p["ai_passed"] = True
                # 低于分数线 → 不上榜（取消）
                if ai_score < _SCORE_FLOOR:
                    logger.info(f"AI低分取消(<{_SCORE_FLOOR}): {p['code']} {p.get('name','')} 分={ai_score}")
                    continue
                # v2.10.60（2026-10-17 SAB 彻底清除）：**不再定档** —— 原「政策→S/行业→A/其他→B」整段删除。
                #   档位字段不再写入；唯一排序依据 = ai_score。
                logger.info(f"AI评分: {p['code']} {p.get('name','')} → {ai_score}分")
                filtered.append(p)
            else:
                # AI 未覆盖该候选 → 不静默放行，宁缺毋滥
                logger.info(f"AI未覆盖候选: {p['code']} {p.get('name','')}")
                continue

        # v2.10.60（SAB 彻底清除）：原「S 在前，同级内分高在前」→ 改为**纯按分数降序**
        filtered.sort(key=lambda x: -(x.get("ai_score", 0)))

        delta = len(batch) - len(filtered)
        if delta:
            logger.info(f"AI打分: {len(batch)}→{len(filtered)}只（淘汰{delta}只）")

        # v2.7.74 推断记录：记录最终入选的，含完整推断链（催化→受益→力度→时效→风险）+ 理由
        try:
            from src.工具.inference_log import append_inference
            rec_lines = []
            for p in filtered:
                if any("cninfo" in str(s).lower() for s in (p.get("sources") or [])):
                    continue
                _score = p.get("ai_score", 0)
                _lg = str(p.get("ai_logic", "")).strip()
                _rs = str(p.get("ai_reason", "")).strip()[:60]
                _head = f"🔍 {p['code']} {p.get('name', '')} [{p.get('grade', '')}级 {_score}分]"
                if _lg:
                    rec_lines.append(f"{_head} {_lg} · {_rs}")
                else:
                    rec_lines.append(f"{_head} {_rs}")
            if rec_lines:
                append_inference(f"AI评分定档（入选{len(rec_lines)}只）", rec_lines)
        except Exception:
            pass

        # v2.10.117：把"预计算命中"的票合回来（原来 partial 命中时它们之外的全丢，
        #   命中的却因 return 早退没受影响；现在未命中的走了 AI，两者必须合并再返回）
        if _pre_hit:
            filtered = _pre_hit + filtered
            filtered.sort(key=lambda x: -(x.get("ai_score", 0) or 0))
            logger.info(f"六问合并: 预计算 {len(_pre_hit)} 只 + AI 打分 {len(filtered) - len(_pre_hit)} 只"
                        f" = {len(filtered)} 只")

        return filtered, True

    except Exception as e:
        logger.warning(f"AI穿透异常: {e}，放行该批")
        # v2.10.117：异常时才放行未命中的那批；命中的预计算票不能跟着丢
        return (_pre_hit + batch), False
