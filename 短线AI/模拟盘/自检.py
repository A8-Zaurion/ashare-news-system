# -*- coding: utf-8 -*-
"""
模拟盘全面自检（可重复运行）
重点查：① 语法 ② 配置项是否真的被代码引用（今天踩过"配置写了但代码不用"的坑）
        ③ 关键函数存在 ④ 调度任务 ⑤ 端到端跑通 ⑥ 关键文件 ⑦ 文档与代码一致性
不污染真实账户。
"""
import os, re, sys, json, glob, shutil, subprocess, warnings

BASE = r"C:/Users/44924/Desktop/hello/短线AI"
SIM = os.path.join(BASE, "模拟盘")
sys.path.insert(0, SIM)
# v2.9.29：自检里的端到端也是"演戏"（临时账户）→ 不发真实微信通知
os.environ["SIM_NO_PUSH"] = "1"
warnings.filterwarnings("ignore")

PASS, WARN, FAIL = [], [], []
def ok(m):   PASS.append(m)
def wn(m):   WARN.append(m)
def bad(m):  FAIL.append(m)

print("=" * 88)
print("① 语法编译")
print("=" * 88)
pys = sorted(glob.glob(os.path.join(SIM, "*.py")) + glob.glob(os.path.join(BASE, "src", "**", "*.py"), recursive=True))
broken = []
for p in pys:
    r = subprocess.run([sys.executable, "-m", "py_compile", p], capture_output=True)
    if r.returncode != 0:
        broken.append((os.path.relpath(p, BASE), r.stderr.decode("utf-8", "ignore")[-200:]))
if broken:
    for f, e in broken:
        bad(f"编译失败: {f}")
    print(f"  {len(broken)} 个失败")
else:
    ok(f"{len(pys)} 个文件编译通过")
    print(f"  {len(pys)} 个 .py 全部通过")

print()
print("=" * 88)
print("② 配置项 ↔ 代码引用（重点：配置写了但代码没读 = 静默失效）")
print("=" * 88)
cfg_path = os.path.join(SIM, "配置.yaml")
raw = open(cfg_path, encoding="utf-8").read()
keys = []
for line in raw.splitlines():
    # 带 [未生效] 标记的配置项跳过（有意保留、不算死配置）
    if "[未生效]" in line:
        continue
    line = line.split("#")[0].strip()
    if ":" in line and not line.startswith("-") and line:
        keys.append(line.split(":", 1)[0].strip())
# 收集所有 py 源码
src_all = ""
for p in glob.glob(os.path.join(SIM, "*.py")) + glob.glob(os.path.join(BASE, "src", "**", "*.py"), recursive=True):
    try:
        src_all += open(p, encoding="utf-8").read()
    except Exception:
        pass
unused = [k for k in keys if f'"{k}"' not in src_all and f"'{k}'" not in src_all and f"[{k}]" not in src_all and f".get(\"{k}\"" not in src_all and f".get('{k}'" not in src_all]
if unused:
    for k in unused:
        wn(f"配置项「{k}」没有任何代码引用（可能是死配置）")
    print(f"  {len(unused)} 项没被引用：")
    for k in unused:
        print(f"     ⚠️  {k}")
else:
    ok("所有配置项都被代码引用")
    print(f"  {len(keys)} 项全部有引用")

print()
print("=" * 88)
print("③ 关键函数 / 模块存在性")
print("=" * 88)
import 引擎 as eg
import 每日运行 as dr
NEED = ["snapshot", "minute_flow", "get_ticks", "opening_ticks", "get_market_gap",
        "get_today_open", "get_ohlc", "buy", "settle", "mark_to_market",
        "load_state", "save_state", "check_position", "_symbol", "_sanity"]
miss = [n for n in NEED if not hasattr(eg, n)]
if miss:
    for n in miss:
        bad(f"引擎缺少函数 {n}")
    print(f"  缺失: {miss}")
else:
    ok(f"引擎 {len(NEED)} 个关键函数齐备")
    print(f"  {len(NEED)} 个关键函数齐备")
