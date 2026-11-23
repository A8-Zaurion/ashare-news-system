# -*- coding: utf-8 -*-
"""新源重合度 —— 离线抓新源最新消息，看老源池(商用5源)有没有覆盖。

口径：
  老源池 = 库内近 N 天 cls/sina/eastmoney/ths/wallstreetcn 的标题
  新源   = registry 里已注册但库内无数据（或数据少）的源，现场抓首屏
  对每个新源每条：在老源池里找 3-gram 相似（thr 0.55）→ 命中=被覆盖
  输出：各新源被抓数 / 被老源覆盖数 / 新独家数 + 独家示例（按内容分类）

用法：python 工具/分析_新源重合度.py [--days 5] [--thr 0.55]
"""
import argparse
import asyncio
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
DB = ROOT / "src" / "存储" / "ashare_news.db"

OLD = ["cls", "sina", "eastmoney", "ths", "wallstreetcn"]

# 新源（动态：source_ids 里除旧商用 5 源 + 金十外的全部权威源）
from src.工具.source_ids import NEWS_SOURCE_IDS as _ALL_IDS  # noqa: E402
_SKIP = set(OLD) | {"jin10"}
NEW_QUICK = [s for s in _ALL_IDS if s not in _SKIP]
NEW_GOV: list[str] = []

_PUNC = re.compile(r"[\s，。、；：？！“”‘’（）《》〈〉【】\[\]()（）\-—…·,.!?:;\"'/\\|]+")


def norm(t):
    return _PUNC.sub("", t or "")


def grams(s):
    return {s[i:i + 3] for i in range(len(s) - 2)} if len(s) >= 3 else ({s} if s else set())


def sim_norm(a, b):
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if len(a) >= 8 and len(b) >= 8 and (a in b or b in a):
        return 0.92
    ga, gb = grams(a), grams(b)
    return len(ga & gb) / max(1, len(ga | gb))


class Pool:
    def __init__(self, titles):
        self.norm = [norm(t) for t in titles]
        self.idx = defaultdict(set)
        for i, s in enumerate(self.norm):
            for g in grams(s):
                self.idx[g].add(i)

    def hit(self, title, thr):
        s = norm(title)
        cand = set()
        for g in grams(s):
            cand |= self.idx.get(g, set())
        return any(sim_norm(s, self.norm[i]) >= thr for i in cand)


POLICY_KW = ["国务院", "发改委", "工信部", "财政部", "央行", "人民银行", "证监会", "金融监管",
             "能源局", "商务部", "科技部", "农业农村部", "住建部", "交通运输部", "医保局",
             "市场监管总局", "税务总局", "海关总署", "统计局", "外汇局", "国资委", "规划", "纲要",
             "方案", "意见", "通知", "条例", "办法", "规定", "印发", "出台", "部署", "政策"]
INDUSTRY_KW = ["订单", "中标", "合同", "涨价", "提价", "产能", "扩产", "投产", "量产", "突破",
               "收购", "并购", "重组", "首发", "开工", "签署", "专利", "芯片", "机器人", "电池",
               "光伏", "储能", "风电", "氢能", "锂电", "半导体", "算力", "大模型", "创新药",
               "军工", "船舶", "低空", "核电", "特高压", "商品房", "业绩预增", "净利润预", "中标",
               "碳酸锂", "铜", "铝", "镍", "稀土", "煤", "钢", "生猪", "期货", "价格"]
CN_KW = ["A股", "沪指", "深指", "创业板", "科创板", "两市", "沪深", "中国", "我国", "国家",
         "央行", "发改委", "工信部", "财政部", "证监会", "国资委", "国务院", "商务部", "统计局"]
INTL_KW = ["美联储", "欧央行", "日本央行", "欧盟", "美国", "法国", "德国", "印度", "俄罗斯",
           "韩国", "巴西", "美元", "欧元", "日元", "原油", "黄金", "OPEC", "IMF", "特朗普", "英国"]


def classify(title):
    if not (any(k in title for k in POLICY_KW) or any(k in title for k in INDUSTRY_KW)):
        return "其他"
    head = title[:22]
    if any(k in head for k in INTL_KW):
        return "国际宏观"
    if any(k in head for k in CN_KW):
        return "A股政策/行业"
    return "国际宏观" if any(k in title for k in INTL_KW) else "A股政策/行业"


