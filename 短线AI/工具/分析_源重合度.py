# -*- coding: utf-8 -*-
"""消息源重合度分析 —— 判断哪些源冗余、可以删。

口径（对齐 ashare-news-source-vetting）：
  标题归一化 → 字符 3-gram Jaccard（含包含关系修正），阈值 0.55 起，做 0.4~0.75 敏感度
  union-find 把相似标题聚成"事件簇"，每簇记录涉及哪些源
  🔑 关键：把"独家"按内容拆开 —— 只看【A股政策/行业】口径的独家才有价值，
     国际宏观/社会杂闻的"独家"是噪音（sina 独家率高多半是此类）

用法：python 工具/分析_源重合度.py [--days 7] [--thr 0.55] [--sources cls,sina,...]
"""
import argparse
import re
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "src" / "存储" / "ashare_news.db"

_PUNC = re.compile(r"[\s，。、；：？！“”‘’（）《》〈〉【】\[\]()（）\-—…·,.!?:;\"'/\\|]+")


def norm(t):
    return _PUNC.sub("", t or "")


def grams(s):
    if len(s) < 3:
        return {s} if s else set()
    return {s[i:i + 3] for i in range(len(s) - 2)}


def sim_norm(a, b):
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if len(a) >= 8 and len(b) >= 8 and (a in b or b in a):
        return 0.92
    ga, gb = grams(a), grams(b)
    return len(ga & gb) / max(1, len(ga | gb))


# ── 内容分类（对齐 ashare-news-source-vetting）──
POLICY_KW = ["国务院", "发改委", "工信部", "财政部", "央行", "人民银行", "证监会", "金融监管",
             "能源局", "商务部", "科技部", "农业农村部", "住建部", "交通运输部", "生态环境部",
             "市场监管总局", "税务总局", "海关总署", "统计局", "外汇局", "国资委", "网信办", "数据局",
             "政治局", "国常会", "常务会议", "全会", "两会", "规划", "纲要", "方案", "意见",
             "通知", "条例", "办法", "规定", "决定", "批复", "试点", "示范区", "专项", "政策",
             "印发", "出台", "部署", "发布", "征求意见", "医保局", "药监局"]
INDUSTRY_KW = ["订单", "中标", "合同", "涨价", "提价", "产能", "扩产", "投产", "量产", "突破",
               "收购", "并购", "重组", "首发", "开工", "签署", "专利", "芯片", "机器人", "固态电池",
               "光伏", "储能", "风电", "氢能", "锂电", "半导体", "算力", "大模型", "创新药",
               "军工", "船舶", "低空", "核电", "特高压", "商品房", "预售", "现房",
               "业绩预增", "净利润预", "涨停", "中标金额", "签约", "供货"]
INTL_KW = ["美联储", "英国央行", "欧洲央行", "欧央行", "日本央行", "日本首相", "欧盟",
           "美国", "土耳其", "法国", "德国", "印度", "俄罗斯", "韩国", "巴西", "印尼",
           "泰国", "沙特", "麦加", "波音", "本田", "埃森哲", "高盛", "摩根", "瑞银",
           "穆迪", "美银", "美股", "海外", "外围", "美元", "欧元", "日元", "英镑",
           "原油", "黄金", "OPEC", "IMF", "WTO", "英国", "德国央行", "以色列", "伊朗",
           "乌克兰", "加沙", "内塔尼亚胡", "特朗普", "白宫", "北约", "朝鲜", "越南"]
CN_KW = ["A股", "沪指", "深指", "深成", "创业板", "科创板", "北交所", "两市", "沪深",
         "中国", "我国", "国家", "央行", "人民银行", "发改委", "工信部", "财政部",
         "证监会", "国资委", "国务院", "国常会", "政治局", "商务部", "住建部",
         "交通运输部", "科技部", "农业农村部", "生态环境部", "市场监管总局",
         "税务总局", "海关总署", "统计局", "外汇局", "能源局", "网信办", "数据局",
         "上海", "深圳", "北京", "天津", "重庆", "广东", "浙江", "江苏", "山东",
         "四川", "湖北", "湖南", "河南", "河北", "福建", "安徽", "江西", "陕西",
         "云南", "贵州", "广西", "海南", "辽宁", "吉林", "黑龙江", "山西", "甘肃",
         "青海", "宁夏", "新疆", "西藏", "内蒙古", "多地", "全国"]


