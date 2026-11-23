"""抓同花顺**行业板块分时**（给看板板块条画迷你走势）。

接口（同花顺，免 key）：
  http://d.10jqka.com.cn/v6/time/bk_{code}/last.js
  返回 {"bk_881121":{"name":"半导体","pre":13537.185,"data":"0930,13495.544,...;0931,..."}}
  data 每段：时间,价格,成交量,均价,成交额

产出：`src/配置/ths_sparks.json`
  {"updated_at":"...","sparks":{"半导体":[13495.5,13474.1,...], ...}}

⚠️ 频率：**每 5 分钟一次**（90 个板块 × 0.3 秒 ≈ 30 秒跑完）。
   盘后（15:00 后）只跑一次即可（分时已定型）。
"""
import json
import os
import re
import time
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(BASE, "src", "配置", "ths_sparks.json")
COMP = os.path.join(BASE, "src", "配置", "ths_components.json")
HDR = {"User-Agent": "Mozilla/5.0", "Referer": "http://q.10jqka.com.cn/"}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch_one(code: str, points: int = 24) -> list:
    """抓一个板块的分时价格序列（降采样到 points 个点）。"""
    url = f"http://d.10jqka.com.cn/v6/time/bk_{code}/last.js"
    req = urllib.request.Request(url, headers=HDR)
    txt = OPENER.open(req, timeout=10).read().decode("gbk", "ignore")
    m = re.search(r"\((.*)\)\s*;?\s*$", txt, re.S)
    if not m:
        return []
    d = json.loads(m.group(1)).get(f"bk_{code}") or {}
    raw = (d.get("data") or "").split(";")
    prices = []
    for seg in raw:
        p = seg.split(",")
        if len(p) >= 2:
            try:
                prices.append(float(p[1]))
            except ValueError:
                continue
    if not prices:
        return []
    # 降采样（前端只画几十个点，全发浪费带宽）
    if len(prices) > points:
        step = len(prices) / points
        prices = [prices[min(len(prices) - 1, int(i * step))] for i in range(points)]
    return [round(x, 2) for x in prices]


def main():
    comp = json.load(open(COMP, encoding="utf-8")).get("sectors") or {}
    if not comp:
        print("❌ ths_components.json 为空，先跑 抓取_同花顺成分股.py")
        return

    sparks, ok, fail = {}, 0, 0
    t0 = time.time()
    for i, (name, v) in enumerate(comp.items(), 1):
        code = str(v.get("code") or "").strip()
        if not code.isdigit():
            continue
        try:
            s = fetch_one(code)
            if s:
                sparks[name] = s
                ok += 1
            else:
                fail += 1
        except Exception:
            fail += 1
        time.sleep(0.3)

    json.dump({"updated_at": time.strftime("%Y-%m-%d %H:%M"), "sparks": sparks},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"完成：成功 {ok} 个｜失败 {fail} 个｜耗时 {time.time()-t0:.0f}s")
    print(f"输出：{OUT}")


if __name__ == "__main__":
    main()
