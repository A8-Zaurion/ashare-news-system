import json, io, sys

base = r"C:\Users\44924\Desktop\hello\短线AI\src\配置\_pre_input"
with io.open(base + r"\00_合法板块名.txt", encoding="utf-8") as f:
    legal = set(x.strip() for x in f.read().replace("\n", "、").split("、") if x.strip())

p = base + r"\05_受益链结果.json"
d = json.load(io.open(p, encoding="utf-8"))
items = d["items"]

print("条目数:", len(items))
print("index集合:", sorted(i["index"] for i in items), "OK" if sorted(i["index"] for i in items) == list(range(9)) else "FAIL")

bad = []
for it in items:
    for s in it["sectors"]:
        if s not in legal:
            bad.append((it["index"], s))
print("越界项:", bad if bad else "无")
print("landing=landing 且 sectors 非空:", [i["index"] for i in items if i["landing"] == "landing" and i["sectors"]])
print("字段齐全:", all(set(["index","title","chain","sectors","landing","event_id","event"]) <= set(i.keys()) for i in items))
print("合法板块总数:", len(legal))