DNEED = ["load_cfg", "today_picks"]
miss2 = [n for n in DNEED if not hasattr(dr, n)]
if miss2:
    for n in miss2:
        bad(f"每日运行缺少 {n}")
else:
    ok("每日运行 2 个关键函数齐备")
    print("  每日运行: load_cfg / today_picks 齐备")

print()
print("=" * 88)
print("④ 配置有效性（值是否合理）")
print("=" * 88)
c = dr.load_cfg()
checks = [
    ("进场方式", lambda v: v in ("盘中", "开盘", "尾盘"), "必须是 盘中/开盘/尾盘"),
    ("持有天数", lambda v: 1 <= v <= 10, "应在 1~10"),
    ("止盈百分比", lambda v: v is None or 1 <= v <= 100, "应在 1~100"),
    ("止损百分比", lambda v: v is None or 1 <= v <= 50, "应在 1~50"),
    ("市值下限", lambda v: v is None or 0 < v < 100000, ""),
    ("市值上限", lambda v: v is None or 0 < v < 100000, ""),
    ("候选上限", lambda v: v is None or 0 <= v <= 200, "0=看板全部；>0 为上限"),
    ("最大同时持仓", lambda v: 1 <= v <= 50, ""),
    ("单票最大仓位比例", lambda v: 0 < v <= 100, ""),
    ("单日最大投入比例", lambda v: 0 < v <= 100, ""),
]
for k, f, hint in checks:
    v = c.get(k)
    try:
        good = f(v)
    except Exception:
        good = False
    if good:
        print(f"  ✅ {k} = {v}")
    else:
        bad(f"配置 {k} = {v} 不合理 {hint}")
        print(f"  ❌ {k} = {v}  {hint}")
if c.get("市值下限") and c.get("市值上限") and c["市值下限"] >= c["市值上限"]:
    bad("市值下限 >= 上限")
    print("  ❌ 市值下限 >= 上限")

print()
print("=" * 88)
print("⑤ 调度任务（周一自动跑）")
print("=" * 88)
try:
    sys.path.insert(0, BASE)
    from src.调度.orchestrator import Orchestrator
    class FS:
        source_id = "t"; source_name = "t"
        poll_interval_trading = 600; poll_interval_after_hours = 1800
    class FR:
        def get_all(self): return [FS()]
    o = Orchestrator(registry=FR())
    o.scheduler.start = lambda *a, **k: None
    try:
        o.start()
    except Exception:
        pass
    jobs = [j for j in o.scheduler.get_jobs() if "sim" in j.id]
    # v2.9.17：买入巡视已从"4 个固定 id"改成按窗口生成的 sim_probe_<小时> ——
    #   不能再硬编码 id（用户改窗口就会变），改成按前缀 + 关键任务校验。
    probes = [j for j in jobs if j.id.startswith("sim_probe_")]
    got = {j.id for j in jobs}
    for j in sorted(jobs, key=lambda x: x.id):
        print(f"  ✅ {j.id:<24} {j.trigger}")
    missing = []
    if not probes:
        missing.append("sim_probe_*（买入巡视）")
    if "sim_settle_1520" not in got:
        missing.append("sim_settle_1520（15:20 结算）")
    if missing:
        bad(f"缺少调度任务: {'、'.join(missing)}")
    else:
        n = sum(int(str(j.trigger).split("minute='")[1].split("'")[0].split("-")[1])
                - int(str(j.trigger).split("minute='")[1].split("'")[0].split("-")[0]) + 1
                for j in probes if "-" in str(j.trigger))
        ok(f"{len(jobs)} 个调度任务齐备（买入巡视 {len(probes)} 组、约 {n} 次/天）")
except Exception as e:
    bad(f"调度加载失败: {type(e).__name__} {e}")
    print(f"  ❌ {e}")

