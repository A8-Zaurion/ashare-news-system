"""
新闻相关 API 路由。
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from src.存储.database import get_session
from src.存储 import repository as repo
from src.展示.api.schemas import NewsItemOut, NewsListOut
from src.工具.trading_window import resolve_after

router = APIRouter(prefix="/api/v1/news", tags=["news"])


def _read_news_levels() -> dict[str, str]:
    """v2.10.41（2026-10-17 左总"按利好程度排序"）：读今日消息的**利好强度档**。

    来源：`配置/.ai_precomputed.json → news_levels` = `{消息id: "T0|T1|T2|T3"}`
          （WorkBuddy 每日 8:45 预计算产出 —— 判初筛时顺便标档，**零额外 AI 成本**）。
    要求 `date` = 今天；缺失/损坏/旧日期 → 返回空 dict（看板自动回退旧排序，不影响出票）。
    """
    import json
    from datetime import date as _date
    from pathlib import Path
    cfg = Path(__file__).parent.parent.parent.parent / "配置"
    try:
        d = json.loads((cfg / ".ai_precomputed.json").read_text(encoding="utf-8"))
        if d.get("date") != _date.today().isoformat():
            return {}
        lv = d.get("news_levels") or {}
        return {str(k): str(v) for k, v in lv.items()} if isinstance(lv, dict) else {}
    except Exception:
        return {}


def _read_status_sets() -> tuple[bool, set[str], set[str], dict, dict, dict, dict]:
    """v2.10.34：读今日「初筛 / 深筛」消息 id 集合。

    返回 (scan_done, filtered_ids, deep_ids)：
      · 初筛集合 = 配置/.filtered_news.json（ai_news_filter._persist_filtered 落盘）
      · 深筛集合 = 配置/.deep_filtered_news.json（ai_penetration._dump_board_links 落盘，
                    = 推出了受益链板块的消息）
    两份都是「当天」快照，跨天自动失效；文件缺失/损坏一律降级为"无标签"。
    """
    import json
    from datetime import date as _date
    from pathlib import Path

    cfg = Path(__file__).parent.parent.parent.parent / "配置"
    today = _date.today().isoformat()

    def _load(name: str) -> dict | None:
        f = cfg / name
        if not f.exists():
            return None
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            return None
        return d if d.get("date") == today else None

    filt = _load(".filtered_news.json")
    # v2.10.53（2026-10-15 左总"人工深筛"）：深筛集合改为**人工点选**的（看板「入选」按钮写入）。
    # v2.10.54（2026-10-17 左总"取消回退不了"）：改成**显式判断** —— 只要今天的人工入选文件存在，
    #   就**只认它**（哪怕 ids 为空也不再回退旧 AI 深筛结果）；否则会出现"取消了还显示入选深筛"。
    manual = _load(".manual_deep_news.json")
    deep = manual if manual is not None else _load(".deep_filtered_news.json")
    scan_done = filt is not None
    f_ids = {str(i) for i in (filt or {}).get("ids", [])}
    d_ids = {str(i) for i in (deep or {}).get("ids", [])}
    # v2.10.55：初筛重要度分 + 同事件合并数（看板按分排序、显示"另有 N 条同源报道"）
    scores = {str(k): int(v) for k, v in ((filt or {}).get("scores") or {}).items() if str(v).lstrip("-").isdigit()}
    merged = {str(k): len(v or []) for k, v in ((filt or {}).get("merged") or {}).items()}
    # v2.10.57：三档可信度（high/mid/low）
    tiers = {str(k): str(v) for k, v in ((filt or {}).get("tiers") or {}).items()}
    # v2.10.59：AI 读完判为利好后打的板块标签 {id: [板块名…]}
    ai_sec = {str(k): [str(x) for x in (v or []) if str(x).strip()]
              for k, v in ((filt or {}).get("ai_sectors") or {}).items()}
    return scan_done, f_ids, d_ids, scores, merged, tiers, ai_sec


@router.get("", response_model=NewsListOut)
async def list_news(
    source_id: str | None = Query(None, description="数据源: cls/jin10/sina/wallstreetcn"),
    min_importance: int = Query(0, ge=0, le=10, description="最低重要性"),
    hours: int = Query(24, ge=1, le=720, description="最近N小时"),
    limit: int = Query(300, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    filtered: bool = Query(False, description="只看 AI 初筛后的好消息（v2.7.36，消息看板用）"),
    tagged: bool = Query(False, description="v2.10.34：全量返回 + 每条附链路状态标签（进深筛/进初筛/淘汰）"),
    brief: bool = Query(False, description="v2.10.106：**列表瘦身**——不带正文（content 置空），正文按需拉 /news/{id}"),
    session: AsyncSession = Depends(get_session),
):
    """分页查询新闻列表。

    v2.7.36（用户"消息看板只显示初筛以后的消息"）：filtered=True 时只返回
    AI 初筛落盘的 `.filtered_news.json` 中的消息 ID（9:00/9:30 推送跑初筛时写入，
    见 ai_news_filter._persist_filtered）——消息看板不再显示全量，只显示初筛后的好消息；
    本接口自身不触发 AI 初筛（v2.7.35 原则：AI 只在推送时调用）。
    """
    if filtered:
        import json
        from pathlib import Path
        from datetime import date as _date

        f = Path(__file__).parent.parent.parent.parent / "配置" / ".filtered_news.json"
        ids: list[str] = []
        if f.exists():
            try:
                cached = json.loads(f.read_text(encoding="utf-8"))
                if cached.get("date") == _date.today().isoformat():
                    ids = cached.get("ids", [])
            except Exception:
                ids = []
        items = await repo.list_news_by_ids(session, ids) if ids else []
        _out = [NewsItemOut.model_validate(item) for item in items]
        if brief:                       # v2.10.106：列表瘦身，正文不传
            _out = [x.model_copy(update={"content": ""}) for x in _out]
        return NewsListOut(
            total=len(items),
            items=_out,
            page=1,
            page_size=limit,
        )

    # v2.7.90：published_at 存的是【北京时间】(naive)，过滤窗口必须用北京时间基准，
    # 原写法 datetime.now(timezone.utc) 会多放宽 8 小时 → 混进昨天早间的旧消息。
    # v2.9.12：改用【精确窗口起点】——原 "now - timedelta(hours=hours)" 的 hours 是 ceil 取整，
    # 会让消息看板多显示最多 59 分钟的"上一交易日盘中已反应"消息
    # （2026-09-21 用户在消息看板看到 9/18 14:43/14:45 的消息即此）。
    after = resolve_after(hours)
    if tagged:
        # v2.10.34：标签模式 = 盘中看板 → 窗口固定为【隔夜窗口】（上一交易日 15:00 起），
        #   与选股同源。⚠️ 绝不能用 window_start()：它在盘中 10:00 后会缩成"今日 9:30"，
        #   而盘中不抓消息 ⇒ 隔夜消息被整批滤掉、看板直接空掉。
        from src.工具.trading_window import BEIJING_TZ, prev_trading_day
        _now = datetime.now(BEIJING_TZ)
        _today = _now.replace(hour=0, minute=0, second=0, microsecond=0)
        after = (prev_trading_day(_today) + timedelta(minutes=900)).replace(tzinfo=None)
    items = await repo.list_news(
        session,
        source_id=source_id,
        min_importance=min_importance,
        after=after,
        limit=limit,
        offset=offset,
    )
    total = await repo.count_news(session, source_id=source_id, after=after)

    # v2.10.34：全量返回 + 逐条链路状态标签（左总"不再去除被筛掉的消息，改成打标签"）
    # 🔴 v2.10.53（2026-10-16）：**不再依赖前端 tagged 参数** —— 只要今天有初筛快照就带标签。
    #   原因：前端的 `isFilteredMode()` 原本只在 **9:00~15:00** 传 `tagged=1`，而左总 8:50 开机
    #   就要选消息；增量初筛让**盘前也有标签** ⇒ 盘前必须也能拿到 status，
    #   否则页面显示"当前时段没有链路标签（入选初筛/入选深筛 仅在选股跑完后才有标记）"（实测踩到）。
    scan_done, f_ids, d_ids, scores, merged, tiers, ai_sec = _read_status_sets()
    levels = _read_news_levels()      # v2.10.41：消息 → T0/T1/T2/T3（缺失则空，看板回退旧排序）

    out: list[NewsItemOut] = []
    for item in items:
        ni = NewsItemOut.model_validate(item)
        sid = str(item.id)
        if scan_done:
            st = "入选深筛" if sid in d_ids else ("入选初筛" if sid in f_ids else "淘汰")
            ni = ni.model_copy(update={"status": st})
        if sid in scores:
            ni = ni.model_copy(update={"score": scores[sid], "merged_count": merged.get(sid, 0)})
        if sid in tiers:
            ni = ni.model_copy(update={"tier": tiers[sid]})
        if ai_sec.get(sid):
            ni = ni.model_copy(update={"ai_sectors": ai_sec[sid]})
        if levels.get(sid):
            ni = ni.model_copy(update={"news_level": levels[sid]})
        if brief:                       # v2.10.106：列表瘦身——content 占负载 75%，列表页不用，改按需拉
            ni = ni.model_copy(update={"content": ""})
        out.append(ni)

    return NewsListOut(
        total=total,
        items=out,
        page=(offset // limit) + 1,
        page_size=limit,
        scan_done=scan_done,
    )


@router.get("/hot", response_model=NewsListOut)
async def hot_news(
    hours: int = Query(24, ge=1, le=168),
    limit: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
):
    """获取高热度新闻。"""
    items = await repo.get_hot_news(session, hours=hours, limit=limit)
    return NewsListOut(
        total=len(items),
        items=[NewsItemOut.model_validate(item) for item in items],
        page=1,
        page_size=limit,
    )


@router.get("/search", response_model=NewsListOut)
async def search_news(
    q: str = Query(..., min_length=1, description="搜索关键词"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_session),
):
    """全文搜索新闻。"""
    items = await repo.search_news(session, q, limit=limit, offset=offset)
    return NewsListOut(
        total=len(items),
        items=[NewsItemOut.model_validate(item) for item in items],
        page=(offset // limit) + 1,
        page_size=limit,
    )


@router.get("/{news_id}", response_model=NewsItemOut)
async def get_news(
    news_id: UUID,
    session: AsyncSession = Depends(get_session),
):
    """获取单条新闻详情。"""
    from fastapi import HTTPException
    item = await repo.get_news_by_id(session, news_id)
    if item is None:
        raise HTTPException(status_code=404, detail="新闻不存在")
    return NewsItemOut.model_validate(item)
