# -*- coding: utf-8 -*-
"""
虚拟账户 + 撮合引擎
纯模拟，不接券商、不下真实订单。
"""
import json, os, re, time, urllib.request, urllib.parse, datetime
from typing import Optional

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ACCOUNT_FILE = os.path.join(BASE, "模拟盘", "账户状态.json")
LOG_DIR = os.path.join(BASE, "模拟盘", "日志")
OHLC_CACHE = os.path.join(BASE, "模拟盘", ".ohlc_cache")
TRADES_FILE = os.path.join(BASE, "模拟盘", "成交记录.json")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
_LIMIT = 0.15   # 请求间隔，防止被限流


def _log(msg: str):
    os.makedirs(LOG_DIR, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    safe = (msg.replace("\u26a0\ufe0f", "[!]").replace("\U0001f534", "[X]")
               .replace("\u2705", "[OK]").replace("\U0001f680", ">>"))
    line = f"[{ts}] {safe}"
    try:
        print(line, flush=True)
    except UnicodeEncodeError:      # Windows GBK 控制台
        print(line.encode("gbk", "replace").decode("gbk"), flush=True)
    with open(os.path.join(LOG_DIR, "simulation.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


# ══════════════════════════════════════════════════════════════
# 行情：腾讯前复权日线
# ══════════════════════════════════════════════════════════════
def _symbol(code: str) -> str:
    # 已带交易所前缀就直接用 —— 否则 "sh600110" 会被拼成 "szsh600110"，
    # 取数静默失败（只报一句 K线获取失败，很容易被忽略）。
    if code[:2].lower() in ("sh", "sz"):
        return code.lower()
    if code.startswith(("60", "68", "9")):
        return "sh" + code
    if code.startswith(("00", "30", "2")):
        return "sz" + code
    return "sh" + code if code[0] in "56" else "sz" + code


def _sanity(rows: list) -> bool:
    """
    校验 [date, open, high, low, close] 是否自洽。
    铁律：绝不静默失败 —— 列错位（如高低价互换）必须被抓出来，否则止盈止损全部失效。
    """
    if not rows or len(rows[0]) < 5:
        return False
    bad = 0
    n = 0
    for r in rows:
        try:
            o, h, l, c = float(r[1]), float(r[2]), float(r[3]), float(r[4])
        except (TypeError, ValueError, IndexError):
            return False
        if o <= 0 or c <= 0:
            continue
        n += 1
        if not (h >= max(o, c) - 1e-6 and l <= min(o, c) + 1e-6):
            bad += 1
    return n > 0 and bad / n < 0.02


def _convert_legacy(rows: list) -> list:
    """老缓存格式 [date, open, close, high, low] → 标准 [date, open, high, low, close]"""
    return [[r[0], r[1], r[3], r[4], r[2]] for r in rows if len(r) >= 5]


def _parse_snapshot(raw: str) -> dict:
    """把腾讯 q= 返回的一条（`v_sh600000="1~浦发银行~600000~9.48~..."`）解析成盘口指标。

    字段位置已实测确认（腾讯 88 字段）：
      3现价 4昨收 5今开 32涨跌幅 33最高 34最低 38换手率 43振幅 49量比 50委差 51均价 44流通市值
      7外盘 8内盘
    字段不足 → 返回 {}（调用方按"无指标"处理，不得因此崩溃）。
    """
    f = raw.split("~")
    if len(f) < 52:
        return {}

    def g(i):
        try:
            return float(f[i]) if f[i] not in ("", "-") else None
        except ValueError:
            return None

    d = {"现价": g(3), "昨收": g(4), "今开": g(5), "涨跌幅": g(32),
         "最高": g(33), "最低": g(34), "换手率": g(38),
         "振幅": g(43), "量比": g(49), "委差": g(50), "均价": g(51),
         "流通市值": g(44),        # 亿元
         # 外盘=主动买 / 内盘=主动卖 —— 当作"当日资金流"的代理（比东财资金流稳定）
         "外盘": g(7), "内盘": g(8)}
    # 主动性：外盘占比 >50% 说明主动买盘占优（资金净流入）
    if d["外盘"] and d["内盘"]:
        tot = d["外盘"] + d["内盘"]
        d["外盘占比"] = round(d["外盘"] / tot * 100, 2) if tot else None
        d["主动差"] = round(d["外盘占比"] - 50, 2)   # 正=买盘占优
    return d


def snapshot_many(codes: list, chunk: int = 50) -> dict:
    """v2.9.56：**批量**取实时盘口（腾讯 `q=` 支持逗号拼多个代码，实测 50 只一次 0.2 秒）。

    为什么加它：左总"模拟看盘应该把票都看一遍，再按自己的关卡卡" →
    候选从"前 5 只"放开到**看板全部**（新设置下 3~68 只/天）。若逐只取盘口，
    9:31~10:30 每分钟最坏要发 60+ 次请求；**批量后每分钟只发 1~2 次**，
    比放开之前（5 只 = 5 次/分钟）**还少**。

    返回 {6位代码: 指标 dict}；取不到的代码**不在返回里**（调用方按"无指标"处理）。
    """
    out: dict = {}
    if not codes:
        return out
    syms = [(c, c if str(c).startswith(("sh", "sz")) else _symbol(c)) for c in codes]
    for i in range(0, len(syms), chunk):
        part = syms[i:i + chunk]
        try:
            url = "https://qt.gtimg.cn/q=" + ",".join(s for _, s in part)
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            raw = urllib.request.urlopen(req, timeout=10).read().decode("gbk", "ignore")
        except Exception as e:
            _log(f"[!] 批量盘口失败({len(part)}只): {type(e).__name__} {e}")
            continue
        for line in raw.split(";"):
            line = line.strip()
            if "~" not in line:
                continue
            d = _parse_snapshot(line)
            if not d:
                continue
            f = line.split("~")
            code6 = f[2][-6:] if len(f) > 2 and f[2] else ""
            if code6:
                out[code6] = d
    return out


def snapshot(code: str) -> dict:
    """
    实时快照 → 盘口指标（9:31 买入时做"像人一样"的判断用）。
    取不到返回 {} —— 调用方按"无指标"处理，不能因此崩溃。
    （单只版；buy() 现在走 `snapshot_many` 批量版，本函数保留给单点排查/兼容调用。）
    """
    sym = code if code.startswith(("sh", "sz")) else _symbol(code)
    try:
        url = f"https://qt.gtimg.cn/q={sym}"
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        raw = urllib.request.urlopen(req, timeout=10).read().decode("gbk", "ignore")
        return _parse_snapshot(raw)
    except Exception as e:
        # 绝不静默：盘口取不到必须留痕（曾因 except 吞错导致误判"接口没问题"）
        _log(f"[!] {code} 盘口快照失败: {type(e).__name__} {e}")
        return {}


def get_ticks(code: str, page: int = 0):
    """
    逐笔成交明细（秒级）—— 腾讯，免费数据的最细粒度。
    A股 Level-1 快照频率是 3 秒 → 这就是"精确到每秒"的实际极限
    （真正的每一笔成交需 Level-2 付费数据）。
    格式：序号/时间/价格/涨跌/量(手)/额(元)/方向(B买 S卖 M中性)
    🔑 p=0 从 09:25:03（集合竞价）开始；一天约可翻 60 页（覆盖 09:25~14:33）
    ⚠️ 只能拿【当天】—— 日期参数无效，所以历史无法回测
    """
    sym = code if code.startswith(("sh", "sz")) else _symbol(code)
    try:
        req = urllib.request.Request(
            f"https://stock.gtimg.cn/data/index.php?appn=detail&action=data&c={sym}&p={page}",
            headers={"User-Agent": UA})
        s = urllib.request.urlopen(req, timeout=15).read().decode("gbk", "ignore")
    except Exception as e:
        _log(f"[!] {code} 逐笔获取失败: {type(e).__name__}")
        return []
    m = re.search(r'\[(\d+),"([^"]*)"', s)
    if not m:
        return []
    out = []
    for seg in m.group(2).split("|"):
        q = seg.split("/")
        if len(q) >= 7:
            try:
                out.append({"no": int(q[0]), "t": q[1], "px": float(q[2]),
                            "vol": int(q[4]), "amt": float(q[5]), "dir": q[6]})
            except ValueError:
                continue
    return out


def _sec(t):
    h, m, s = t.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


def opening_ticks(code: str, secs: int = 60):
    """
    开盘后头 N 秒的逐笔 —— 用来判"该抢还是该等"（v2.8.7）。
    实测依据（600110 / 9-18）：集合竞价 12.20，而 09:30:00 第一笔直接 12.27(+0.57%)，
    随后一路杀到 12.14 → 印证"9:30 无脑抢是最差的"。
    """
    tk = get_ticks(code, 0)
    if not tk:
        return {}
    auc = next((x for x in tk if x["t"] < "09:30:00"), None)
    after = [x for x in tk if x["t"] >= "09:30:00"]
    if len(after) < 2:
        return {}
    first = after[0]
    limit = _sec(first["t"]) + secs
    seg = [x for x in after if _sec(x["t"]) <= limit]
    if len(seg) < 2:
        return {}
    px0, pxN = seg[0]["px"], seg[-1]["px"]
    buy = sum(x["amt"] for x in seg if x["dir"] == "B")
    sel = sum(x["amt"] for x in seg if x["dir"] == "S")
    tot = buy + sel
    return {"集合竞价": auc["px"] if auc else None,
            "首笔": px0, "首笔时间": first["t"], f"{secs}秒后": pxN,
            f"{secs}秒涨跌%": round((pxN / px0 - 1) * 100, 3),
            "主动买占比": round(buy / tot * 100, 1) if tot else None,
            "已成交万": round(sum(x["amt"] for x in seg) / 1e4, 1)}


def minute_flow(code: str, last_n: int = None):
    """
    开盘后【逐分钟】资金净额 —— 左总说的"分时图上的暗盘资金"。
    口径：价格相对上一分钟上涨 → 该分钟成交额算流入；下跌 → 算流出。
    🔴 腾讯分时接口第3/4列是【累计】成交量/成交额，必须做差分才是每分钟量
       （不差分会把全天额反复累加，曾算出 130 亿而该股全天仅 21 亿）。
    last_n: 只统计最后 N 分钟（看"此刻资金进得多不多"）；None = 开盘至今全程。
    返回 {"净额万","占成交额%","分钟数"[,"最后N分钟净额万"]} 或 {}（取不到）
    """
    sym = code if code.startswith(("sh", "sz")) else _symbol(code)
    raw = None
    for a in range(4):
        try:
            req = urllib.request.Request(
                f"https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={sym}",
                headers={"User-Agent": UA})
            j = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
            raw = (j.get("data") or {}).get(sym, {}).get("data", {}).get("data", [])
            if raw:
                break
        except Exception as e:
            if a == 3:
                _log(f"[!] {code} 分时数据获取失败（按无数据跳过）: {type(e).__name__}")
            time.sleep(1.2 * (a + 1))
    if not raw:
        return {}
    pts, prev_amt = [], 0.0
    for r in raw:
        p = r.split()
        if len(p) >= 4:
            # 排除 15:00 之后的盘后固定价交易时段（价格不动，会把"最近N分钟"算成 0）
            if p[0] > "1500":
                continue
            try:
                cur = float(p[3])
                pts.append((float(p[1]), cur - prev_amt))
                prev_amt = cur
            except ValueError:
                continue
    if len(pts) < 2:
        return {}
    total = sum(max(0.0, a) for _, a in pts)          # 当日已成交额
    cum, flows, prev_px = 0.0, [], None
    for px, d_amt in pts:
        if prev_px is not None:
            if px > prev_px:
                cum += d_amt
                flows.append(d_amt)
            elif px < prev_px:
                cum -= d_amt
                flows.append(-d_amt)
            else:
                flows.append(0.0)
        prev_px = px
    out = {"净额万": round(cum / 1e4, 1), "分钟数": len(pts),
           "占成交额%": round(cum / total * 100, 2) if total else None}
    if last_n and len(flows) >= last_n:
        out[f"最后{last_n}分钟净额万"] = round(sum(flows[-last_n:]) / 1e4, 1)
    return out


def get_market_gap(date: str):
    """
    上证指数【当日开盘涨跌幅】(%) —— 9:31 即可知，无前视偏差。
    拿不到返回 None，调用方按"不过滤"处理（绝不能因为拿不到大盘就停止交易）。
    ⚠️ 指数必须显式写 sh000001：若走 _symbol()，"000001" 会被判成 sz000001（平安银行）
    """
    try:
        url = "https://qt.gtimg.cn/q=sh000001"
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        raw = urllib.request.urlopen(req, timeout=10).read().decode("gbk", "ignore")
        f = raw.split("~")
        if len(f) > 30 and f[30][:8] == date.replace("-", ""):
            o, pc = float(f[5]), float(f[4])
            if pc:
                return (o / pc - 1) * 100
    except Exception as e:
        _log(f"[!] 大盘数据获取失败（本次按不过滤处理）: {type(e).__name__}")
    return None


def get_today_open(code: str, date: str):
    """
    取当日开盘价。盘中（如 9:31 买入）K线可能还没更新，
    所以优先用【实时快照接口】（带时间戳，能确认是当天的），拿不到才回退 K 线。
    """
    # 1) 实时快照：f[5]=今开, f[30]=时间戳(20260918161448)
    try:
        url = f"https://qt.gtimg.cn/q={_symbol(code)}"
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        raw = urllib.request.urlopen(req, timeout=10).read().decode("gbk", "ignore")
        f = raw.split("~")
        if len(f) > 30 and f[30][:8] == date.replace("-", "") and f[5]:
            v = float(f[5])
            if v > 0:
                return v
    except Exception:
        pass
    # 2) 回退：K 线当日 open
    k = get_ohlc(code)
    i = next((j for j, r in enumerate(k) if r[0] == date), None)
    return k[i][1] if i is not None and k[i][1] else None


def _missing_today(cached: list, cf: str = "") -> bool:
    """该缓存是否【不能用】：缺今天 / 或收盘后仍留着盘中拉的"半天K线"（v2.9.9）。

    背景（2026-09-21 实盘事故）：`get_ohlc` 原来是"缓存文件存在就直接返回"，
    而缓存是历史某天拉完就永久复用的。两个后果：
      ① **缺当天**：缓存末尾没有"今天"这一根 → 盘中买入找不到当天 → 判「当日K线缺失」跳过。
         实测 907 个缓存文件末日全是 9/18，9:31 那档 5 只候选有 3 只被这么跳过。
      ② **当天那根是"半天"的**：即使有今天，若是**盘中**拉的，high/low/close 都只是当时的值。
         实测同日 600308：9:35 写进缓存的 [开3.24 高3.25 低3.22 收3.23]，
         而当天实际最高 3.54、收盘前现价 3.39 —— 差 5%。
         15:20 结算按缓存 close 卖、止盈止损按缓存 high/low 判 → **全错**。

    规则：
      · 缓存末尾 < 今天 且 今天是工作日 → 重拉（周末不重拉，非交易日本就无新K线）
      · 已过 15:05 收盘，而缓存文件是**收盘前**写的（mtime 不是今天，或今天但 < 15:05）
        → 重拉，拿完整收盘K线
      · 其余（盘中且已有今天）→ 用缓存，省请求
    """
    if not cached:
        return True
    try:
        last = str(cached[-1][0])
    except Exception:
        return True
    now = datetime.datetime.now()
    today = now.date().isoformat()

    if last < today:
        return now.weekday() < 5          # 工作日才重拉

    # 已有"今天"，但收盘后要确认这根是收盘后拉的（否则还是盘中的半天数据）
    if now.time() >= datetime.time(15, 5):
        try:
            mt = datetime.datetime.fromtimestamp(os.path.getmtime(cf)) if cf else None
        except Exception:
            mt = None
        if mt is None or mt.date() != now.date() or mt.time() < datetime.time(15, 5):
            return True
    return False


def get_ohlc(code: str, retry: int = 3) -> list:
    """返回 [[date, open, high, low, close], ...]（旧→新）。带缓存 + 格式自洽校验。"""
    os.makedirs(OHLC_CACHE, exist_ok=True)
    cf = os.path.join(OHLC_CACHE, f"{code}.json")
    if os.path.exists(cf):
        try:
            d = json.loads(open(cf, encoding="utf-8").read())
            if d:
                if _sanity(d):
                    # v2.9.9：缓存不能直接信 —— 缺当天、或收盘后仍是盘中半天数据，
                    # 都要重拉（见 _missing_today 注释）。
                    if not _missing_today(d, cf):
                        return d
                    _log(f"🔄 {code} 缓存不可用（末日 {d[-1][0]}）→ 重新拉取")
                else:
                    # 老格式 → 转换后重写（并明确告警，不留静默降级）
                    conv = _convert_legacy(d)
                    if _sanity(conv):
                        _log(f"⚠️ {code} 缓存为旧格式 [开,收,高,低]，已自动转标准格式并重写")
                        json.dump(conv, open(cf, "w", encoding="utf-8"))
                        if not _missing_today(conv, cf):
                            return conv
                    else:
                        _log(f"🔴 {code} 缓存格式无法识别（高低价自洽性校验失败），将重新拉取")
        except Exception as e:
            _log(f"⚠️ {code} 缓存读取失败: {e}")
    # v2.9.18（2026-09-21 15:20 实盘抓到）：腾讯把 `web.ifzq.gtimg.cn/.../fqkline/get`
    #   这个入口掐了（HTTP 501），而同域名其他路径、以及【去掉 web. 前缀】的同一接口都正常。
    #   原来只硬编码一个入口 → 一条路断 = 买卖/结算全瘫（当天 15:20 结算就因此失败）。
    #   ⇒ 改【多入口依次尝试】，任一成功即可。
    _sym = _symbol(code)
    _urls = (
        f"https://ifzq.gtimg.cn/appstock/app/fqkline/get?param={_sym},day,,,320,qfq",
        f"https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param={_sym},day,,,320",
        f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={_sym},day,,,320,qfq",
    )
    _last_err = None
    for _round in range(2):                      # 两轮，覆盖网络抖动
        for url in _urls:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                j = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
                node = j["data"][_sym]
                key = next((k for k in node if k.startswith("day") or k == "qfqday"), None)
                if not key:
                    raise KeyError("无K线节点")
                rows = node[key]
                # 腾讯原始 [date, open, close, high, low] → 标准 [date, open, high, low, close]
                out = [[r[0], float(r[1]), float(r[3]), float(r[4]), float(r[2])] for r in rows]
                if out and _sanity(out):
                    json.dump(out, open(cf, "w", encoding="utf-8"))
                    time.sleep(_LIMIT)
                    return out
                if out:
                    _log(f"🔴 {code} 拉取结果未通过高低价自洽校验，换下一个入口（不用可疑数据交易）")
            except Exception as e:
                _last_err = e
                continue
        time.sleep(1.5 * (_round + 1))

    # ── 兜底：三个入口全挂 → 用【缓存历史 + 实时快照的今日价】拼出完整序列 ──
    #   快照接口（qt.gtimg.cn）与日K接口是两条独立通道，一起挂的概率很低。
    #   这样即使日K全挂，当天的买入/结算仍能进行（会明确记日志，不静默）。
    try:
        if os.path.exists(cf):
            hist = json.loads(open(cf, encoding="utf-8").read())
            if hist and _sanity(hist):
                snap = snapshot(code)
                today = datetime.date.today().isoformat()
                if snap and snap.get("今开") and hist[-1][0] <= today:
                    _o = float(snap["今开"])
                    _c = float(snap.get("现价") or _o)
                    _h = float(snap.get("最高") or max(_o, _c))
                    _l = float(snap.get("最低") or min(_o, _c))
                    row = [today, _o, max(_h, _o, _c), min(_l, _o, _c), _c]
                    # 缓存已是"今天"→ 用快照【替换】最后一根（盘中拉的 high/low/close 是当时值，
                    # 越晚拉越准）；缓存停在上一交易日 → 追加。
                    merged = (hist[:-1] + [row]) if hist[-1][0] == today else (hist + [row])
                    if _sanity(merged):
                        _log(f"🟡 {code} 日K三入口全挂 → 用【缓存+实时快照】拼出当日K线 "
                             f"(开{_o} 高{row[2]} 低{row[3]} 收{_c})，仅本次有效")
                        return merged
    except Exception as _e2:
        _log(f"⚠️ {code} 兜底拼接也失败: {type(_e2).__name__} {_e2}")

    _log(f"⚠️ {code} K线获取失败（3 入口 × 2 轮都试过）: "
         f"{type(_last_err).__name__} {_last_err}")
    return []


# ══════════════════════════════════════════════════════════════
# 账户
# ══════════════════════════════════════════════════════════════
DEFAULT_STATE = {
    "初始资金": 1_000_000.0,
    "现金": 1_000_000.0,
    "持仓": [],          # [{code,name,buy_date,buy_idx,buy_price,shares,amount,tier,score}]
    "已平仓": [],        # [{...,sell_date,sell_price,pnl,pnl_pct,reason,hold_days}]
    "总额": 1_000_000.0,
    "开始日期": None,
    "最后运行": None,
    "每日净值": [],      # [{date,equity}]
}


def load_state() -> dict:
    if os.path.exists(ACCOUNT_FILE):
        try:
            s = json.loads(open(ACCOUNT_FILE, encoding="utf-8").read())
            for k, v in DEFAULT_STATE.items():
                s.setdefault(k, v)
            return s
        except Exception as e:
            _log(f"⚠️ 账户文件损坏，已重置: {e}")
    return dict(DEFAULT_STATE)


def save_state(s: dict):
    os.makedirs(os.path.dirname(ACCOUNT_FILE), exist_ok=True)
    json.dump(s, open(ACCOUNT_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    # 成交记录单独存一份方便看
    json.dump(s["已平仓"], open(TRADES_FILE, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)


# ══════════════════════════════════════════════════════════════
# 撮合核心
# ══════════════════════════════════════════════════════════════
def check_position(kline: list, buy_idx: int, entry: float,
                   hold: int, tp: float, sl: float,
                   extend_th: float = 0, extend_max: int = 0, extend_trail: float = 0):
    """
    检查是否触发止盈/止损或到期。返回 (sell_idx, price, reason)
    entry **必须由持仓记录传入**（尾盘买=收盘价，开盘买=开盘价），
    —— 不能从 kline 重算，否则开盘/尾盘两种进场方式会串口径（曾出过这个 bug）
    T+1：买入当天不可卖

    v2.9.22 格局延长（左总："谁说只拿两天了，你可以格局呀，如果涨得很好的话"）：
      到 `hold` 天时，若当天收盘浮盈 >= extend_th% → **不卖，继续拿**，
      最多拿到 extend_max 天；延长期间用「从持有期最高回撤 extend_trail%」保护已有利润。
      浮盈没到门槛 → 照旧到期卖出（不硬扛）。
      extend_th=0 时行为与原来完全一致（向后兼容）。
    依据（回测/回测_动态止盈止损与分舱.py，31 笔实测）：
      2天必卖 +181.8% →「浮盈≥8%续拿(≤5天,回撤4%)」+191.2%，是唯一能超过现状的方案
      （门槛5%太低会被一般票拖累 +186%；门槛10%/15%偏高漏掉强势票 +179%/+176%）
    """
    end = buy_idx + hold
    max_j = (buy_idx + extend_max) if (extend_th and extend_max) else end
    # 🔴 修 bug：原来一发现 end 超出数据就 return"持有中"，导致【未到期期间的
    #    止盈/止损完全不被检查】—— 实盘里 9/17 买、9/18 就冲过 +10% 也不卖。
    #    正确做法：先把已走完的 K 线都检查一遍（该止盈止损就卖），
    #    只有真到了到期日、且数据还没到，才继续持有。
    last = min(max_j, len(kline) - 1)
    peak = entry
    extended = False
    for j in range(buy_idx + 1, last + 1):
        d, o, h, l, c = kline[j]
        if h > peak:
            peak = h
        if sl and (l / entry - 1) * 100 <= -sl:
            return j, entry * (1 - sl / 100), "止损"
        if tp and (h / entry - 1) * 100 >= tp:
            return j, entry * (1 + tp / 100), "止盈"
        if j < end:
            continue
        if j == end:
            if not extend_th:
                return end, kline[end][4], "到期"
            if (c / entry - 1) * 100 < extend_th:
                return end, kline[end][4], "到期"
            extended = True                     # 浮盈达标 → 继续持有
            continue
        # j > end：延长阶段，只做回撤保护（止盈/止损上面已判过）
        stop = max(entry * (1 - sl / 100), peak * (1 - extend_trail / 100))
        if l <= stop:
            return j, stop, f"延长回撤{extend_trail:.0f}%"
    if extended:
        if last >= max_j:
            return max_j, kline[max_j][4], "延长期满"
        return None, None, "持有中（延长中）"     # 延长中，数据还没走完
    if end >= len(kline):
        return None, None, "持有中"              # 还没到到期日 → 继续持有
    return end, kline[end][4], "到期"


def settle(state: dict, cfg: dict, today: str, kline_of: callable) -> list:
    """检查所有持仓，处理到期/止盈/止损。返回今日卖出明细"""
    out = []
    still = []
    for p in state["持仓"]:
        kl = kline_of(p["code"])
        if not kl:
            still.append(p)
            continue
        idx = next((i for i, r in enumerate(kl) if r[0] == p["buy_date"]), None)
        if idx is None:
            still.append(p)
            continue
        # 停牌/数据缺失 → 跳过，不强平
        last_date = kl[-1][0]
        if today and last_date < today:
            still.append(p)
            continue
        s_i, s_p, reason = check_position(
            kl, idx, p["buy_price"], cfg["持有天数"], cfg["止盈百分比"], cfg["止损百分比"],
            # v2.9.22 格局延长（到期的强势票继续拿；0 = 不启用，行为同原版）
            extend_th=cfg.get("延长_门槛浮盈") or 0,
            extend_max=cfg.get("延长_最长持有") or 0,
            extend_trail=cfg.get("延长_回撤保护") or 0)
        if s_i is None:
            still.append(p)
            continue
        sell_date = kl[s_i][0]
        if today and sell_date > today:
            still.append(p)
            continue
        gross = s_p * p["shares"]
        fee = gross * cfg["交易成本百分比"] / 100
        net = gross - fee
        pnl = net - p["amount"]
        rec = dict(p, sell_date=sell_date, sell_price=round(s_p, 3),
                   hold_days=s_i - idx,
                   pnl=round(pnl, 2), pnl_pct=round(pnl / p["amount"] * 100, 2),
                   reason=reason)
        state["已平仓"].append(rec)
        state["现金"] += net
        out.append(rec)
        _log(f"  卖出 {p['code']} {p.get('name','')} @{s_p:.2f} {reason} "
             f"{rec['pnl_pct']:+.2f}% ({rec['pnl']:+.0f}元)")
        # ★ 微信推送（v2.9.7）：卖出成交立刻通知左总（含盈亏）。推送失败不影响交易。
        # v2.9.29：环境变量 SIM_NO_PUSH=1 时静音 —— 自检/演练用，避免给左总发"假成交"通知。
        try:
            if os.environ.get("SIM_NO_PUSH") != "1":
                from 微信推送 import push_sell
                push_sell(p["code"], p.get("name", ""), s_p, rec["pnl"], rec["pnl_pct"],
                          reason, rec["hold_days"], p.get("buy_price", s_p))
        except Exception as e:
            _log(f"  ⚠️ 卖出推送失败：{type(e).__name__}: {e}")   # v2.10.30：不再静默

        # ★ 单票复盘（v2.9.31，左总 2026-09-21）：
        #   "模拟盘一只股票结算以后，无论亏损还是盈利，都要写这一只股票的复盘"
        #   → 追加写入 hello\复盘统计-AI\模拟盘复盘.txt，并推送一份复盘。
        #   演练/自检（SIM_NO_PUSH=1）时跳过：既不推送，也不写文件（避免假数据污染复盘文档）。
        try:
            if os.environ.get("SIM_NO_PUSH") != "1":
                from 卖出复盘 import make_review
                from 微信推送 import push_sell_review
                _path, _push = make_review(p, rec, kline_fn=kline_of)
                if _path and _push:
                    push_sell_review(p["code"], p.get("name", ""), rec["pnl_pct"], _push)
                    _log(f"  复盘已写入 {os.path.basename(_path)}")
                else:
                    # v2.10.30：make_review 返回空 = 内部失败或未启用 → 留痕，别再静默
                    _log(f"  ⚠️ 复盘未写入：{p['code']} {p.get('name','')}（make_review 返回空）")
        except Exception as e:
            _log(f"  ⚠️ 复盘写入异常：{type(e).__name__}: {e}")   # v2.10.30：不再静默
    state["持仓"] = still
    return out


def buy(state: dict, cfg: dict, picks: list, today: str, kline_of: callable) -> list:
    """
    picks: [{code,name,tier,score}] —— 当日信号
    规则：大盘闸门 → 跳过已持仓 → 高开过滤 → 按进场方式成交 → 等权 / 仓位上限
    """
    done = []
    # 🔴 v2.10.95：杠杆模式下现金可以为负（负数 = 融资额），不能用"现金<=0"停止。
    if (not cfg.get("杠杆启用") and state["现金"] <= 0) or not picks:
        return done
    hold_codes = {p["code"] for p in state["持仓"]}
    slots = cfg["最大同时持仓"] - len(state["持仓"])
    if slots <= 0:
        return done

    # ── 大盘闸门（v2.8.1，依据 2026-09-19 回测：按大盘开盘涨跌幅分组 673 条样本）──
    #   大盘小幅低开(-0.5~0%) 最好 +0.53%；平开/高开反而 -0.40%/-0.17%；大幅低开 -0.22%
    #   拿不到大盘 → 不过滤（绝不因数据缺失而停止交易）
    if cfg.get("大盘过滤启用"):
        mg = get_market_gap(today)
        if mg is None:
            _log("  [!] 未取到大盘数据，本次不做大盘过滤")
        else:
            if cfg.get("大盘过滤_剔除大幅低开") and mg < cfg.get("大盘过滤_大幅低开阈值", -0.5):
                _log(f"  大盘闸门: 上证开盘 {mg:+.2f}%（大幅低开）→ 今日不买入")
                return done
            if cfg.get("大盘过滤_只买低开日") and not (-0.5 <= mg < 0):
                _log(f"  大盘闸门: 上证开盘 {mg:+.2f}%（非小幅低开）→ 今日不买入")
                return done
            _log(f"  大盘闸门通过: 上证开盘 {mg:+.2f}%")

    # 🔴 v2.10.94（左总"只要有钱就一直买"）：每笔固定 = 单票上限，不再按槽位均分。
    # 🔴 v2.10.95（左总"一天买七八只就上杠杆"）：**杠杆模式下 per 不看现金**
    #   （现金不足由循环内的融资逻辑补），否则现金剩 1 万时 per 会变成 1 万、买不到 1 手。
    _cap = (state["总额"] * cfg["单票最大仓位比例"] / 100
            if cfg.get("单票最大仓位比例") else 0)
    if cfg.get("杠杆启用"):
        per = _cap
    else:
        usable = state["现金"] * cfg["单日最大投入比例"] / 100
        per = min(_cap, usable) if usable > 0 else 0.0

    # v2.9.56：把**全部候选**的盘口一次性批量取回（腾讯 q= 支持逗号拼代码，50 只/次）。
    #   左总："模拟看盘应该把票都看一遍，再按自己的关卡卡" → 候选已放开到看板全部；
    #   若不批量，9:31~10:30 每分钟最坏要发 60+ 次请求；批量后每分钟只发 1~2 次。
    _snap_all = snapshot_many([pk.get("code") for pk in picks if pk.get("code")])

    # 筛选审计：记录"推荐 N 只 → 实际买入 M 只"以及每只被拦的原因
    # （左总："你可能推了二十几个，你只交易了一只、甚至一只都没交易" —— 得让他能看见为什么）
    audit = []

    def _skip(_code, _name, _tier, _reason):
        audit.append({"代码": _code, "名称": _name, "档位": _tier,
                      "结果": "跳过", "原因": _reason})

    for pk in picks:
        if len(done) >= slots:
            break
        code = pk["code"]
        mf = {}          # 分时资金流（本次迭代内填写，供持仓记录用）
        otk = {}         # 开盘秒级逐笔（同上）
        if code in hold_codes:
            _skip(code, pk.get("name", ""), pk.get("tier", ""), "已持仓")
            continue
        # v2.10.37（2026-10-17 左总"取消 SAB，只看分数"）：**不再按档位筛**，改按分数门槛。
        #   门槛读 `模拟盘/配置.yaml → 最低分数`（0 = 不砍票，按快照的分数序取前 N）。
        #   回滚：恢复 `allow_tiers = cfg.get("只买档位")` 那三行（备份 .bak-取消SAB）。
        _min_sc = cfg.get("最低分数", 0) or 0
        _sc = pk.get("score") or pk.get("ai_score") or 0
        if _min_sc and _sc < _min_sc:
            _skip(code, pk.get("name", ""), f"{int(_sc)}分", f"分数{int(_sc)}低于{_min_sc}")
            continue
        kl = kline_of(code)
        if not kl:
            _skip(code, pk.get("name", ""), pk.get("tier", ""), "K线取不到")
            continue
        idx = next((i for i, r in enumerate(kl) if r[0] == today), None)
        if idx is None or idx < 1:
            _skip(code, pk.get("name", ""), pk.get("tier", ""), "当日K线缺失")
            continue
        prev_close = kl[idx - 1][4]
        open_p = kl[idx][1]
        gap = (open_p / prev_close - 1) * 100 if prev_close else 0
        # 高开过滤
        if cfg["跳过开盘涨幅超过"] is not None and gap > cfg["跳过开盘涨幅超过"]:
            _skip(code, pk.get("name", ""), pk.get("tier", ""),
                  f"高开{gap:+.2f}%超过{cfg['跳过开盘涨幅超过']}%")
            continue
        # ── 竞价涨幅区间过滤（v2.8.8 回测，261条/7天，按开盘涨幅=竞价涨幅分组）──
        #   大幅低开 <-2%   : 09:30 +1.61% / 09:31 +2.46%  ★该买（恐慌错杀→反弹）
        #   低开 -2~-1%     : −1.55% / −1.69%              ✗亏
        #   低开 -1~0%      : −0.51% / −0.36%              ✗亏（不温不火、阴跌）
        #   高开 0~1%       : +0.70% / +0.84%              ★该买（温和强势）
        #   >1% 各档样本不足，暂按原有"跳过>5%"处理
        # 逻辑：极冷（错杀）和温（强势）都有资金；中间的"温吞低开"最没人要。
        if cfg.get("竞价_排除小幅低开"):
            _lo = cfg.get("竞价_小幅低开下限", -2)
            if _lo <= gap < 0:
                _skip(code, pk.get("name", ""), pk.get("tier", ""),
                      f"竞价{gap:+.2f}%属{_lo}~0%温吞低开")
                continue
        # ── v2.10.83（2026-10-19 左总"−2~+2% 我觉得是最好的，如果是直接改"）──
        #   持 2 天口径实测（候选池 362 只 / 5583 样本）：
        #     −2~+2%  ：D2 +0.89%  胜率 54%  亏>5% **6.5%**
        #     区间外    ：D2 +0.88%  胜率 52%  亏>5% **21.1%**  ← 收益相同、尾部风险 3 倍
        #   ⇒ 只做 −2~+2%。上侧由 `跳过开盘涨幅超过: 2` 挡，下侧由本条挡。
        #   ⚠️ 原 `竞价_排除小幅低开`（排除 [−2,0)）方向是错的，配置已置 false，逻辑保留可回滚。
        if cfg.get("竞价_排除大幅低开"):
            _lo2 = cfg.get("竞价_大幅低开下限", -2)
            if gap < _lo2:
                _skip(code, pk.get("name", ""), pk.get("tier", ""),
                      f"竞价{gap:+.2f}%低于{_lo2}%大幅低开")
                continue
        # 进场价：真读配置（之前硬编码收盘价，改"进场方式"根本不生效）
        # 开盘模式走 get_today_open（盘中优先实时接口，避免 K 线未更新拿到错价）
        _mode = str(cfg.get("进场方式") or "尾盘").strip()
        if _mode == "开盘":
            entry = get_today_open(code, today)
            if not entry:
                entry = kl[idx][1]
        elif _mode == "盘中":
            entry = None          # 盘中模式按"那一刻的现价"成交，下面用盘口快照取
        else:
            entry = kl[idx][4]

        # 盘口快照：市值过滤 / 盘中确认 / 盘中模式取现价 —— 任一需要就取，只取一次复用
        # 🔴 曾漏掉 `_mode == "盘中"`：那时若关掉盘中确认，entry 永远是 None → 一只都买不进（静默全跳过）
        need_snap = bool(cfg.get("盘中确认启用") or cfg.get("市值下限")
                         or cfg.get("市值上限") or _mode == "盘中")
        snap = {}
        if need_snap:
            # v2.9.56：优先用开头批量取回的结果（同一分钟内一致）；批量里没有 → 单只兜底
            snap = _snap_all.get(code) or snapshot(code)
            if not snap:
                _log(f"  跳过 {code}：盘口取不到（不达标也不猜）")
                _skip(code, pk.get("name", ""), pk.get("tier", ""), "盘口取不到")
                continue

        # 盘中模式：成交价 = 取数那一刻的现价。
        # 🔴 必须放在「盘中确认」块【外面】—— 否则关掉盘中确认时 entry 永远是 None，
        #    结果一只都买不进（静默全跳过，不报错）。踩过这个坑。
        if _mode == "盘中" and not entry:
            entry = snap.get("现价")

        # 市值过滤（v2.8.3 回测：20-100亿 明显优于大盘股，也避开微盘雷）
        cap = snap.get("流通市值")
        if cap is not None:
            if cfg.get("市值下限") and cap < cfg["市值下限"]:
                _log(f"  跳过 {code}：流通市值 {cap:.0f}亿 < 下限 {cfg['市值下限']}亿")
                _skip(code, pk.get("name", ""), pk.get("tier", ""),
                      f"市值{cap:.0f}亿<{cfg['市值下限']}亿")
                continue
            if cfg.get("市值上限") and cap >= cfg["市值上限"]:
                _log(f"  跳过 {code}：流通市值 {cap:.0f}亿 >= 上限 {cfg['市值上限']}亿")
                _skip(code, pk.get("name", ""), pk.get("tier", ""),
                      f"市值{cap:.0f}亿≥{cfg['市值上限']}亿")
                continue

        # ── 盘中确认（v2.8.2，左总"开盘后看指标再决定买卖"）──
        # 逻辑：不到点就买很死；改成【开盘后多次看指标，达标才下手】。
        # 用的都是 9:31 之后【当时真实可读】的字段，无前视偏差。
        # ⚠️ 无法回测（实时盘口没有历史序列）→ 阈值先按逻辑经验给，攒样本后再校准
        if cfg.get("盘中确认启用"):
            if _mode == "盘中":
                entry = snap.get("现价")
            lv = snap.get("量比")
            act = snap.get("主动差")          # 外盘占比 - 50，正=主动买盘占优
            px, avg = snap.get("现价"), snap.get("均价")
            below_avg = (px is not None and avg is not None and px < avg)
            why = []
            # 早盘（<09:50）量比天然偏低（9:35 只有 5 分钟样本），
            # 而分时资金流 5 分钟就能看出方向 → 早盘放宽量比要求，避免误杀。
            # 依据（v2.8.5 择时回测）：开盘后价格平均走高、越晚买越差 → 早买但要放宽早盘门槛
            _hm = datetime.datetime.now().strftime("%H:%M")
            _lv_req = cfg.get("盘中_要求量比")
            _early = cfg.get("盘中_早盘量比")
            if _hm < "09:50" and _early is not None:
                _lv_req = _early
            if _lv_req and (lv is None or lv < _lv_req):
                why.append(f"量比{lv}<{_lv_req}")
            # 量比【上限】（v2.9.3 stockdb 分钟级回测）：1.5~2.0 最好，≥3.0 爆量反而最差
            _lv_cap = cfg.get("盘中_量比上限")
            if _lv_cap and lv is not None and lv > _lv_cap:
                why.append(f"量比{lv}>上限{_lv_cap}（爆量）")
            if cfg.get("盘中_要求主动差") is not None and (act is None or act < cfg["盘中_要求主动差"]):
                why.append(f"主动差{act}")
            if cfg.get("盘中_要求站上均价") and below_avg:
                why.append(f"现价{px}<均价{avg}")

            # ★ 分时资金流（左总说的"分时图上的暗盘资金"）——
            #   看开盘后逐分钟累计净额，判"此刻资金是不是进得更多"
            mf = {}
            req_mf = cfg.get("盘中_要求净额万")
            if req_mf is not None:
                mf = minute_flow(code, last_n=cfg.get("盘中_观察最近分钟"))
                got = mf.get("净额万")
                if got is None:
                    # 09:35 前分时点太少（可能只有1~2个）→ 不拦，
                    # 否则 9:31 这一档必然全灭（那档存在的意义就是"抢早"）
                    if _hm >= "09:35":
                        why.append("分时净额取不到")
                elif got < req_mf:
                    why.append(f"分时净额{got:.0f}万<{req_mf}万")

            # ★ 早盘「走强就立刻下手、走弱就等一等」
            #   依据（v2.8.5 分时级回测，650条）：
            #     头5分钟在涨的票：9:30买 +1.05% vs 9:35买 +0.06%  → 该早买
            #     头5分钟在跌的票：9:30买 −1.47% vs 9:35买 −0.71%  → 该等
            #   9:31/9:32 用「现价 vs 今开」当走强/走弱的代理（仅在 9:36 前生效）
            if cfg.get("盘中_早盘要求走强") and _hm < "09:36":
                _op = snap.get("今开")
                if _op and px and px < _op:
                    why.append(f"现价{px}<今开{_op}（走弱→等一会）")

            # ★ 开盘秒级逐笔（v2.8.7）—— 只【记录】，不作买卖条件。
            #   原因：腾讯逐笔只有当天、无历史 → 无法回测验证，先攒样本再定规则。
            #   实测（9-18）：600110 集合竞价12.20→9:30首笔12.27→60秒后12.15(−0.98%)；
            #                600127 12.90→12.95→12.77(−1.39%)，两只开盘60秒都在回落。
            if _hm < "09:36":
                otk = opening_ticks(code, 60)
                if otk:
                    _log(f"  开盘秒级 {code}: 竞价{otk.get('集合竞价')} → 首笔"
                         f"{otk.get('首笔')}({otk.get('首笔时间')}) → 60秒后{otk.get('60秒后')}"
                         f"（{otk.get('60秒涨跌%')}%）主动买{otk.get('主动买占比')}%")

            if why:
                _log(f"  未达标 {code} {pk.get('name','')}: {' / '.join(why)}")
                _skip(code, pk.get("name", ""), pk.get("tier", ""),
                      "盘中未达标：" + " / ".join(why))
                continue
            _log(f"  达标 {code} {pk.get('name','')}: [{_hm}] 量比{lv}(要求{_lv_req}) 主动差{act} "
                 f"现价{px}{'>' if not below_avg else '<'}均价{avg}"
                 + (f" 分时净额{mf.get('净额万'):.0f}万({mf.get('占成交额%')}%)"
                    if mf.get("净额万") is not None else ""))

        if not entry:
            _skip(code, pk.get("name", ""), pk.get("tier", ""), "取不到成交价")
            continue
        # 🔴 v2.10.95（2026-10-20 左总"一天买七八只就直接上杠杆"）：
        #   每笔固定 = 总额 × 单票上限（25%），**不再受现金限制** ——
        #   现金不足时自动融资（`state["现金"]` 允许为负，负数即融资额）。
        #   唯一约束：**总仓位 ≤ 总额 × 杠杆最大倍数**（3 倍 = 最多 12 只）。
        amount = per
        amount = min(amount, state["总额"] * cfg["单票最大仓位比例"] / 100
                     if cfg["单票最大仓位比例"] else amount)
        shares = int(amount / entry / 100) * 100  # 整百股
        if shares < 100:
            _skip(code, pk.get("name", ""), pk.get("tier", ""), "资金不够买1手")
            continue
        cost = shares * entry
        # 🔴 原 bug：买入 /2（半个单边）而卖出不除（整个双边）→ 两边口径不一致，总成本被算成 1.5 倍配置值。
        #    统一为：配置值 = 【单边】费率，买入、卖出各扣一次。
        fee = cost * cfg["交易成本百分比"] / 100   # 单边成本
        # ── 杠杆上限检查（替代原来的"现金不足"）──
        if cfg.get("杠杆启用"):
            _held_val = sum((p.get("shares") or 0) * (p.get("buy_price") or 0)
                            for p in (state.get("持仓") or []))
            _lev_cap = state["总额"] * (cfg.get("杠杆最大倍数") or 3)
            if _held_val + cost + fee > _lev_cap:
                _skip(code, pk.get("name", ""), pk.get("tier", ""), "达杠杆上限")
                continue
        else:
            if cost + fee > state["现金"]:
                _skip(code, pk.get("name", ""), pk.get("tier", ""), "现金不足")
                continue
        audit.append({"代码": code, "名称": pk.get("name", ""), "档位": pk.get("tier", ""),
                      "结果": "买入", "原因": f"竞价{gap:+.2f}% 价{entry}",
                      "金额": round(cost + fee, 2)})
        state["现金"] -= (cost + fee)
        pos = dict(code=code, name=pk.get("name", ""), tier=pk.get("tier", ""),
                   buy_date=today, buy_price=round(entry, 3), shares=shares,
                   amount=round(cost + fee, 2), gap=round(gap, 2),
                   score=pk.get("score"))
        if mf:
            pos["分时资金"] = mf      # 开盘后逐分钟净额，便于事后分析"什么资金流该买"
        if otk:
            pos["开盘秒级"] = otk     # 集合竞价/首笔/60秒后，便于事后分析"什么开盘形态该抢"
        # ── 盘口快照：买入当时的均价/委差/量比等（用于事后分析"什么盘口该买"，
        #    当前只记录、不做过滤 —— 这些指标没有历史数据，无法回测验证，先攒样本）──
        if cfg.get("记录盘口指标", True):
            snap = snapshot(code)
            if snap:
                px, avg, wc = snap.get("现价"), snap.get("均价"), snap.get("委差")
                pos["盘口"] = {"均价": avg, "委差": wc, "量比": snap.get("量比"),
                               "换手": snap.get("换手率"), "振幅": snap.get("振幅")}
                # 现价相对均价的位置：正=在均价上方(强)，负=下方(弱)
                if px and avg:
                    pos["盘口"]["价vs均价"] = round((px / avg - 1) * 100, 2)
        state["持仓"].append(pos)
        done.append(pos)
        _log(f"  买入 {code} {pk.get('name','')} @{entry:.2f} ×{shares}股 "
             f"({cost:.0f}元) [{_mode}买入] 高开{gap:+.2f}%"
             + (f" 盘口:价vs均价{pos['盘口'].get('价vs均价','?')}% 委差{pos['盘口'].get('委差','?')}"
                if pos.get("盘口") else ""))
        # ★ 微信推送（v2.9.7）：买入成交立刻通知左总。推送失败不影响交易。
        # v2.9.29：环境变量 SIM_NO_PUSH=1 时静音 —— 自检/演练用，避免给左总发"假成交"通知。
        try:
            if os.environ.get("SIM_NO_PUSH") != "1":
                from 微信推送 import push_buy
                push_buy(code, pk.get("name", ""), entry, shares,
                         round(cost + fee, 2), round(gap, 2))
        except Exception as e:
            _log(f"  ⚠️ 买入推送失败：{code} {type(e).__name__}: {e}")   # v2.10.32 不再静默（与卖出推送同规矩）

    # 写筛选审计（供看板展示"推荐 N → 买入 M"，以及每只为什么没买）
    try:
        d = os.path.join(os.path.dirname(ACCOUNT_FILE), "日志")
        os.makedirs(d, exist_ok=True)
        json.dump({"日期": today, "推荐": len(picks), "买入": len(done),
                   "候选取前": slots, "明细": audit},
                  open(os.path.join(d, f"筛选_{today}.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2)
    except Exception as e:
        _log(f"[!] 筛选审计写入失败: {type(e).__name__}")
    return done


def mark_to_market(state: dict, today: str, kline_of: callable):
    """按当日收盘价给持仓估值"""
    mv = 0.0
    for p in state["持仓"]:
        kl = kline_of(p["code"])
        px = p["buy_price"]
        if kl:
            i = next((j for j, r in enumerate(kl) if r[0] == today), None)
            if i is not None:
                px = kl[i][4]
            elif today and kl[-1][0] <= today:
                px = kl[-1][4]
        p["现价"] = round(px, 3)
        p["市值"] = round(px * p["shares"], 2)
        mv += p["市值"]
    state["总额"] = round(state["现金"] + mv, 2)
    return mv
