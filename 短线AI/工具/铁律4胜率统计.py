# -*- coding: utf-8 -*-
"""铁律4: 胜率统计 + 无重复/无price=0检查。"""
import json

pf = r"C:\Users\44924\Desktop\hello\短线AI\src\配置\自动生成的历史战绩（只读）\performance.json"
with open(pf, encoding="utf-8") as f:
    recs = json.load(f)

print(f"TOTAL: {len(recs)}")

seen = {}
dups = []
for r in recs:
    k = (str(r.get("code", "")), str(r.get("date", "")))
    if k in seen:
        dups.append(k)
    seen[k] = True
print(f"DUP: {len(dups)} {dups[:5]}")

wins = sum(1 for r in recs if r.get("result") == "win")
losses = sum(1 for r in recs if r.get("result") == "loss")
flats = sum(1 for r in recs if r.get("result") in ("flat", "draw", "even"))
nores = [r for r in recs if r.get("result") not in ("win", "loss", "flat", "draw", "even")]
print(f"WIN={wins} LOSS={losses} FLAT={flats} NO_RESULT={len(nores)}")
if wins + losses + flats:
    print(f"RATE={wins}/{wins + losses + flats} = {wins / (wins + losses + flats) * 100:.1f}%")
else:
    print("NO_SETTLED")

z = [r for r in recs if (r.get("price") or 0) == 0]
print(f"PRICE_ZERO={len(z)}")
for r in z:
    print(f"  {r.get('date')} {r.get('code')} {r.get('name')} tier={r.get('tier')} src={r.get('source')} r={r.get('result')}")
