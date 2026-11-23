"""抓同花顺行业成分股（板块 → 股票 这一栏）。

背景（2026-10-20）
  akshare **已移除** `stock_board_industry_cons_ths`（同花顺官方限流，官方文档明说"不再维护"），
  只剩 `stock_board_industry_name_ths()` 给 90 个行业名 + code，**没有成分股**。
  ⇒ 用 playwright 真开浏览器抓同花顺行业页（`q.10jqka.com.cn/thshy/detail/code/881121/`）。

产出
  `src/配置/ths_components.json`
    { "updated_at": "...", "sectors": { "半导体": {"code":"881121","stocks":[{"code":"688608","name":"恒玄科技"},...]}, ... } }

⚠️ 低频：**每天跑一次**（89 行业 × 平均 5 页 ≈ 20 分钟），断点续传（已抓行业跳过）。
⚠️ 低频 + 防封（左总 2026-10-20 明确四条，**必须遵守**）
  1. **有头模式**（`headless=False`）—— headless 会被同花顺 JS 检出 webdriver 特征，直接弹验证码/空白页
  2. **每板块随机休眠 2~4 秒** —— 连续不停循环 = 触发风控
  3. **页面改版就失效** —— 选择器抓空时要改代码，这不是官方 API
  4. **只负责成分股** —— 行情/K线继续用原稳定源，绝不用 playwright 刷
"""
import json
import os
import random
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(BASE, "src", "配置", "ths_components.json")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
# 每板块之间的休眠（左总"随机 2~4 秒"）
SLEEP_MIN, SLEEP_MAX = 2.0, 4.0
# 翻页之间也别太急
PAGE_WAIT = (1.8, 2.8)


def load_old() -> dict:
    if os.path.exists(OUT):
        try:
            return json.load(open(OUT, encoding="utf-8"))
        except Exception:
            pass
    return {"updated_at": "", "sectors": {}}


def get_industry_list() -> list:
    """同花顺行业清单（name + code）。"""
    import akshare as ak
    df = ak.stock_board_industry_name_ths()
    out = []
    for _, r in df.iterrows():
        nm = str(r.get("name") or "").strip()
        cd = str(r.get("code") or "").strip()
        if nm and cd.isdigit():
            out.append((nm, cd))
    return out


def crawl_one(page, code: str) -> list:
    """抓一个行业的全部成分股（**URL 翻页**，比点按钮可靠）。

    🔴 实测：点 `a.changePage`（"下一页"）只翻了 2 页就停（页面异步刷新抢焦点），
       改用 URL `/thshy/detail/code/{code}/page/{n}/` 逐页抓。
    """
    stocks, seen = [], set()
    for pg_no in range(1, 30):                      # 最多 30 页保护
        url = (f"http://q.10jqka.com.cn/thshy/detail/code/{code}/"
               if pg_no == 1 else
               f"http://q.10jqka.com.cn/thshy/detail/code/{code}/page/{pg_no}/")
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(int(random.uniform(*PAGE_WAIT) * 1000))
        except Exception:
            break

        rows = page.query_selector_all("table tbody tr")
        if not rows:
            break
        added = 0
        for r in rows:
            tds = r.query_selector_all("td")
            if len(tds) < 3:
                continue
            c = tds[1].inner_text().strip()
            n = tds[2].inner_text().strip()
            if len(c) == 6 and c.isdigit() and c not in seen:
                seen.add(c)
                stocks.append({"code": c, "name": n})
                added += 1
        if added == 0:                              # 这一页没有新票 ⇒ 到底了
            break
    return stocks


def main():
    # 🔴 v2.10.124（2026-10-21 左总"我以后手动更新"）：`--force` = 全量重抓 90 个行业。
    #   日常不跑（行业分类极稳定，只受新股/退市影响，且系统有"上市<60 天硬拦"）。
    #   要更新时手动执行：python 工具/抓取_同花顺成分股.py --force
    _force = "--force" in sys.argv
    data = load_old()
    secs = data.setdefault("sectors", {})

    print("拉同花顺行业清单…", flush=True)
    inds = get_industry_list()
    print(f"  {len(inds)} 个行业", flush=True)

    todo = [(nm, cd) for nm, cd in inds
            if _force or not (secs.get(nm) or {}).get("stocks")]
    if _force:
        print("⚠️ --force：全部重抓（忽略已有数据）", flush=True)
    print(f"待抓成分股：{len(todo)} 个行业（每行业 2~10 页，预计 {len(todo)*12/60:.0f} 分钟）",
          flush=True)

    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        # 🔴 headless=False：无头会被同花顺 JS 检出 webdriver 特征 → 弹验证码/空白
        browser = p.chromium.launch(headless=False,
                                    args=["--window-position=-2400,-2400", "--window-size=1280,800"])
        page = browser.new_page(user_agent=UA)
        for i, (nm, cd) in enumerate(todo, 1):
            t0 = time.time()
            try:
                st = crawl_one(page, cd)
            except Exception as e:
                print(f"  [{i}/{len(todo)}] {nm} ❌ {type(e).__name__}", flush=True)
                time.sleep(2)
                continue
            secs[nm] = {"code": cd, "stocks": st}
            print(f"  [{i}/{len(todo)}] {nm}: {len(st)} 只（{time.time()-t0:.0f}s）", flush=True)
            if i % 5 == 0:
                data["updated_at"] = time.strftime("%Y-%m-%d %H:%M")
                json.dump(data, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
            time.sleep(random.uniform(SLEEP_MIN, SLEEP_MAX))
        browser.close()

    data["updated_at"] = time.strftime("%Y-%m-%d %H:%M")
    json.dump(data, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    n_ok = sum(1 for v in secs.values() if v.get("stocks"))
    n_stk = sum(len(v.get("stocks") or []) for v in secs.values())
    print(f"\n完成：{n_ok} 个行业有成分股｜共 {n_stk} 条板块-个股")
    print(f"输出：{OUT}")


if __name__ == "__main__":
    main()
