# -*- coding: utf-8 -*-
"""
受益链推断（v2.7.67，三步分层重构的第②步）——AI调用B。

职责：读"消息精读"后的消息，推断：
- 受益链（这条消息引发什么样的产业链变化，谁先受益、谁后受益）
- 板块（受益链对应的 A 股行业板块，限定在系统已有的板块名内）

注意：本模块只推到"板块"，不推候选股——候选股由下游"查成分股表 + 定档(AI调用C)"完成。
（用户明确：候选股在第三个 AI 推断，不是这里）

与"板块传导"的区别：旧板块传导用规则查表（机械空降整板块），
本模块用 AI 语义推断"这条消息的受益链 → 对应板块"，再查表。
"""
import time

from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_cache: dict = {"ts": 0.0, "data": [], "key": ""}
_CACHE_TTL = 1800

# v2.7.93：单条消息最多输出几个受益板块。
# 原无上限 → 实测 2026-09-16"电子信息制造业十五五规划"一条推了 9 个板块
# （半导体设备/集成电路制造/封测/数字芯片设计/模拟芯片设计/消费电子零部件/面板/被动元件/印制电路板），
# 9 条消息合计 21 个不重复板块 → 最终只有 9 个板块有票、每板块仅 2.3 只
# （与用户诉求"板块少而精、每个板块股票多"正相反）。3 个 = 只留最直接受益的。
_SECTOR_MAX_PER_NEWS = 3

# v2.10.97（2026-10-20）：板块体系换成**同花顺**（废弃 v2.7.69 的申万三级 336）。
# v2.10.109（2026-10-21）：放开成 **行业 90 + 概念 375 = 465**（左总"概念板块也要能用"）。
# 理由：同花顺板块名 = 软件里看到的名字（左总要对照学习）；申万名和软件对不上；
#      三级粒度过细（"钾肥"）多数行情源取不到。成分股见 `ths_components.json` / `ths_concept_components.json`。
def _valid_sectors() -> list[str]:
    """选股板块白名单 = **同花顺「行业板块 90」+「概念板块 375」**（v2.10.109 全链路统一）。

    🔴 2026-10-21 左总："板块只有概念板块和行业板块，就是和手机版同花顺一样的；
       无论是传导至板块，还是板块传导至股票，都用同花顺的板块。"

    白名单的作用是**校验 AI 输出的板块名是否合法**（防编造），
    不是让 AI 从清单里挑 —— 板块是 AI 读消息正文判断出来的，涉及就写、不涉及就没有。
    ⇒ 清单越大只提高**召回**（原来说"机器人"会被丢掉，现在能保住），不降低精度。

    ⚠️ 白名单 = **名字全集**（概念 375 来自 `ths_concepts.json` 清单，不依赖成分股是否已抓）；
       「板块→个股」查不到成分股时返回空、该板块不产票（`ths_sector.codes_of`）。
    ⚠️ v2.10.111：**申万兜底已整体删除**（左总"全部取消"）—— 两个文件都缺失就返回空，不再退回申万。
    """
    try:
        from src.工具.ths_sector import ths_sector_names
        names = ths_sector_names()
        if names:
            return names
    except Exception:
        pass
    return []          # v2.10.111：申万兜底已整体删除（左总"申万三级全部取消"）


def _cache_key() -> str:
    import datetime as _dt
    now = _dt.datetime.now()
    return f"{now:%Y-%m-%d}-{now.hour}"


def news_to_deep_read(news_items: list) -> list[dict]:
    """v2.10.53（2026-10-15 左总"人工深筛"）：把**原始消息**转成 `infer_benefit_chain` 能吃的格式。

    背景：精读（news_deep_read）本来产出 {title, q1=改了啥, q2=幅度, q4=周期, landing}。
    深筛停用（跳过精读）时，用**消息原文**顶替：title=标题，q1=正文前 300 字，其余留空。
    这样受益链照跑，且输入格式与精读时一致（不会因 `.get()` 报错）。

    兼容两种输入：NewItem 对象 / dict。
    """
    out: list[dict] = []
    for it in (news_items or []):
        # 🔴 v2.10.54 修：sqlite3.Row **不是 dict**，用 isinstance(dict) 判断会掉进 else 分支、
        #    再 getattr 取 title → 永远拿到空串 → AI 收到"空内容"、板块全空。
        #    正确做法：凡是支持按键取值（Mapping / sqlite3.Row / dict）就按 key 取。
        if isinstance(it, dict) or hasattr(it, "keys"):
            try:
                t = str(it["title"] or "")
            except Exception:
                t = ""
            try:
                c = str(it["content"] or "")
            except Exception:
                c = ""
        else:
            t = str(getattr(it, "title", "") or "")
            c = str(getattr(it, "content", "") or "")
        out.append({
            "title": t,
            "q1": c[:300],
            "q2": "",
            "q4": "",
            "landing": "",
            "landing_note": "",
        })
    return out