def classify(title):
    """把消息粗分为：A股政策/行业 | 国际宏观 | 其他。"""
    if not (any(k in title for k in POLICY_KW) or any(k in title for k in INDUSTRY_KW)):
        return "其他"
    head = title[:22]
    if any(k in head for k in INTL_KW):
        return "国际宏观"
    if any(k in head for k in CN_KW):
        return "A股政策/行业"
    return "国际宏观" if any(k in title for k in INTL_KW) else "A股政策/行业"


class DSU:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--thr", type=float, default=0.55)
    ap.add_argument("--sources", default="")
    ap.add_argument("--examples", type=int, default=6)
    a = ap.parse_args()

    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    if a.sources:
        srcs = [s.strip() for s in a.sources.split(",") if s.strip()]
    else:
        srcs = [r[0] for r in cur.execute(
            "SELECT source_id, COUNT(*) c FROM news_items "
            "WHERE published_at >= datetime('now', ?) "
            "GROUP BY source_id HAVING c >= 20 ORDER BY c DESC",
            (f"-{a.days} days",))]

    rows = []
    for s in srcs:
        for r in cur.execute(
            "SELECT source_id, published_at, title FROM news_items "
            "WHERE source_id=? AND published_at >= datetime('now', ?) "
            "AND title IS NOT NULL AND length(title) >= 6",
            (s, f"-{a.days} days")):
            rows.append((r[0], str(r[1])[:19], r[2]))
    n = len(rows)
    print(f"样本窗口：近 {a.days} 天 | 源 {len(srcs)} 个 | 总条数 {n} | 阈值 {a.thr}\n")
    if n == 0:
        return

    titles = [norm(r[2]) for r in rows]
    idx = defaultdict(list)
    for i, s in enumerate(titles):
        for g in grams(s):
            idx[g].append(i)

    dsu = DSU(n)
    for i, s in enumerate(titles):
        cand = set()
        for g in grams(s):
            cand.update(idx.get(g, ()))
        for j in cand:
            if j <= i:
                continue
            if sim_norm(s, titles[j]) >= a.thr:
                dsu.union(i, j)

    clusters = defaultdict(list)
    for i in range(n):
        clusters[dsu.find(i)].append(i)

    cl_sources = {}
    cl_cat = {}
    cl_rep = {}
    for root, members in clusters.items():
        cl_sources[root] = {rows[i][0] for i in members}
        # 代表标题 = 最长的一条
        rep_i = max(members, key=lambda i: len(rows[i][2]))
        cl_rep[root] = rows[rep_i][2]
        cl_cat[root] = classify(cl_rep[root])

    src_clusters = defaultdict(set)
    for root, members in clusters.items():
        for i in members:
            src_clusters[rows[i][0]].add(root)

    # ── 一、样本量与事件簇结构 ──
    print("=" * 84)
    print("一、样本量与事件簇结构")
    print("=" * 84)
    print(f"{'源':<14}{'条数':>7}{'事件簇':>8}{'独家率':>8}"
          f"{'  独家构成: A股/国际/其他':>26}")
    for s in srcs:
        cs = src_clusters[s]
        uniq = [r for r in cs if len(cl_sources[r]) == 1]
        cat = defaultdict(int)
        for r in uniq:
            cat[cl_cat[r]] += 1
        print(f"{s:<14}{sum(1 for x in rows if x[0]==s):>7}{len(cs):>8}"
              f"{len(uniq)/max(1,len(cs))*100:>7.1f}%"
              f"{cat['A股政策/行业']:>14}{cat['国际宏观']:>7}{cat['其他']:>7}")
    print(f"\n事件簇合计 {len(clusters)}")

    # ── 二、两两重合度矩阵 ──
    print()
    print("=" * 84)
    print("二、两两重合度矩阵（行源事件里有多少被列源覆盖；行=被覆盖，全体口径）")
    print("=" * 84)
    print(f"{'':<14}" + "".join(f"{s[:6]:>8}" for s in srcs))
    for s in srcs:
        cs = src_clusters[s]
        line = f"{s:<14}"
        for t in srcs:
            if t == s:
                line += f"{'—':>8}"
            else:
                cov = sum(1 for r in cs if t in cl_sources[r])
                line += f"{cov/max(1,len(cs))*100:>7.1f}%"
        print(line)

    # ── 三、【A股政策/行业】口径 ──
    ash_roots = {r for r in clusters if cl_cat[r] == "A股政策/行业"}
    print()
    print("=" * 84)
    print(f"三、【A股政策/行业】口径（事件簇 {len(ash_roots)} 个）—— 这才是选股真正吃的料")
    print("=" * 84)
    print(f"{'源':<14}{'该类条数':>9}{'该类事件簇':>10}{'该类独家':>9}{'独家率':>9}")
    for s in srcs:
        cs = src_clusters[s] & ash_roots
        uniq = [r for r in cs if len(cl_sources[r]) == 1]
        tot = sum(1 for x in rows if x[0] == s and classify(x[2]) == "A股政策/行业")
        print(f"{s:<14}{tot:>9}{len(cs):>10}{len(uniq):>9}{len(uniq)/max(1,len(cs))*100:>8.1f}%")

    print()
    print(f"【A股政策/行业】两两重合度（行=被覆盖）：")
    print(f"{'':<14}" + "".join(f"{s[:6]:>8}" for s in srcs))
    for s in srcs:
        cs = src_clusters[s] & ash_roots
        line = f"{s:<14}"
        for t in srcs:
            if t == s:
                line += f"{'—':>8}"
            else:
                cov = sum(1 for r in cs if t in cl_sources[r])
                line += f"{cov/max(1,len(cs))*100:>7.1f}%"
        print(line)

    # ── 四、删除模拟 ──
    print()
    print("=" * 84)
    print("四、删除模拟：删掉该源后，全体事件覆盖损失")
    print("=" * 84)
    print(f"{'源':<14}{'独家(全体)':>11}{'独家(A股)':>10}{'A股独家示例':>10}")
    for s in srcs:
        cs = src_clusters[s]
        uniq_all = [r for r in cs if len(cl_sources[r]) == 1]
        uniq_ash = [r for r in uniq_all if cl_cat[r] == "A股政策/行业"]
        print(f"{s:<14}{len(uniq_all):>11}{len(uniq_ash):>10}")
        for r in uniq_ash[:a.examples]:
            print(f"      · {cl_rep[r][:70]}")

    # ── 五、时效 ──
    multi = [r for r, ss in cl_sources.items() if len(ss) > 1]
    print()
    print("=" * 84)
    print("五、时效：多源事件中，各源\"最先报\"的比例（越高=越快）")
    print("=" * 84)
    first_cnt = defaultdict(int)
    appear_cnt = defaultdict(int)
    for r in multi:
        times = {}
        for i in clusters[r]:
            s, t = rows[i][0], rows[i][1]
            if s not in times or t < times[s]:
                times[s] = t
        for s in times:
            appear_cnt[s] += 1
        e = min(times.values())
        for s, t in times.items():
            if t == e:
                first_cnt[s] += 1
    print(f"{'源':<14}{'参与多源事件':>13}{'其中最先报':>11}{'率先率':>9}")
    for s in srcs:
        ac = appear_cnt[s]
        print(f"{s:<14}{ac:>13}{first_cnt[s]:>11}{first_cnt[s]/max(1,ac)*100:>8.1f}%")


if __name__ == "__main__":
    sys.exit(main())