def load_old(days):
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    out = []
    for s in OLD:
        for (t,) in con.execute(
            "SELECT title FROM news_items WHERE source_id=? AND published_at>=datetime('now',?) "
            "AND title IS NOT NULL AND length(title)>=6", (s, f"-{days} days")):
            out.append(t)
    con.close()
    return out


_REG = None


def _registry():
    global _REG
    if _REG is None:
        from src.采集.scrapers.registry import ScraperRegistry
        _REG = ScraperRegistry()
        _REG.create_all()
    return _REG


async def fetch(src_id, cutoff):
    sc = _registry().get(src_id)
    if sc is None:
        return []
    items = await sc.run()
    out = []
    for it in items:
        t = (it.title or "").strip()
        if len(t) < 6:
            continue
        # 🔴 只保留落在"老源窗口内"的条目 —— 否则旧政策会伪装成"独家"
        pub = it.published_at
        if pub is None:
            continue
        if pub.tzinfo is not None:
            pub = pub.replace(tzinfo=None)
        if pub < cutoff:
            continue
        ts = pub.strftime("%m-%d %H:%M")
        out.append((t, ts))
    return out


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=5)
    ap.add_argument("--thrs", default="0.40,0.55,0.70")
    a = ap.parse_args()
    thrs = [float(x) for x in a.thrs.split(",")]

    old = load_old(a.days)
    print(f"老源池（商用5源，近{a.days}天）：{len(old)} 条")
    print(f"⚠️ 新源只统计 published_at 落在近{a.days}天窗口内的条目（否则旧政策会伪装成独家）")
    print(f"⚠️ 只抓一次，多阈值复用；阈值敏感度：{thrs}\n")
    pool = Pool(old)
    cutoff = datetime.now() - timedelta(days=a.days)

    targets = [(s, "快讯") for s in NEW_QUICK] + [(s, "官方") for s in NEW_GOV]
    fetched = {}
    for sid, kind in targets:
        try:
            fetched[sid] = await fetch(sid, cutoff)
        except Exception as e:
            print(f"[{sid}] 抓取失败 {type(e).__name__} {e}")
            fetched[sid] = None

    # 各阈值下的覆盖计数：sid -> {thr: (窗口内, 覆盖, 独家, 独家A股)}
    stat = {}
    for sid, kind in targets:
        items = fetched.get(sid)
        if not items:
            stat[sid] = None
            continue
        d = {}
        for thr in thrs:
            cover = sum(1 for t, _ in items if pool.hit(t, thr))
            uniq = [(t, ts) for t, ts in items if not pool.hit(t, thr)]
            ash = [t for t, _ in uniq if classify(t) == "A股政策/行业"]
            d[thr] = (len(items), cover, len(uniq), len(ash), uniq)
        stat[sid] = d

    for thr in thrs:
        print("=" * 90)
        print(f"阈值 {thr}：新源 vs 老源池 重合度")
        print("=" * 90)
        print(f"{'新源':<10}{'类':<5}{'窗口内':>7}{'被覆盖':>7}{'新独家':>8}{'独家%A股':>10}")
        for sid, kind in targets:
            st = stat.get(sid)
            if not st:
                print(f"{sid:<10}{kind:<5}{0:>7}")
                continue
            n, cov, uq, ash, _ = st[thr]
            print(f"{sid:<10}{kind:<5}{n:>7}{cov:>7}{uq:>8}{ash:>10}")
        print()

    # 示例用中间阈值
    ex_thr = thrs[len(thrs) // 2]
    print("=" * 90)
    print(f"新独家示例（阈值 {ex_thr}，每源前 5 条）")
    print("=" * 90)
    for sid, kind in targets:
        st = stat.get(sid)
        if not st:
            continue
        _, _, _, _, uniq = st[ex_thr]
        if not uniq:
            continue
        print(f"\n【{sid}】新独家 {len(uniq)} 条：")
        for t, ts in uniq[:5]:
            print(f"  {ts} [{classify(t)[:4]}] {t[:66]}")


if __name__ == "__main__":
    asyncio.run(main())