async def infer_benefit_chain(deep_read: list[dict], use_cache: bool = True) -> list[dict]:
    """读精读后的消息，推断受益链 + 板块。

    Args:
        deep_read: deep_read_news 的输出，每条含 title/q1/q2/q4/q6/landing/landing_note
        use_cache: 是否允许命中"本小时缓存"。
            🔴 v2.10.143（2026-10-26 09:11 左总"选了4条，3个分析以后全部变成Kimi了"）：
               `_cache_key()` 只按【日期+小时】算（如 `2026-10-26-9`）、TTL 1800 秒，
               **完全不看输入内容**。手动点分析是"逐条"调用，第 1 条（Kimi）算完写了缓存，
              第 2、3 条在同一小时内命中缓存 ⇒ **直接返回 Kimi 的标题/板块**。
               实测：脑机接口、卫星互联网两条的结果都被写成了 Kimi 的。
            ⇒ **手动分析（左总亲手点）必须传 use_cache=False**，否则一定是错的。

    Returns:
        [{"title","chain","sectors":[...],"landing":"..."}]，失败返回 []
    """
    if not deep_read:
        return []

    from src.配置.settings import settings
    if not settings.LLM_API_KEY:
        return []

    global _cache
    now = time.time()
    key = _cache_key()
    if use_cache and _cache["data"] and now - _cache["ts"] < _CACHE_TTL and _cache["key"] == key:
        return _cache["data"]

    # ── v2.10.28（2026-10-10 左总）：AI 预计算旁路（受益链）──
    # 命中则直接用 WorkBuddy 的推断结果、不调 LLM；未命中 → 走下面原逻辑（最坏 = 没改）
    from src.分析.核心.预计算 import get as _pre
    _ch = _pre("chains")
    _pre_hit: list = []
    _miss_pos: list[int] = []
    if _ch:
        # 🔴 v2.10.84（2026-10-19 08:59 左总"为什么除了第一个后面都没有显示板块"）：
        #   原来只要有预计算结果就**整批直接返回**，完全不检查它是否覆盖本次要分析的 deep_read。
        #   今早实测：预计算 9 条、人工入选 6 条 → 只有 1 条标题能对上，
        #   另外 4 条 sectors=[] 被当成"已分析"落盘 ⇒ 看板上既没板块、也没「待分析」按钮的死行。
        #   改为**按标题精确匹配**：命中的用预计算，未命中的回退真跑 AI，最后合并。
        _by_title = {}
        for _c in _ch:
            _t = str(_c.get("title", "")).strip()
            if _t:
                _by_title[_t] = _c
        _miss = []
        for _i, _d in enumerate(deep_read):
            _c = _by_title.get(str(_d.get("title", "")).strip())
            if _c is not None:
                _pre_hit.append({**_c,
                                 "title": _d.get("title", "") or _c.get("title", ""),
                                 "tier": _d.get("tier", "") or _c.get("tier", "") or "B"})
            else:
                _miss.append(_d)
                _miss_pos.append(_i)
        if not _miss:
            logger.info(f"受益链推断：用预计算结果 {len(_pre_hit)} 条（未调 LLM，全命中）")
            return _pre_hit
        logger.info(f"受益链推断：预计算命中 {len(_pre_hit)}/{len(deep_read)} 条，"
                    f"未命中 {len(_miss)} 条 → 回退真跑 AI")
        deep_read = _miss          # ⚠️ 只对未命中的跑 AI，命中部分不重复烧钱

    from src.分析.核心.llm_client import llm_client
    from src.分析.核心.personalized import get_personalized_prefix

    # 组装上下文：精读后的消息（标题 + 精读要点）
    ctx_lines = []
    for i, d in enumerate(deep_read):
        ctx_lines.append(
            f"{i}. {d.get('title','')}\n"
            f"   改了啥:{d.get('q1','')}\n"
            f"   幅度:{d.get('q2','')}\n"
            f"   周期:{d.get('q4','')}\n"
            f"   落地性:{d.get('landing','')} {d.get('landing_note','')}"
        )
    ctx = "\n\n".join(ctx_lines)

    persona = get_personalized_prefix()
    # 🔴 v2.10.109（2026-10-21 左总"板块只有概念和行业两类，跟手机版同花顺一样"）：
    #   原来提示词写的是"只从【同花顺行业板块】里选，光模块/固态电池这类概念不要写、选最接近的行业"
    #   ⇒ **与左总要求完全相反**（他就是要概念板块）。
    #   现在：两类都给，概念名照写。
    from src.工具.ths_sector import industry_names as _ind_names, concept_names as _con_names
    _inds, _cons = _ind_names(), _con_names()
    valid_list = ("【行业板块 " + str(len(_inds)) + " 个】" + "、".join(_inds) + "\n"
                  + "  【概念板块 " + str(len(_cons)) + " 个】" + "、".join(_cons))

    try:
        result = await llm_client.chat_json(
            system_prompt=(
                f"{persona}\n"
                "你是受益链分析官。对以下每条消息，推断三件事：\n"
                "1. 受益链：这条消息引发什么样的产业链变化？谁的需求/收入会因此增加？\n"
                "   用箭头链式表达（如：电网投资增加 → 特高压设备需求 → 电缆/变压器）\n"
                "2. 受益板块：受益链对应的 A 股板块（同花顺**行业板块或概念板块**）\n"
                "3. 驱动事件（event_id + event）：这条消息背后是**哪一个独立的驱动事件**\n"
                "\n"
                "重要约束：\n"
                "- 板块名必须是**同花顺的标准板块名**，只能取自下面两类（列表外的查不到成分股）：\n"
                f"  {valid_list}\n"
                "- 🔴 板块是**从消息正文里判断出来的**：消息涉及哪个板块就写哪个，不涉及就不写，\n"
                "  绝不许为了凑数硬塞；也不要把一个板块拆成一堆近义词。\n"
                "- 🔴 **行业板块和概念板块都可以写**（两者都是同花顺叫法）：\n"
                "  · 消息直接指向某个细分主题（固态电池 / 共封装光学(CPO) / 低空经济 / 人形机器人）→ 写**概念板块**；\n"
                "  · 消息是某个大行业整体受益（半导体 / 电力 / 军工）→ 写**行业板块**。\n"
                "  不要因为「概念不够正式」就硬套成行业，那会丢掉这条消息最关键的指向。\n"
                "- ⚠️【板块数量上限，v2.7.93】一条消息**最多输出 3 个板块**，且必须**按受益强度降序**"
                "（最直接受益的排第一）\n"
                "  宁可少而准：只保留「这条消息直接改变其需求/收入」的板块；链条远、只是沾边/配套/衍生的一律不写\n"
                "  示例：'电子信息制造业十五五规划' → 只输出【半导体、元件、光学光电子】；"
                "不要输出 消费电子 / 计算机设备 / 通信设备 这类间接方向\n"
                "- 只输出受益链和板块，不要输出股票代码\n"
                "- 落地性为 landing（落地兑现）的消息，受益链标空，sectors 标空（利好已出尽）\n"
                "- 落地性为 routine（例行公告，无交易价值）的消息，受益链标空，sectors 标空（不推）\n"
                "\n"
                "⚠️【驱动事件去重，v2.7.99 新增，极其重要】\n"
                "给每条消息标一个 event_id（正整数）。判定标准是「背后是不是同一个驱动源」：\n"
                "- 同一个事件的重复报道 / 追踪报道 / 不同媒体转述 → 用**同一个** event_id\n"
                "- 同一条外部主线的多个侧面（如隔夜美股AI链集体走强，英伟达、光通信、科技七巨头\n"
                "  分别被写成 3 条消息）→ 这些属于**同一个**驱动事件，用同一个 event_id\n"
                "- 不同公司、不同部门、不同政策各自独立发生的催化 → 用**不同** event_id\n"
                "\n"
                "示例（假设这 5 条同时出现）：\n"
                "  A「英伟达CEO预计明年芯片销量约为今年两倍」╮\n"
                "  B「美股光通信板块大涨，Ciena涨超9%，迈威尔涨超7%」├ 同一晚美股AI链走强\n"
                "  C「美股科技七巨头多数上涨，英伟达涨1.86%」╯ → 全部 event_id=1，event=隔夜美股AI链走强\n"
                "  D「华为发布新AI计算架构」→ 国内独立事件，event_id=2，event=华为新AI架构\n"
                "  E「现货白银向上触及66美元/盎司，涨4.83%」→ event_id=3，event=贵金属拉升\n"
                "\n"
                "- event 字段填这个事件的一句话名称（**同一 event_id 必须填完全相同的文字**）\n"
                "- 不要为省事把不相干的消息塞进同一个 event_id（会错误合并）\n"
                "- 也不要给同一事件的重复报道编不同号（会错误堆分）\n"
                "\n"
                '输出 JSON：{"items":[{"index":消息编号,"chain":"受益链箭头链",'
                '"sectors":["板块1","板块2"],"landing":"first/landing/preview/routine",'
                '"event_id":1,"event":"驱动事件一句话"}]}'
            ),
            user_prompt=f"精读后的消息（编号 0-{len(deep_read)-1}）：\n{ctx}",
            # v2.9.8：4000 → 8000。
            # 2026-09-21 实盘事故：精读 60 条消息要 AI 逐条输出 chain+sectors+event，
            # 4000 token 装不下 → 输出在第 410 行被截断（Expecting ',' delimiter）
            # → JSON 非法 → 受益链返回 [] → 板块传导整条断掉（当日推荐全部无板块归属）。
            max_tokens=8000,
            temperature=0,
        )

        out = []
        # 🔴 v2.10.97（2026-10-20 全链路统一同花顺）：校验集 = **同花顺 90 行业**，
        #   与上面提示词里的 `valid_list` **同一个来源**（原为申万三级+一级并集）。
        _valid_set = set(_valid_sectors())
        for r in (result.get("items") or []):
            try:
                idx = int(str(r.get("index", "")).strip())
            except (TypeError, ValueError):
                continue
            if 0 <= idx < len(deep_read):
                chain = str(r.get("chain", "")).strip()
                # v2.7.93：板块数上限兜底（AI 已按受益强度降序，这里只防 AI 不守规矩）
                _secs = [s for s in (r.get("sectors") or []) if s in _valid_set]
                if len(_secs) > _SECTOR_MAX_PER_NEWS:
                    logger.info(
                        f"受益链板块截断: {deep_read[idx].get('title','')[:30]} "
                        f"{len(_secs)}个 → {_SECTOR_MAX_PER_NEWS}个"
                    )
                sectors = _secs[:_SECTOR_MAX_PER_NEWS]
                # v2.7.69：把 landing 字段透传给下游（任务②数据链），
                # 用 deep_read 里的 landing 兜底（AI 受益链没返回时）
                landing = str(r.get("landing", "")).strip() or deep_read[idx].get("landing", "")
                # v2.7.99：驱动事件编号 —— 下游 _merge_sector_candidates 用它做「共振度去重」：
                # 同源重复报道只算一次共振，不再按消息条数堆分（2026-09-18 实盘教训）。
                # 解析失败给 None，下游回退成「按标题各自独立计数」（等价于旧行为，不会误合并）。
                try:
                    _eid = int(float(str(r.get("event_id", "")).strip()))
                    if _eid <= 0:
                        raise ValueError
                except (TypeError, ValueError):
                    _eid = None
                # 🔴 v2.10.91（2026-10-20 09:22 左总"这个分析不了"）：
                #   v2.10.84 把 deep_read 缩成 _miss 后再喂 AI，AI 返回的 index 是**_miss 的下标**，
                #   但下游 manual_deep 用 idx2id（按**原始列表**下标建）映射 → 全体错位 →
                #   标题一致性校验全部判"串行"→ 结果被丢弃（日志「受益链疑似串行」）。
                #   这里换回原始下标。
                _oi = _miss_pos[idx] if (_miss_pos and 0 <= idx < len(_miss_pos)) else idx
                out.append({
                    "index": _oi,   # v2.10.91：原始列表下标（不是 _miss 的下标）
                    "title": deep_read[idx].get("title", ""),
                    "chain": chain,
                    "sectors": sectors,
                    "landing": landing,
                    # v2.7.72：透传消息档位（下游 _merge_sector_candidates 据此让传导候选继承触发消息档位）
                    "tier": deep_read[idx].get("tier", "") or "B",
                    # v2.7.99：驱动事件（共振度去重的依据）
                    "event_id": _eid,
                    "event": str(r.get("event", "")).strip()[:40],
                })
        out = out + _pre_hit          # v2.10.84：合并"预计算命中"+"本次 AI 结果"
        if out:
            _cache["ts"] = now
            _cache["data"] = out
            _cache["key"] = key
            logger.info(f"受益链推断: 本次 {len(deep_read)}条 → AI出 {len(out) - len(_pre_hit)}条"
                        f" + 预计算 {len(_pre_hit)}条 = 共 {len(out)}条")
            # v2.7.67 推断记录：边推断边写"受益链"结果（看板左边展示，用户可见）
            try:
                from src.工具.inference_log import append_inference
                rec_lines = []
                for c in out:
                    _sec = "、".join(c.get("sectors") or []) or "(无)"
                    # v2.7.99：带上驱动事件标签，用户可在推断记录里核对"同源合并"是否正确
                    _ev = c.get("event") or ""
                    rec_lines.append(
                        f"🔗 {c.get('title','')[:50]} → {c.get('chain','')[:60]} → 板块:{_sec}"
                        + (f" ｜事件:{_ev}" if _ev else "")
                    )
                if rec_lines:
                    append_inference(f"受益链推断（{len(rec_lines)}条）", rec_lines)
            except Exception:
                pass
        return out
    except Exception as e:
        logger.warning(f"受益链推断异常: {e}（预计算命中 {len(_pre_hit)} 条保留）")
        return _pre_hit