print()
print("=" * 88)
print("⑥ 端到端（临时账户，用完恢复）")
print("=" * 88)
STATE = eg.ACCOUNT_FILE
# v2.9.29：临时备份放【系统 temp 目录】—— 原先放项目里（账户状态.json.selfcheck），
#   一旦删除失败（沙箱/权限/被占用）就会在项目里留垃圾。
import tempfile
bak = os.path.join(tempfile.gettempdir(), "_sim_state_selfcheck.json")
try:
    if os.path.exists(STATE):
        shutil.copy2(STATE, bak)
    st = dict(eg.DEFAULT_STATE)
    st["现金"] = st["总额"] = float(c["初始资金"])
    st["持仓"], st["已平仓"] = [], []
    picks, src = dr.today_picks("2026-09-18", c)
    b = eg.buy(st, c, picks, "2026-09-18", eg.get_ohlc)
    print(f"  信号源={src} 候选={len(picks)} → 买入 {len(b)} 只")
    ok("买入流程跑通")
    # 造一笔持仓再结算
    st["持仓"] = [{"code": "600110", "name": "诺德股份", "tier": "A",
                   "buy_date": "2026-09-16", "buy_price": 12.0, "shares": 6000,
                   "amount": 72000.0, "gap": 1.0}]
    sold = eg.settle(st, c, "2026-09-18", eg.get_ohlc)
    print(f"  结算: 卖出 {len(sold)} 笔" + (f"  {sold[0]['pnl_pct']:+.2f}% ({sold[0]['reason']})" if sold else ""))
    ok("结算流程跑通")
    eg.mark_to_market(st, "2026-09-18", eg.get_ohlc)
    print(f"  估值: 总额 {st['总额']:,.0f}")
    ok("估值流程跑通")
    # 筛选审计
    fs = glob.glob(os.path.join(SIM, "日志", "筛选_*.json"))
    if fs:
        fd = json.load(open(sorted(fs)[-1], encoding="utf-8"))
        print(f"  筛选审计: 推荐 {fd['推荐']} → 买入 {fd['买入']}  明细 {len(fd['明细'])} 条")
        ok("筛选审计生成")
    else:
        wn("筛选审计文件未生成")
finally:
    if os.path.exists(bak):
        shutil.copy2(bak, STATE)
        try:
            os.remove(bak)
        except Exception:
            pass
        s = json.load(open(STATE, encoding="utf-8"))
        print(f"  账户已恢复: {s['初始资金']:,.0f} 元 / 持仓 {len(s['持仓'])}")

print()
print("=" * 88)
print("⑦ 关键文件")
print("=" * 88)
for f in ["引擎.py", "每日运行.py", "看板.py", "配置.yaml", "账户状态.json",
          "回放.py", "端到端演练.py", "自检.py"]:
    p = os.path.join(SIM, f)
    if os.path.exists(p):
        print(f"  ✅ {f}  ({os.path.getsize(p):,} B)")
    else:
        wn(f"缺文件 {f}")
        print(f"  ⚠️  {f} 不存在")
# v2.10.7：桌面入口合并为三合一「总看板.vbs」→ `/all`（内含 /、/news-board、/sim 三标签）。
#   仍校验启动器 VBS：必须存在 + 带 `--app=`（否则会退化成普通浏览器标签页，
#   左总明确要"像本地程序一样"）+ 指向 `/all`。
_vbs = r"C:/Users/44924/Desktop/hello/总看板.vbs"
if os.path.exists(_vbs):
    _raw = open(_vbs, "rb").read().decode("gbk", "ignore")
    if "--app=" in _raw and "/all" in _raw:
        print("  ✅ 总看板.vbs（APP 模式 → /all 三合一）")
    else:
        wn("总看板.vbs 缺 --app= 或 /all")
        print("  ⚠️  总看板.vbs 参数不完整（会变成普通浏览器标签页）")
else:
    wn("缺 总看板.vbs")
    print("  ⚠️  缺 总看板.vbs")

print()
print("=" * 88)
print("自检结论")
print("=" * 88)
print(f"  ✅ 通过 {len(PASS)} 项")
if WARN:
    print(f"  ⚠️  警告 {len(WARN)} 项：")
    for m in WARN:
        print(f"       - {m}")
if FAIL:
    print(f"  ❌ 失败 {len(FAIL)} 项：")
    for m in FAIL:
        print(f"       - {m}")
if not FAIL and not WARN:
    print("  🎉 全绿，可以开跑")
elif not FAIL:
    print("  → 无致命问题，警告项建议看一下")
