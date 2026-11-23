# -*- coding: utf-8 -*-
"""改动回查 —— 每次改完代码后跑一遍，确认"没有改坏"。

【为什么有这个东西】
2026-09-22 教训：一天连改 4 个版本，删函数/改过滤/改配额，出问题难定位，
而且"删了函数但别处还在 import""改了过滤但没生效"这类坑，看代码看不出来。
本脚本把"改完必须做的回查"固化成一条命令。

【查什么】
  ① 全模块导入 —— src/ 下所有 .py 能否 import（删函数最容易留下 ImportError）
  ② 残留引用   —— 已知被删除的符号是否还有引用（注释里的说明不算）
  ③ 关键改动   —— 在不在位（防"改了但没保存/改错文件"）
  ④ 接口冒烟   —— 服务在跑时，几个关键接口是否 200

【用法】
    python 工具/改动回查.py            （只跑 ①②③，不需要服务）
    python 工具/改动回查.py --api      （额外跑 ④，需要服务在 8000 端口）

【只读】不修改任何东西、不调 AI、不花钱。
"""
import sys, os, importlib, pathlib, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

CHECK_API = "--api" in sys.argv

# ── ③ 关键改动清单：每次改动后在这里补一条，防"以为改了其实没改" ──
KEY_CHECKS = [
    # (文件, 关键字, 是否应该存在, 说明)
    ("src/分析/核心/stock_picker.py", "_DIRECT_ROUTE = False", True, "路1已下线"),
    ("src/分析/核心/stock_picker.py", "补市值", True, "传导候选补cap(治标)"),
    ("src/分析/核心/ai_penetration.py", "市值筛选(治本)", True, "喂AI前筛市值名单"),
    ("src/分析/核心/ai_news_filter.py", "_SINGLE_PASS_MAX", True, "一次喂完全局挑"),
    # v2.9.49：截断必须按档位 S>A>B 优先（左总 2026-09-28："必须先满足S级，再A，再B，按重要度排名"）
    #   旧实现只按 importance → 长假后窗口跨 4 天超上限时，当天 S/A 被截在 700 之外，AI 看不到
    ("src/分析/核心/ai_news_filter.py", "_TIER_RANK", True, "初筛截断按S>A>B优先(v2.9.49)"),
    ("src/分析/核心/ai_news_filter.py", "min(msg_tier", False, "旧分批逻辑已删"),
    # v2.10.51（2026-10-15 左总定案）：初筛从「全局挑够 top60」改为「v6 标尺逐条浅读、不设配额」
    #   回测依据：24 天/8796 条，v6 全池高开% +2.16pp(t=1.83)、置换检验 p=0.0130、前后半皆正
    ("src/分析/核心/ai_news_filter.py", "初筛标尺 v6", True, "初筛改v6逐条浅读(v2.10.51)"),
    ("src/分析/核心/ai_news_filter.py", "FILTER_LIMIT = 500", True, "上限500(召回版留340+)(v2.10.87)"),
    ("src/分析/核心/ai_news_filter.py", "尽量挑够（配额是上限也是目标）", False, "旧'挑够60'措辞已删(v2.10.51)"),
    ("src/分析/核心/ai_news_filter.py", "挑出最强的 {limit} 条", False, "旧'挑最强N条'指令已删(v2.10.51)"),
    # v2.10.52（2026-10-15 左总定案）：初筛加 **双跑取交集**（两遍都挑中才留）
    #   回测 10 天/3834 条：单遍 +1.21pp(t=0.93) → 交集 +2.02pp(t=2.35)；两遍不一致的条效应全为 0/负
    ("src/分析/核心/ai_news_filter.py", "双跑取交集", True, "初筛双跑取交集(v2.10.52)"),
    ("src/分析/核心/ai_news_filter.py", "_run_once", True, "双跑·单遍判读函数(v2.10.52)"),
    ("src/分析/核心/ai_news_filter.py", "both = set(r1) & set(r2)", True, "两遍取交集(v2.10.52)"),
    ("src/配置/选股策略.yaml", "兜底只数: 0", True, "不兜底"),
    ("src/工具/策略配置.py", '"兜底只数": 0', True, "默认值同步"),
    ("src/工具/shared.py", "def has_stock_tags", False, "点名制度已删"),
    ("src/展示/api/routes/stats.py", "@router.get(\"/stats/hot_stocks\")", False, "个股热度榜已删"),
    ("src/调度/自检.py", "async def run_selfcheck", True, "自检巡检模块"),
    ("src/调度/自检.py", "只有推送【成功】才记入", True, "推送失败不标记已推(防屏蔽真实告警)"),
    # 用 "async def check_service_alive" 而非裸函数名：说明性注释里会提到函数名，
    # 但不会出现完整定义串——否则"应已删除"会被自己的注释误判成还在。
    ("src/调度/自检.py", "async def check_service_alive", False, "自ping检查已删(防误报)"),
    ("src/调度/orchestrator.py", "self._selfcheck", True, "自检已挂定时任务"),
    # v2.10.117（2026-10-21 左总"很多板块推不出个股"）：板块 10→25 + 每板块封顶 8 只
    ("src/分析/核心/ai_penetration.py", "_SECTOR_TOP_N = 999", True, "板块数不设上限(v2.10.128)"),
    ("src/分析/核心/ai_penetration.py", "_PICK_TOP_PER_SECTOR = 10", True, "每板块挑股放宽到10只(v2.10.22)"),
    ("src/分析/核心/ai_penetration.py", "_COARSE_TOP_PER_SECTOR = 8", True, "粗筛直通每板块封顶8只(v2.10.117)"),
    ("src/分析/核心/ai_penetration.py", "batch = _miss", True, "预计算未命中回退AI(v2.10.117)"),
    ("src/分析/核心/ai_penetration.py", "(_pre_hit + batch)", True, "异常时预计算命中不丢(v2.10.117)"),
    ("src/分析/核心/深筛交叉验证.py", "async def run_shadow_cross_verify", True, "影子深筛模块(v2.9.39)"),
    ("src/调度/orchestrator.py", "shadow_deepscreen", True, "影子深筛已挂定时任务"),
    ("src/工具/策略配置.py", "def is_high_position", True, "位置判定函数(出口用·v2.9.44已关闭)"),
    ("src/分析/核心/stock_picker.py", "is_high_position(p.get(\"drawdown\")", True, "出口位置过滤代码在位(已关闭)"),
    # v2.9.44：位置过滤**前移到初筛**（出口那道关闭）—— 检查初筛接入 + 门槛值 + 出口已关
    ("src/分析/核心/ai_penetration.py", "挑股位置过滤", True, "初筛位置过滤已接入(v2.9.44)"),
    ("src/配置/选股策略.yaml", "初筛门槛: 10", True, "位置过滤前移初筛·门槛10%(v2.9.52放宽)"),
    ("src/配置/选股策略.yaml", "剔除高位: false", True, "出口位置过滤已关闭(前移初筛·v2.9.44)"),
    ("src/工具/策略配置.py", "\"初筛门槛\": 10", True, "位置默认值·初筛门槛10%(v2.9.52)"),
    ("src/工具/策略配置.py", "def is_risk_exempt", True, "排雷豁免判定(v2.9.41)"),
    ("src/分析/核心/stock_picker.py", "is_risk_exempt(p, _cfg)", True, "出口排雷豁免已接入(v2.9.41)"),
    ("src/分析/核心/stock_picker.py", "全砍光兜底只数", True, "排雷全砍光兜底已接入(v2.9.41)"),
    ("src/配置/选股策略.yaml", "低位A档豁免: true", True, "排雷豁免开关(v2.9.41)"),
    ("src/配置/选股策略.yaml", "模式: 粗筛直通", True, "初筛粗筛直通开关(v2.9.42)"),
    ("src/分析/核心/ai_penetration.py", "挑股粗筛直通", True, "初筛只排利空+市值(v2.9.42)"),
    ("src/分析/核心/ai_penetration.py", "max_batches = 20", True, "六问上限放宽到400只(v2.9.42)"),
    ("src/工具/策略配置.py", '"挑股": {"模式": "粗筛直通"}', True, "挑股模式默认值(v2.9.42)"),
    ("src/配置/选股策略.yaml", "允许补B: false", False,
     "档位配置已彻底删除(v2.10.59 SAB 制度作废，stock_picker 不再读取)"),
    # ── v2.10.59：SAB 彻底清除后不变量 ──
    ("src/分析/核心/stock_picker.py", "async def get_picks_verified", True, "选股入口已改名(v2.10.59)"),
    ("src/分析/核心/stock_picker.py", "_KEEP_TIERS", False, "档位过滤已删净(v2.10.59)"),
    ("src/工具/策略配置.py", '"档位": {"允许补B": False', False,
     "档位默认值已删除(v2.10.58 档位制度作废)"),
    # v2.9.45：初筛加 ST 硬性剔除（"硬性要求固定筛选出来的全部剔除"）
    ("src/分析/核心/ai_penetration.py", "ST 剔除", True, "初筛ST硬性剔除(v2.9.45)"),
    # ── v2.9.46：交易日判断（修复中秋 9/25 休市日照跑 + 每分钟推微信 + 刷K线501）──
    ("src/工具/trading_day.py", "def is_trading_day", True, "交易日判断模块(v2.9.46)"),
    ("src/配置/trading_calendar.json", "2026-09-25", True, "休市日历补中秋(v2.9.46)"),
    ("src/调度/orchestrator.py", "from src.工具.trading_day import", True, "调度层接入交易日判断(v2.9.46)"),
    ("src/调度/orchestrator.py", "if not is_trading_day():", True, "模拟盘/早盘扫描非交易日跳过(v2.9.46)"),
    # ── v2.9.47：K线三源兜底（腾讯 web.ifzq.gtimg.cn 自 8/29 被 WAF 拦 501 → 位置过滤长期空转）──
    ("src/工具/kline.py", "def _from_sina", True, "K线源·新浪(v2.9.47)"),
    ("src/工具/kline.py", "def _from_stockdb", True, "K线源·本地stockdb(v2.9.47)"),
    ("src/工具/kline.py", "三源（stockdb/新浪/腾讯）均无数据", True, "K线三源兜底告警(v2.9.47)"),
    # ── v2.9.48：自检接入交易日判断（修复中秋每 20 分钟推「选股快照缺失」）──
    ("src/调度/自检.py", "from src.工具.trading_day import is_trading_day", True, "自检接入交易日判断(v2.9.48)"),
    ("src/调度/自检.py", "is_trading_day(now) and 8 <= now.hour < 22", True, "自检仅交易日巡检(v2.9.48)"),
    ("src/调度/自检.py", "not is_trading_day(now) or now.hour < 9", True, "空产出检查仅交易日(v2.9.48)"),
    # ── v2.9.50：金十采集器修复（缺请求头恒 502 + 字段路径/时间格式解析错 + 签名 URL 未编码）──
    ("src/采集/scrapers/jin10.py", "_JIN10_HEADERS", True, "金十必需请求头 x-app-id/x-version(v2.9.50)"),
    ("src/采集/scrapers/jin10.py", 'quote(base, safe="")', True, "签名URL已urlencode(v2.9.50)"),
    ("src/采集/scrapers/jin10.py", 'body = raw.get("data")', True, "标题正文取自 item['data'](v2.9.50)"),
    ("src/工具/http_client.py", "headers: dict[str, str] | None = None", True, "curl_get 支持自定义头(v2.9.50)"),
    # ── v2.9.51：加消息源（新增东财/同花顺、恢复见闻；金十修好但保持停用）──
    ("src/配置/sources.yaml", "v2.9.51 新增", True, "东财+同花顺已启用(v2.9.51)"),
    ("src/配置/sources.yaml", "v2.9.51 启用", True, "见闻已恢复启用(v2.9.51)"),
    # ── v2.9.55：盘中**完全不抓**（盘中消息不进选股窗口；左总"盘中不收集消息"）──
    ("src/配置/sources.yaml", "poll_interval_trading: 0", True, "盘中不抓消息(v2.9.55)"),
    ("src/配置/sources.yaml", "poll_interval_after_hours: 600", True, "盘后10分钟/轮(v2.9.55·安全边界)"),
    ("src/采集/scrapers/cls.py", "poll_interval_trading = 0", True, "cls盘中不抓(v2.9.55)"),
    ("src/采集/scrapers/sina.py", "poll_interval_trading = 0", True, "sina盘中不抓(v2.9.55)"),
    ("src/采集/scrapers/eastmoney.py", "poll_interval_trading = 0", True, "东财盘中不抓(v2.9.55)"),
    ("src/采集/scrapers/ths.py", "poll_interval_trading = 0", True, "同花顺盘中不抓(v2.9.55)"),
    ("src/采集/scrapers/wallstreetcn.py", "poll_interval_trading = 0", True, "见闻盘中不抓(v2.9.55)"),
    # v2.9.55 配套：交易时段暂停抓取 + 两处"防误报"
    ("src/调度/orchestrator.py", "pause_job(job_id)", True, "交易时段暂停抓取(v2.9.55)"),
    ("src/调度/orchestrator.py", "if is_trading_time():", True, "健康检查跳过交易时段(v2.9.55)"),
    ("src/调度/自检.py", "if is_trading_time():", True, "断流检查跳过交易时段(v2.9.55)"),
    ("src/采集/scrapers/registry.py", "EastmoneyScraper", True, "东财采集器已注册(v2.9.51)"),
    ("src/采集/scrapers/registry.py", "ThsScraper", True, "同花顺采集器已注册(v2.9.51)"),
    # ⚠️ 加源必须同步的硬编码点 —— 已统一收敛到唯一真相源 `src/工具/source_ids.py`（v2.10.40）
    # ── v2.10.40：加消息源（新华财经/中证网/证券日报/统计局）──
    #    🔑 源清单已**集中到唯一真相源** `src/工具/source_ids.py`，各引用点只引用常量 ——
    #       以后加源只改那一个文件，不再需要满项目 grep（这次靠 grep 才凑齐 5 处）。
    ("src/工具/source_ids.py", '"xinhua"', True, "源清单唯一真相·含新华财经(v2.10.40)"),
    ("src/工具/source_ids.py", '"csm"', True, "源清单唯一真相·含中证网(v2.10.40)"),
    ("src/工具/source_ids.py", '"zqrb"', True, "源清单唯一真相·含证券日报(v2.10.40)"),
    ("src/工具/source_ids.py", '"stats"', True, "源清单唯一真相·含统计局(v2.10.40)"),
    ("src/分析/核心/ai_news_filter.py", "NEWS_SOURCE_IDS", True, "初筛源引用唯一真相(v2.10.40)"),
    ("src/调度/orchestrator.py", "NEWS_SOURCE_IDS", True, "推送白名单/看板引用唯一真相(v2.10.40)"),
    ("src/调度/自检.py", "NEWS_SOURCE_IDS_SQL", True, "自检口径引用唯一真相(v2.10.40)"),
    ("src/展示/api/routes/stats.py", "NEWS_SOURCE_IDS", True, "统计引用唯一真相(v2.10.40)"),
    ("src/采集/scrapers/registry.py", "XinhuaScraper", True, "新华财经采集器已注册(v2.10.40)"),
    ("src/采集/scrapers/registry.py", "CsNewsScraper", True, "中证网采集器已注册(v2.10.40)"),
    ("src/采集/scrapers/registry.py", "ZqrbScraper", True, "证券日报采集器已注册(v2.10.40)"),
    ("src/采集/scrapers/registry.py", "StatsGovScraper", True, "统计局采集器已注册(v2.10.40)"),
    ("src/配置/sources.yaml", "新华财经", True, "新华财经已启用(v2.10.40)"),
    ("src/配置/sources.yaml", "中证网", True, "中证网已启用(v2.10.40)"),
    ("src/配置/sources.yaml", "证券日报", True, "证券日报已启用(v2.10.40)"),
    ("src/配置/sources.yaml", "国家统计局", True, "统计局已启用(v2.10.40)"),
    # ── v2.10.41：第二批加源（官方部委原发源：央行/发改委/商务部/上交所）──
    ("src/工具/source_ids.py", '"pbc"', True, "源清单唯一真相·含央行(v2.10.41)"),
    ("src/工具/source_ids.py", '"ndrc"', True, "源清单唯一真相·含发改委(v2.10.41)"),
    ("src/工具/source_ids.py", '"mofcom"', True, "源清单唯一真相·含商务部(v2.10.41)"),
    ("src/工具/source_ids.py", '"sse"', True, "源清单唯一真相·含上交所(v2.10.41)"),
    ("src/采集/scrapers/registry.py", "PbcScraper", True, "央行采集器已注册(v2.10.41)"),
    ("src/采集/scrapers/registry.py", "NdrcScraper", True, "发改委采集器已注册(v2.10.41)"),
    ("src/采集/scrapers/registry.py", "MofcomScraper", True, "商务部采集器已注册(v2.10.41)"),
    ("src/采集/scrapers/registry.py", "SseScraper", True, "上交所采集器已注册(v2.10.41)"),
    ("src/配置/sources.yaml", "pbc:", True, "央行已启用(v2.10.41)"),
    ("src/配置/sources.yaml", "ndrc:", True, "发改委已启用(v2.10.41)"),
    ("src/配置/sources.yaml", "mofcom:", True, "商务部已启用(v2.10.41)"),
    ("src/配置/sources.yaml", "sse:", True, "上交所已启用(v2.10.41)"),
    ("src/工具/source_ids.py", '"csrc"', True, "源清单唯一真相·含证监会(v2.10.41)"),
    ("src/工具/source_ids.py", '"cnstock"', True, "源清单唯一真相·含上证报(v2.10.41)"),
    ("src/采集/scrapers/registry.py", "CsrcScraper", True, "证监会采集器已注册(v2.10.41)"),
    ("src/采集/scrapers/registry.py", "CnstockScraper", True, "上证报采集器已注册(v2.10.41)"),
    ("src/配置/sources.yaml", "csrc:", True, "证监会已启用(v2.10.41)"),
    ("src/配置/sources.yaml", "cnstock:", True, "上证报已启用(v2.10.41)"),
    # ── v2.10.42：第三批加源（证券时报 + 每经 + 财政部 + 能源局）──
    ("src/工具/source_ids.py", '"stcn"', True, "源清单唯一真相·含证券时报(v2.10.42)"),
    ("src/工具/source_ids.py", '"nbd"', True, "源清单唯一真相·含每日经济新闻(v2.10.42)"),
    ("src/工具/source_ids.py", '"mof"', True, "源清单唯一真相·含财政部(v2.10.42)"),
    ("src/工具/source_ids.py", '"nea"', True, "源清单唯一真相·含能源局(v2.10.42)"),
    ("src/采集/scrapers/registry.py", "StcnScraper", True, "证券时报采集器已注册(v2.10.42)"),
    ("src/采集/scrapers/registry.py", "NbdScraper", True, "每经采集器已注册(v2.10.42)"),
    ("src/采集/scrapers/registry.py", "MofScraper", True, "财政部采集器已注册(v2.10.42)"),
    ("src/采集/scrapers/registry.py", "NeaScraper", True, "能源局采集器已注册(v2.10.42)"),
    ("src/配置/sources.yaml", "证券时报", True, "证券时报已启用(v2.10.42)"),
    ("src/配置/sources.yaml", "每日经济新闻", True, "每经已启用(v2.10.42)"),
    ("src/配置/sources.yaml", "财政部", True, "财政部已启用(v2.10.42)"),
    ("src/配置/sources.yaml", "国家能源局", True, "能源局已启用(v2.10.42)"),
    ("src/工具/source_ids.py", '"gov"', True, "源清单唯一真相·含中国政府网(v2.10.42)"),
    ("src/工具/source_ids.py", '"miit"', True, "源清单唯一真相·含工信部(v2.10.42)"),
    ("src/采集/scrapers/registry.py", "GovScraper", True, "中国政府网采集器已注册(v2.10.42)"),
    ("src/采集/scrapers/registry.py", "MiitScraper", True, "工信部采集器已注册(v2.10.42)"),
    ("src/配置/sources.yaml", "中国政府网", True, "中国政府网已启用(v2.10.42)"),
    ("src/配置/sources.yaml", "工信部", True, "工信部已启用(v2.10.42)"),
    # ── v2.10.43：第四批加源（金融监管总局 + 21财经）──
    ("src/工具/source_ids.py", '"nfra"', True, "源清单唯一真相·含金融监管总局(v2.10.43)"),
    ("src/工具/source_ids.py", '"j21"', True, "源清单唯一真相·含21财经(v2.10.43)"),
    ("src/采集/scrapers/registry.py", "NfraScraper", True, "金融监管总局采集器已注册(v2.10.43)"),
    ("src/采集/scrapers/registry.py", "J21Scraper", True, "21财经采集器已注册(v2.10.43)"),
    ("src/配置/sources.yaml", "金融监管总局", True, "金融监管总局已启用(v2.10.43)"),
    ("src/配置/sources.yaml", "21财经", True, "21财经已启用(v2.10.43)"),
    # ── v2.10.44：第五批加源（上海有色网 + 农业农村部 + 国家医保局 + 国资委）──
    ("src/工具/source_ids.py", '"smm"', True, "源清单唯一真相·含上海有色网(v2.10.44)"),
    ("src/工具/source_ids.py", '"moa"', True, "源清单唯一真相·含农业农村部(v2.10.44)"),
    ("src/工具/source_ids.py", '"nhsa"', True, "源清单唯一真相·含国家医保局(v2.10.44)"),
    ("src/工具/source_ids.py", '"sasac"', True, "源清单唯一真相·含国资委(v2.10.44)"),
    ("src/采集/scrapers/registry.py", "SmmScraper", True, "上海有色网采集器已注册(v2.10.44)"),
    ("src/采集/scrapers/registry.py", "MoaScraper", True, "农业农村部采集器已注册(v2.10.44)"),
    ("src/采集/scrapers/registry.py", "NhsaScraper", True, "国家医保局采集器已注册(v2.10.44)"),
    ("src/采集/scrapers/registry.py", "SasacScraper", True, "国资委采集器已注册(v2.10.44)"),
    ("src/配置/sources.yaml", "上海有色网", True, "上海有色网已启用(v2.10.44)"),
    ("src/配置/sources.yaml", "农业农村部", True, "农业农村部已启用(v2.10.44)"),
    ("src/配置/sources.yaml", "国家医保局", True, "国家医保局已启用(v2.10.44)"),
    ("src/配置/sources.yaml", "国资委", True, "国资委已启用(v2.10.44)"),
    # ── v2.10.45：第六批加源（行业垂直价格源：我的钢铁网 + 隆众资讯 + 生意社）──
    ("src/工具/source_ids.py", '"mysteel"', True, "源清单唯一真相·含我的钢铁网(v2.10.45)"),
    ("src/工具/source_ids.py", '"oilchem"', True, "源清单唯一真相·含隆众资讯(v2.10.45)"),
    ("src/工具/source_ids.py", '"100ppi"', True, "源清单唯一真相·含生意社(v2.10.45)"),
    ("src/采集/scrapers/registry.py", "MysteelScraper", True, "我的钢铁网采集器已注册(v2.10.45)"),
    ("src/采集/scrapers/registry.py", "OilchemScraper", True, "隆众资讯采集器已注册(v2.10.45)"),
    ("src/采集/scrapers/registry.py", "PpiScraper", True, "生意社采集器已注册(v2.10.45)"),
    ("src/配置/sources.yaml", "我的钢铁网", True, "我的钢铁网已启用(v2.10.45)"),
    ("src/配置/sources.yaml", "隆众资讯", True, "隆众资讯已启用(v2.10.45)"),
    ("src/配置/sources.yaml", "生意社", True, "生意社已启用(v2.10.45)"),
    # ── v2.10.46：第七批加源（金十启用 + 财新网 + 国家外汇管理局 + 交通运输部 + 生态环境部）──
    ("src/工具/source_ids.py", '"jin10"', True, "源清单唯一真相·含金十数据(v2.10.46)"),
    ("src/工具/source_ids.py", '"caixin"', True, "源清单唯一真相·含财新网(v2.10.46)"),
    ("src/工具/source_ids.py", '"safe"', True, "源清单唯一真相·含国家外汇管理局(v2.10.46)"),
    ("src/工具/source_ids.py", '"mot"', True, "源清单唯一真相·含交通运输部(v2.10.46)"),
    ("src/工具/source_ids.py", '"mee"', True, "源清单唯一真相·含生态环境部(v2.10.46)"),
    ("src/采集/scrapers/registry.py", "Jin10Scraper", True, "金十数据采集器已注册(v2.10.46)"),
    ("src/采集/scrapers/registry.py", "CaixinScraper", True, "财新网采集器已注册(v2.10.46)"),
    ("src/采集/scrapers/registry.py", "SafeScraper", True, "国家外汇管理局采集器已注册(v2.10.46)"),
    ("src/采集/scrapers/registry.py", "MotScraper", True, "交通运输部采集器已注册(v2.10.46)"),
    ("src/采集/scrapers/registry.py", "MeeScraper", True, "生态环境部采集器已注册(v2.10.46)"),
    ("src/配置/sources.yaml", "财新网", True, "财新网已启用(v2.10.46)"),
    ("src/配置/sources.yaml", "国家外汇管理局", True, "国家外汇管理局已启用(v2.10.46)"),
    ("src/配置/sources.yaml", "交通运输部", True, "交通运输部已启用(v2.10.46)"),
    ("src/配置/sources.yaml", "生态环境部", True, "生态环境部已启用(v2.10.46)"),
    # ── v2.10.47：第八批加源（经济观察网 + 米内网 + 国家粮食和物资储备局 + 水利部）──
    ("src/工具/source_ids.py", '"eeo"', True, "源清单唯一真相·含经济观察网(v2.10.47)"),
    ("src/工具/source_ids.py", '"menet"', True, "源清单唯一真相·含米内网(v2.10.47)"),
    ("src/工具/source_ids.py", '"lswz"', True, "源清单唯一真相·含国家粮食和物资储备局(v2.10.47)"),
    ("src/工具/source_ids.py", '"mwr"', True, "源清单唯一真相·含水利部(v2.10.47)"),
    ("src/采集/scrapers/registry.py", "EeoScraper", True, "经济观察网采集器已注册(v2.10.47)"),
    ("src/采集/scrapers/registry.py", "MenetScraper", True, "米内网采集器已注册(v2.10.47)"),
    ("src/采集/scrapers/registry.py", "LswzScraper", True, "国家粮食和物资储备局采集器已注册(v2.10.47)"),
    ("src/采集/scrapers/registry.py", "MwrScraper", True, "水利部采集器已注册(v2.10.47)"),
    ("src/配置/sources.yaml", "经济观察网", True, "经济观察网已启用(v2.10.47)"),
    ("src/配置/sources.yaml", "米内网", True, "米内网已启用(v2.10.47)"),
    ("src/配置/sources.yaml", "国家粮食和物资储备局", True, "国家粮食和物资储备局已启用(v2.10.47)"),
    ("src/配置/sources.yaml", "水利部", True, "水利部已启用(v2.10.47)"),
    # ── v2.10.48：第九批加源（经济参考报 + 财经网 + 中国经济网 + 国家知识产权局 + 国家铁路局 + 中国电力报）──
    ("src/工具/source_ids.py", '"jjckb"', True, "源清单唯一真相·含经济参考报(v2.10.48)"),
    ("src/工具/source_ids.py", '"caijing"', True, "源清单唯一真相·含财经网(v2.10.48)"),
    ("src/工具/source_ids.py", '"ce"', True, "源清单唯一真相·含中国经济网(v2.10.48)"),
    ("src/工具/source_ids.py", '"cnipa"', True, "源清单唯一真相·含国家知识产权局(v2.10.48)"),
    ("src/工具/source_ids.py", '"nra"', True, "源清单唯一真相·含国家铁路局(v2.10.48)"),
    ("src/工具/source_ids.py", '"cpnn"', True, "源清单唯一真相·含中国电力报(v2.10.48)"),
    ("src/采集/scrapers/registry.py", "JjckbScraper", True, "经济参考报采集器已注册(v2.10.48)"),
    ("src/采集/scrapers/registry.py", "CaijingScraper", True, "财经网采集器已注册(v2.10.48)"),
    ("src/采集/scrapers/registry.py", "CeScraper", True, "中国经济网采集器已注册(v2.10.48)"),
    ("src/采集/scrapers/registry.py", "CnipaScraper", True, "国家知识产权局采集器已注册(v2.10.48)"),
    ("src/采集/scrapers/registry.py", "NraScraper", True, "国家铁路局采集器已注册(v2.10.48)"),
    ("src/采集/scrapers/registry.py", "CpnnScraper", True, "中国电力报采集器已注册(v2.10.48)"),
    ("src/配置/sources.yaml", "经济参考报", True, "经济参考报已启用(v2.10.48)"),
    ("src/配置/sources.yaml", "财经网", True, "财经网已启用(v2.10.48)"),
    ("src/配置/sources.yaml", "中国经济网", True, "中国经济网已启用(v2.10.48)"),
    ("src/配置/sources.yaml", "国家知识产权局", True, "国家知识产权局已启用(v2.10.48)"),
    ("src/配置/sources.yaml", "国家铁路局", True, "国家铁路局已启用(v2.10.48)"),
    ("src/配置/sources.yaml", "中国电力报", True, "中国电力报已启用(v2.10.48)"),
    # ── v2.10.49：第十批加源（北京商报 + 中国电子报 + 中国医药报 + 国家中医药管理局 + 国家林草局）──
    ("src/工具/source_ids.py", '"bjbusiness"', True, "源清单唯一真相·含北京商报(v2.10.49)"),
    ("src/工具/source_ids.py", '"cena"', True, "源清单唯一真相·含中国电子报(v2.10.49)"),
    ("src/工具/source_ids.py", '"cnpharm"', True, "源清单唯一真相·含中国医药报(v2.10.49)"),
    ("src/工具/source_ids.py", '"natcm"', True, "源清单唯一真相·含国家中医药管理局(v2.10.49)"),
    ("src/工具/source_ids.py", '"forestry"', True, "源清单唯一真相·含国家林草局(v2.10.49)"),
    ("src/采集/scrapers/registry.py", "BjbusinessScraper", True, "北京商报采集器已注册(v2.10.49)"),
    ("src/采集/scrapers/registry.py", "CenaScraper", True, "中国电子报采集器已注册(v2.10.49)"),
    ("src/采集/scrapers/registry.py", "CnpharmScraper", True, "中国医药报采集器已注册(v2.10.49)"),
    ("src/采集/scrapers/registry.py", "NatcmScraper", True, "国家中医药管理局采集器已注册(v2.10.49)"),
    ("src/采集/scrapers/registry.py", "ForestryScraper", True, "国家林草局采集器已注册(v2.10.49)"),
    ("src/配置/sources.yaml", "北京商报", True, "北京商报已启用(v2.10.49)"),
    ("src/配置/sources.yaml", "中国电子报", True, "中国电子报已启用(v2.10.49)"),
    ("src/配置/sources.yaml", "中国医药报", True, "中国医药报已启用(v2.10.49)"),
    ("src/配置/sources.yaml", "国家中医药管理局", True, "国家中医药管理局已启用(v2.10.49)"),
    ("src/配置/sources.yaml", "国家林草局", True, "国家林草局已启用(v2.10.49)"),
    # ── v2.10.50：第十一批加源（投中网 + 中国纺织经济信息网）──
    ("src/工具/source_ids.py", '"chinaventure"', True, "源清单唯一真相·含投中网(v2.10.50)"),
    ("src/工具/source_ids.py", '"ctei"', True, "源清单唯一真相·含中国纺织经济信息网(v2.10.50)"),
    ("src/采集/scrapers/registry.py", "ChinaventureScraper", True, "投中网采集器已注册(v2.10.50)"),
    ("src/采集/scrapers/registry.py", "CteiScraper", True, "中国纺织经济信息网采集器已注册(v2.10.50)"),
    ("src/配置/sources.yaml", "投中网", True, "投中网已启用(v2.10.50)"),
    ("src/配置/sources.yaml", "中国纺织经济信息网", True, "中国纺织经济信息网已启用(v2.10.50)"),
    # ── v2.10.51：看板消息源显示「在线/总」（左总 2026-10-17："*/总的 这样样式，能看出是不是全部在线"）──
    ("src/展示/api/schemas.py", "sources_ok", True, "看板源总数·schemas(v2.10.51)"),
    ("src/展示/api/routes/stats.py", "sources_ok += 1", True, "看板源状态·查 scraping_log(v2.10.51)"),
    ("src/展示/api/routes/dashboard.py", "_se.textContent=_ok+'/'+_t", True, "看板源显示 在线/总(v2.10.51)"),
    # ── v2.9.56：深翻页补全（8:40 盘前 + 开机；gap-aware 只补空档）──
    ("src/调度/orchestrator.py", "async def _run_backfill(", True, "深翻页补全方法(v2.9.56)"),
    ("src/调度/orchestrator.py", "async def _backfill_until(", True, "gap-aware 补全目标(v2.9.56)"),
    ("src/调度/orchestrator.py", "id=\"preopen_backfill\"", True, "8:40 盘前补全任务(v2.9.56)"),
    ("src/调度/orchestrator.py", "_backfill_task", True, "9:00 扫描等待补全(v2.9.56)"),
    ("src/采集/scrapers/cls.py", "v1/roll/get_roll_list", True, "cls 深翻页换 v1/roll 接口(v2.9.56)"),
    ("src/采集/scrapers/eastmoney.py", "deep_until", True, "东财支持深翻页(v2.9.56)"),
    ("src/采集/scrapers/ths.py", "deep_until", True, "同花顺支持深翻页(v2.9.56)"),
    ("src/采集/scrapers/wallstreetcn.py", "deep_until", True, "见闻支持深翻页(v2.9.56)"),
    # ── v2.9.56 补：任意时段开机都补全 + 开机补做模拟盘结算 ──
    #   （左总 2026-10-02 追问"9点/9点半/10点/下午/晚上打开怎么办"时查出的两个洞）
    ("src/调度/orchestrator.py", "（补回隔夜窗口供 morning 补推）", True, "盘中开机也深翻页补全(v2.9.56)"),
    ("src/调度/orchestrator.py", "def catchup_plan(", True, "开机方案可测函数(v2.9.56)"),
    ("src/调度/orchestrator.py", "_sim_settle_catchup", True, "开机补做模拟盘结算(v2.9.56)"),
    # 单飞保护：8:40 定时任务与开机追补在"8:40~9:00 开机"时会撞车 → 防请求翻倍
    ("src/调度/orchestrator.py", "深翻页补全已在运行，跳过本次", True, "补全单飞保护(v2.9.56)"),
    # 深翻页页间隔放慢到 1s/页（像人工翻页，降低"机器味"）
    ("src/采集/scrapers/base.py", "def page_sleep(", True, "深翻页页间隔自适应(v2.9.56)"),
    ("src/采集/scrapers/cls.py", "self.page_sleep()", True, "cls 页间隔走自适应(v2.9.56)"),
    ("src/采集/scrapers/sina.py", "self.page_sleep()", True, "sina 页间隔走自适应(v2.9.56)"),
    ("src/采集/scrapers/eastmoney.py", "self.page_sleep()", True, "东财页间隔走自适应(v2.9.56)"),
    ("src/采集/scrapers/ths.py", "self.page_sleep()", True, "同花顺页间隔走自适应(v2.9.56)"),
    ("src/采集/scrapers/wallstreetcn.py", "self.page_sleep()", True, "见闻页间隔走自适应(v2.9.56)"),
    # ── 模拟盘：候选从「前 5 只」放开为「看板全部」，盘口改批量取 ──
    #   （左总 2026-10-03："短线看板的票它都应该看，看完以后根据自己的要求来卡"）
    ("模拟盘/配置.yaml", "候选上限: 0", True, "模拟盘候选=看板全部(v2.9.56)"),
    ("模拟盘/每日运行.py", 'cfg.get("候选上限"', True, "每日运行不再截断到5只(v2.9.56)"),
    ("模拟盘/引擎.py", "def snapshot_many(", True, "盘口批量取(v2.9.56)"),
    ("模拟盘/引擎.py", "_snap_all = snapshot_many(", True, "buy() 用批量盘口(v2.9.56)"),
    # ── v2.9.57：历史消息回填（回测样本不足时，把各源能回溯的历史挖回来）──
    ("工具/补历史消息.py", "async def run_one(", True, "历史回填脚本(v2.9.57)"),
    ("工具/补历史消息.py", "catchup=True", True, "回填复用生产链路(v2.9.57)"),
    # 回填要能突破 normalize 的 48h 上限，否则历史消息被静默丢光
    ("src/采集/pipeline/normalizer.py", "max_age: int | None = None", True, "normalize 支持显式时限(v2.9.57)"),
    ("src/采集/scrapers/base.py", "backfill_max_age", True, "回填时限属性(v2.9.57)"),
    # 回填起点游标：只翻缺的那段，不重翻已有的大半年
    ("src/采集/scrapers/base.py", "deep_start_ts", True, "回填起点属性(v2.9.57)"),
    ("src/采集/scrapers/cls.py", "deep_start_ts", True, "cls 支持回填起点游标(v2.9.57)"),
    # ── v2.10.0：看板三列链路（消息源 → 板块 → 个股，连线上标定价档）──
    ("src/分析/核心/ai_penetration.py", "_dump_board_links", True, "看板链路落盘(v2.10.0)"),
    ("src/分析/核心/ai_penetration.py", ".board_links.json", True, "落盘文件名(v2.10.0)"),
    ("src/展示/api/routes/dashboard.py", "/api/v1/board/links", True, "看板链路接口(v2.10.0)"),
    ("src/展示/api/routes/dashboard.py", "_fallback_board_links", True, "历史快照兜底(v2.10.0)"),
    ("src/展示/api/routes/dashboard.py", "class=\"flow\"", True, "链路卡容器(v2.10.1)"),
    ("src/展示/api/routes/dashboard.py", "function renderFlow", True, "链路渲染函数(v2.10.1)"),
    ("src/展示/api/routes/dashboard.py", "零定价", True, "定价档文案(v2.10.0)"),
    # ── v2.10.1：看板重排（链路卡，去掉跨栏长连线）──
    # 🔴 v2.10.111（2026-10-21 左总"申万三级全部取消"）：删掉 4 条申万守卫
    #    （sector_hierarchy 的 SW1_BY_PREFIX / sw3_to_sw1_display / display_to_sw1 + 落盘 sw1_display）
    ("src/分析/核心/ai_penetration.py", "\"sw1_display\": _sw1d(s)", True, "板块字段透传(v2.10.111)"),
    ("src/展示/api/routes/dashboard.py", "chain-body", True, "链路卡布局(v2.10.1)"),
    ("src/展示/api/routes/dashboard.py", "sw1-block", True, "按一级分组(v2.10.1)"),
    ("src/展示/api/routes/dashboard.py", "m-hide", True, "消息折叠(v2.10.1)"),
    # ── v2.10.2：个股补实时行情（涨跌幅/开盘缺口）+ 正文字号放大 ──
    ("src/展示/api/routes/dashboard.py", "_attach_quotes", True, "个股补涨跌幅(v2.10.2)"),
    ("src/展示/api/routes/dashboard.py", "class=\"pct ", True, "涨跌幅列(v2.10.2)"),
    ("src/展示/api/routes/dashboard.py", "pnl-up", True, "涨=红(v2.10.2)"),
    ("src/展示/api/routes/dashboard.py", "pnl-dn", True, "跌=绿(v2.10.2)"),
    # ── v2.10.3：个股行中间加「迷你分时图」 ──
    ("src/工具/intraday.py", "intraday_sparks", True, "分时取数模块(v2.10.3)"),
    ("src/工具/intraday.py", "minute/query", True, "腾讯分时接口(v2.10.3)"),
    ("src/展示/api/routes/dashboard.py", "_attach_sparks", True, "看板补分时(v2.10.3)"),
    ("src/展示/api/routes/dashboard.py", "function sparkSVG", True, "迷你分时图(v2.10.3)"),
    ("src/展示/api/routes/dashboard.py", "spk", True, "分时图样式(v2.10.3)"),
    ("src/展示/api/routes/dashboard.py", "m-extra", True, "消息可展开/收起(v2.10.4)"),
    ("src/展示/api/routes/dashboard.py", "受益个股", True, "文案专业化(v2.10.4)"),
    # ── v2.10.6：指数条 + 顶栏统计 + 统一刻度 + 开盘缺口 + 强度 + 可点胶囊 ──
    ("src/工具/intraday.py", "INDEXES", True, "指数清单(v2.10.6)"),
    ("src/工具/intraday.py", "index_snapshot", True, "指数快照(v2.10.6)"),
    ("src/展示/api/routes/dashboard.py", "board/summary", True, "顶栏汇总接口(v2.10.6)"),
    ("src/展示/api/routes/dashboard.py", "function pickScale", True, "分时统一刻度(v2.10.6)"),
    ("src/展示/api/routes/dashboard.py", "function renderIndexes", True, "指数条渲染(v2.10.6)"),
    ("src/展示/api/routes/dashboard.py", "function renderSummary", True, "顶栏统计渲染(v2.10.6)"),
    ("src/展示/api/routes/dashboard.py", "class=\"gap ", True, "行内开盘缺口(v2.10.6)"),
    ("src/展示/api/routes/dashboard.py", "data-go=", True, "板块胶囊可点(v2.10.6)"),
    ("src/展示/api/routes/dashboard.py", "class=\"str\"", True, "信号强度点(v2.10.6)"),
    # ── v2.10.7：三合一总看板（/all = 外壳 + 三标签 + iframe，原三页代码不动） ──
    ("src/展示/api/routes/all_board.py", '@router.get("/all"', True, "总看板路由(v2.10.7)"),
    ("src/展示/api/routes/all_board.py", "const TABS = [", True, "三标签定义(v2.10.7)"),
    ("src/展示/api/routes/all_board.py", "createElement('iframe')", True, "iframe 外壳(v2.10.7)"),
    ("src/展示/api/server.py", "all_board.router", True, "总看板已注册(v2.10.7)"),
    # ── v2.10.8：自检 6 项（适配新看板 + 补"静默失效"盲区；全部零 token） ──
    ("src/调度/自检.py", "check_sim_settled", True, "自检:模拟盘未结算(v2.10.8)"),
    ("src/调度/自检.py", "check_launchers", True, "自检:看板入口(v2.10.8)"),
    ("src/调度/自检.py", "check_board_links", True, "自检:看板链路落盘(v2.10.8)"),
    ("src/调度/自检.py", "check_board_routes", True, "自检:看板页面探活(v2.10.8)"),
    ("src/调度/自检.py", "check_log_stale", True, "自检:日志停止写入(v2.10.8)"),
    ("src/调度/自检.py", "check_disk_space", True, "自检:磁盘空间(v2.10.8)"),
    ("src/调度/自检.py", "_ASYNC_CHECKS", True, "自检:异步检查项集合(v2.10.8)"),
    # ── v2.10.31：复盘/胜率更新检测 + 自愈（2026-10-11 左总） ──
    ("src/调度/自检.py", "check_review_stats_updated", True, "自检:复盘/胜率未更新(v2.10.31)"),
    ("src/调度/自检.py", "_heal_review_stats", True, "自检:自愈-补跑胜率(v2.10.31)"),
    # ── v2.10.35：消息看板加「链路状态筛选」按键 + 默认按重要度排序（2026-10-12 左总） ──
    ("src/展示/api/routes/news_board.py", "function selectStatus", True, "消息看板:状态筛选按键(v2.10.35)"),
    ("src/展示/api/routes/news_board.py", "curSort='importance'", True, "消息看板:默认重要度排序(v2.10.35)"),
    # v2.10.53（2026-10-15 左总"人工深筛"）：看板三按钮 → 全部 / 入选初筛 / 入选深筛；加「入选」按钮
    ("src/展示/api/routes/news_board.py", "curStatus==='f'", True, "消息看板:入选初筛筛选(v2.10.53)"),
    ("src/展示/api/routes/news_board.py", "curStatus==='d'", True, "消息看板:入选深筛筛选(v2.10.53)"),
    ("src/展示/api/routes/news_board.py", "function toggleDeepPick", True, "消息看板:人工入选按钮(v2.10.53)"),
    ("src/展示/api/routes/news_board.py", "/news-board/manual-deep", True, "消息看板:人工入选接口(v2.10.53)"),
    ("src/展示/api/routes/news_board.py", "selectStatus('out')", False, "旧'已淘汰'按钮已删(v2.10.53)"),
    ("src/展示/api/routes/news.py", ".manual_deep_news.json", True, "深筛集合=人工点选(v2.10.53)"),
    # v2.10.53：增量初筛（盘后每轮抓完判新消息 + 开机补跑靠水位线）
    ("src/分析/核心/ai_news_filter.py", "ai_news_filter_incremental", True, "增量初筛函数(v2.10.53)"),
    ("src/分析/核心/ai_news_filter.py", "_SYS_PROMPT_V6", True, "v6标尺公用常量·全量增量同尺(v2.10.53)"),
    ("src/分析/核心/ai_news_filter.py", ".filter_watermark.json", True, "增量水位线(v2.10.53)"),
    ("src/调度/orchestrator.py", "incremental_filter", True, "增量初筛定时任务(v2.10.53)"),
    # v2.10.53（2026-10-16）：增量初筛两个修正 —— ① 必须绕早盘闸门 ② 起点=隔夜窗口(上一交易日15:00)
    ("src/分析/核心/llm_client.py", "bypass_morning_block", True, "早盘闸门显式旁路(增量专用)(v2.10.53)"),
    ("src/分析/核心/llm_client.py", "_morning_block_reason(bypass=bypass_morning_block)", True, "闸门按参数放行(v2.10.53)"),
    ("src/分析/核心/ai_news_filter.py", "overnight_start_utc", True, "增量起点=隔夜窗口(非自然日)(v2.10.53)"),
    # v2.10.53：深筛停用开关（只停 AI 精读+六问打分，后面照跑）+ 人工入选→受益链
    ("src/分析/核心/ai_penetration.py", "_deep_screen_enabled", True, "深筛停用开关(v2.10.53)"),
    ("src/配置/选股策略.yaml", "深筛:", True, "深筛开关配置(v2.10.53)"),
    ("src/分析/核心/benefit_chain.py", "news_to_deep_read", True, "消息转精读格式·喂受益链(v2.10.53)"),
    ("src/分析/核心/ai_penetration.py", "news_to_deep_read(source_news)", True, "停用时原文直喂受益链(v2.10.53)"),
    ("src/分析/核心/manual_deep.py", "run_manual_benefit_chain", True, "人工入选→受益链(v2.10.53)"),
    ("src/展示/api/routes/news_board.py", "/news-board/deep-chains", True, "看板:受益链接口(v2.10.53)"),
    ("src/展示/api/routes/news_board.py", "refreshDeepChains", True, "看板:受益链区域(v2.10.53)"),

    # v2.10.54（2026-10-17 左总"我要手动点击分析才能分析 / 取消回退不了"）
    ("src/调度/orchestrator.py", "manual_benefit_chain", False, "自动受益链定时任务已删(v2.10.54)"),
    ("src/展示/api/routes/news_board.py", "news-board/deep-analyze", True, "看板:手动分析接口(v2.10.54)"),
    ("src/展示/api/routes/news_board.py", "function analyzeDeep", True, "看板:手动分析按钮(v2.10.54)"),
    ("src/分析/核心/manual_deep.py", "def drop_result", True, "取消入选→清受益链结果(v2.10.54)"),
    ("src/分析/核心/manual_deep.py", "force_ids", True, "手动分析强制重跑(v2.10.54)"),
    ("src/展示/api/routes/news.py", "manual if manual is not None", True, "深筛集合只认人工文件(v2.10.54)"),
    # v2.10.95：检查改成只匹配 `"index":`（键名），不写死变量名 ——
    # 原写 `"index": idx`，后来变量改名 `_oi`（2026-10-20），语义没变却被判红。
    ("src/分析/核心/benefit_chain.py", '"index":', True, "受益链回传输入序号·修人工深筛映射(v2.10.54)"),
    ("src/分析/核心/manual_deep.py", "dict(r) for r in rows", True, "取消息转dict·兼容sqlite3.Row(v2.10.54)"),
    ("src/分析/核心/benefit_chain.py", 'hasattr(it, "keys")', True, "news_to_deep_read兼容Row(v2.10.54)"),

    # ── v2.10.55（2026-10-17 左总"初筛优化 B+A+C"）──
    # B 初筛给分并按分排序（**规则分**：AI 打绝对分实测无区分度，64% 挤在 60-69）
    ("src/分析/核心/ai_news_filter.py", "def _rule_score", True, "初筛规则分:B(v2.10.55)"),
    # v2.10.56（左总"浅读能精准理解并打分吗"）：规则分补国际地缘/产业事件/空话降权
    ("src/分析/核心/ai_news_filter.py", "_SCORE_GEO", True, "规则分:国际地缘词(v2.10.56)"),
    ("src/分析/核心/ai_news_filter.py", "_SCORE_INDUSTRY_EVENT", True, "规则分:产业事件词(v2.10.56)"),
    ("src/分析/核心/ai_news_filter.py", "_SCORE_EMPTY_TALK", True, "规则分:空话降权(v2.10.56)"),
    ("src/分析/核心/ai_news_filter.py", "_SCORE_POLICY_DOC", True, "规则分:政策文件词(v2.10.56)"),
    ("src/分析/核心/ai_news_filter.py", "_substance = _hit_org", True, "空话判定先看有无实质词(v2.10.56)"),
    ("src/分析/核心/ai_news_filter.py", "_SCORE_TOP_ORG", True, "规则分:顶层机构词表(v2.10.55)"),
    ("src/分析/核心/ai_news_filter.py", "_SCORE_INDUSTRY", True, "规则分:全行业词表(v2.10.55)"),
    # A 同事件合并（3-gram ≥0.60 或 共享书名号/引号实体锚）
    ("src/分析/核心/ai_news_filter.py", "def _dedup_events", True, "同事件合并:A(v2.10.55)"),
    ("src/分析/核心/ai_news_filter.py", "def _title_anchors", True, "实体锚(书名号/引号)(v2.10.55)"),
    ("src/分析/核心/ai_news_filter.py", "_DEDUP_JACCARD = 0.60", True, "合并阈值0.60(v2.10.55)"),
    # 汇总/复盘类词表：v2.10.59 起**不再当入口硬拦**，只在 _rule_score 里降权（拦消息交给 AI）
    ("src/分析/核心/ai_news_filter.py", "DIGEST_KW", True, "汇总/复盘词表(仅降权,不再硬拦)(v2.10.55/59)"),
    # ══ v2.10.59（2026-10-17 左总"把涨停播报/汇总复盘这些丢消息的规则全删掉，
    #     板块标签在 AI 读完以后再打"）══
    # 入口只许有 3 道**非内容判定**：新闻源白名单 / 标题指纹去重 / 分批上限。
    ("src/分析/核心/ai_news_filter.py", "uniq = uniq[:_SINGLE_PASS_MAX]", False,
     "旧'超700截断'已删→改分批(v2.10.59)"),
    ("src/分析/核心/ai_news_filter.py", "_chunks = [uniq[i:i + _SINGLE_PASS_MAX]", True,
     "分批全判(一条不漏)(v2.10.59)"),
    ("src/分析/核心/ai_news_filter.py", 'startswith(("sector:", "stock:"))', False,
     "无标签门槛已删(10-16砍933条含5%真利好)(v2.10.59)"),
    ("src/分析/核心/ai_news_filter.py", "if any(kw in (it.title or \"\") for kw in LIMIT_BLOCK_KW)", False,
     "涨停播报硬拦已删(交AI判)(v2.10.59)"),
    ("src/分析/核心/ai_news_filter.py", 'if any(t == "cat:公司" for t in _tags_of(it))', False,
     "cat:公司硬拦已删(交AI判)(v2.10.59)"),
    ("src/分析/核心/ai_news_filter.py", "if any(kw in title for kw in LIMIT_BLOCK_KW)", False,
     "增量:涨停播报硬拦已删(v2.10.59)"),
    ("src/分析/核心/ai_news_filter.py", "if any(kw in title for kw in DIGEST_KW)", False,
     "增量:汇总复盘硬拦已删(v2.10.59)"),
    # 板块标签改成"AI 读完判为利好之后再打"（词表 extract_sectors 实测对政策消息基本失效）
    ("src/分析/核心/ai_news_filter.py", "async def tag_sectors_by_ai", True,
     "AI判完利好再打板块标签(v2.10.59)"),
    ("src/分析/核心/ai_news_filter.py", "_SYS_TAG_SECTORS", True, "打板块标签的prompt(v2.10.59)"),
    ("src/分析/核心/ai_news_filter.py", '"ai_sectors"', True, "落盘AI板块标签(v2.10.59)"),
    ("src/展示/api/schemas.py", "ai_sectors: list[str]", True, "接口透出AI板块(v2.10.59)"),
    ("src/展示/api/routes/news_board.py", "tag-ai", True, "看板金色AI板块标签(v2.10.59)"),
    # 增量版也不许再"事后剔除汇总类"（AI 判进来就算数）
    ("src/分析/核心/ai_news_filter.py", "初筛榜剔除汇总类", False, "事后剔除汇总类已删(v2.10.59)"),
    # 🔴 v2.10.59（左总"你为什么不读正文？读完呀"）：**必须读正文全文**，不许只喂摘要 60 字
    ("src/分析/核心/ai_news_filter.py", "_SNIPPET_CHARS = 400", True,
     "正文读全400字(覆盖99.1%消息)(v2.10.59)"),
    ("src/分析/核心/ai_news_filter.py", "_SINGLE_PASS_MAX = 120", True,
     "正文变长后每批降到120条(防撑爆上下文)(v2.10.59)"),
    ("src/分析/核心/ai_news_filter.py", "_BATCH_CONCURRENCY", True,
     "批次并发跑(否则17批要8分钟)(v2.10.59)"),
    ("src/分析/核心/ai_news_filter.py", "_inc_chunks", True,
     "增量也要分批(700条一次会撑爆)(v2.10.59)"),
    # ══ v2.10.71（2026-10-18 左总"不要分数，就 AI 判读，只要一个问题是或否"）══
    ("src/分析/核心/ai_news_filter.py", "def _load_prompt", True, "提示词外置:每次读txt(v2.10.61)"),
    ("src/分析/核心/ai_news_filter.py", "_PROMPT_FILE", True, "提示词文件常量(v2.10.61)"),
    ("src/分析/核心/ai_news_filter.py", "_load_prompt()", True, "判读前读txt(v2.10.61)"),
    ("src/分析/核心/ai_news_filter.py", "_SYS_PROMPT_SINGLE", True,
     "内置单问兜底(文件缺失不再静默换成v6判据)(v2.10.72)"),
    ("src/配置/初筛提示词_单问.txt", "哪个 A 股板块", True, "单问:唯一问题=能说出受益板块(v2.10.87)"),
    ("src/配置/初筛提示词_单问.txt", "已涨/已跌播报", True, "单问:板块已涨=不写(v2.10.87)"),
    ("src/配置/初筛提示词_单问.txt", "拿不准", True, "单问:拿不准=不写(v2.10.71)"),
    ("src/配置/初筛提示词_单问.txt", "禁止编造", True, "单问:禁止编造(v2.10.71)"),
    ("src/配置/初筛提示词_单问.txt", '{"keep"', True, "单问:输出只给编号(无理由无分数)(v2.10.71)"),
    # ══ v2.10.72（2026-10-18 左总"我们的新方法可以采用双跑吗"）══
    ("src/分析/核心/ai_news_filter.py", "_DOUBLE_RUN = False", True, "双跑已关(v2.10.127 左总'双问太花钱')"),
    ("src/分析/核心/ai_news_filter.py", "def _parse_keep_idx", True, "keep/v/picks 统一解析(v2.10.72)"),
    ("src/分析/核心/ai_news_filter.py", 'if _cache.get("board")', True,
     "缓存命中重放看板快照(修:9:30覆盖致档位清空)(v2.10.72)"),
    ("src/配置/初筛提示词.txt", "⛔ 已停用", True, "旧prompt带停用标记(防改错文件)(v2.10.72)"),
    # ══ v2.10.62（温度0 / 禁止编造）—— 断言已迁到单问文件，见上 ══
    # ══ v2.10.63（2026-10-17 左总"关键词筛选放初筛前面 + 读正文"）══
    ("src/分析/关键词筛选/keyword_filter.py", "def pre_filter", True,
     "关键词预筛模块存在(v2.10.63)"),
    ("src/分析/关键词筛选/keyword_filter.py", "def judge", True,
     "单条判定入口(v2.10.63)"),
    ("src/分析/关键词筛选/keyword_filter.py", '_hits(t, tb["black"])', True,
     "黑名单只匹配标题(v2.10.63)"),
    ("src/分析/关键词筛选/keyword_filter.py", 'ht = _hits(t, tb["white"])', True,
     "白名单匹配标题(v2.10.63)"),
    ("src/分析/关键词筛选/keyword_filter.py", 'hb = _hits(c, tb["white"])', True,
     "白名单匹配正文(左总要求读正文)(v2.10.63)"),
    ("src/分析/关键词筛选/keyword_filter.py", "def dedup_events", True,
     "事件级同事件合并(LCS>=8)(v2.10.63)"),
    ("src/分析/关键词筛选/keyword_filter.py", 'b["excl"] + w["excl"]', True,
     "两张表的排除词都要生效(修bug)(v2.10.63)"),
    ("src/分析/核心/ai_news_filter.py", 'pre_filter(news_items, mode="loose")', True,
     "初筛前关键词只挡利空+空壳(loose)(v2.10.68)"),
    ("src/分析/核心/ai_news_filter.py", "_KW_ENABLED", True,
     "关键词层开关存在(可随时启停)(v2.10.68)"),
    ("src/分析/核心/ai_news_filter.py", 'mode="loose"', True,
     "loose模式(只挡利空+空壳)代码保留(v2.10.68)"),
    ("src/分析/核心/manual_deep.py", "def _same_event", True,
     "受益链串行校验(v2.10.69)"),
    ("src/分析/核心/ai_news_filter.py", "增量\" + stats_line", True,
     "增量初筛前接关键词预筛(v2.10.63)"),
    ("src/采集/pipeline/body_fetcher.py", "def fetch_body", True,
     "正文补全:单条抓取(v2.10.63)"),
    ("src/采集/pipeline/body_fetcher.py", "def fill_missing", True,
     "正文补全:批量补库(v2.10.63)"),
    ("src/采集/pipeline/body_fetcher.py", "def _relevant", True,
     "正文补全:相关性校验防抓错页(v2.10.63)"),
    ("src/调度/orchestrator.py", "fill_missing(limit=150", True,
     "增量初筛前先补正文(v2.10.63)"),
    # ── v2.10.57（左总"至少要有90%以上"）：三档分级 ──
    # 🔴 关键：选股 picked 仍取**交集**（不动选股链路）；只有看板落盘用**并集 + 三档**
    ("src/分析/核心/ai_news_filter.py", "_TIER_HIGH_SCORE", True, "三档阈值:高分线(v2.10.57)"),
    ("src/分析/核心/ai_news_filter.py", "union = set(r1) | set(r2)", True, "看板用并集(v2.10.57)"),
    ("src/分析/核心/ai_news_filter.py", '"tiers"', True, "落盘三档映射(v2.10.57)"),
    ("src/分析/核心/ai_news_filter.py", '"high" if _rule_score(item) >= _TIER_HIGH_SCORE', True, "档位用规则分判(不能用AI分)(v2.10.57)"),
    ("src/展示/api/schemas.py", "tier: str | None", True, "看板字段:三档(v2.10.57)"),
    ("src/展示/api/routes/news.py", "tiers, ai_sec = _read_status_sets", True, "读三档+AI板块(v2.10.57/59)"),
    ("src/展示/api/routes/news_board.py", "news-tbadge", True, "看板三档徽章(不能用news-tier,已被旧SAB占用)(v2.10.57)"),
    ("src/展示/api/routes/news_board.py", "const _TIER=", True, "看板按档排序(v2.10.57)"),
    ("src/分析/核心/ai_news_filter.py", '"merged"', True, "落盘合并映射(v2.10.55)"),
    # C 增量最小批量（攒批恢复"对照池"，增量入选率 7.2% vs 全量 2%）
    ("src/分析/核心/ai_news_filter.py", "_INC_MIN_BATCH", True, "增量最小批量:C(v2.10.55)"),
    ("src/分析/核心/ai_news_filter.py", "def _should_wait_for_batch", True, "攒批判定:C(v2.10.55)"),
    ("src/分析/核心/ai_news_filter.py", '"last_at"', True, "水位线记判读时间(v2.10.55)"),
    # 看板展示
    ("src/展示/api/schemas.py", "merged_count", True, "看板字段:同源条数(v2.10.55)"),
    ("src/展示/api/routes/news.py", "scores, merged, tiers, ai_sec = _read_status_sets", True, "读分数+合并+三档+AI板块(v2.10.55/57/59)"),
    ("src/展示/api/routes/news_board.py", "hasScore", True, "看板按分排序(v2.10.55)"),
    ("src/展示/api/routes/news_board.py", "news-score", True, "看板分数徽章(v2.10.55)"),
    ("src/展示/api/routes/news_board.py", "另有 ", True, "看板同源提示(v2.10.55)"),

    # ── v2.10.36：早盘零 DeepSeek（2026-10-12 左总"早上全部交给你"） ──
    ("src/分析/核心/llm_client.py", "_morning_block_reason", True, "早盘闸门:拦截函数(v2.10.36)"),
    ("src/分析/核心/llm_client.py", "_MORNING_BLOCK_MODULES", True, "早盘闸门:模块名单(v2.10.36)"),
    ("src/配置/settings.py", "MORNING_LLM_BLOCK", True, "早盘闸门:开关配置(v2.10.36)"),
    ("src/调度/orchestrator.py", "hour=9, minute=15", True, "早盘扫描改9:15(v2.10.36)"),
    ("src/分析/核心/深筛交叉验证.py", "shadow_cross", True, "影子深筛走预计算(v2.10.36)"),
    ("src/调度/扫描/closing_scan.py", "push_reasons", True, "推送文案走预计算(v2.10.36)"),
    ("src/调度/orchestrator.py", "t2 >= time(9, 15)", True, "补推闸门对齐9:15(v2.10.37)"),
    # ── v2.10.132/134：盘前补全预算 + 治慢源（2026-10-22）──
    ("src/调度/orchestrator.py", "budget_sec=1800", True, "盘前补全30分钟预算(v2.10.132)"),
    ("src/调度/orchestrator.py", "hour=8, minute=35", True, "盘前补全改8:35触发(v2.10.132)"),
    ("src/调度/orchestrator.py", "_BACKFILL_SLOW_SOURCES", True, "慢源排队尾(v2.10.134)"),
    ("src/调度/orchestrator.py", "_BACKFILL_SOURCE_TIMEOUT = 60", True, "单源超时60秒(v2.10.134)"),
    ("src/调度/orchestrator.py", "self._backfill_budget = budget_sec", True, "看门狗阈值跟预算(v2.10.134)"),
    # ── v2.10.136：入选深筛面板当天收盘后自动清空 ──
    ("src/分析/核心/manual_deep.py", "def reset_today(", True, "入选深筛清空函数(v2.10.136)"),
    ("src/调度/orchestrator.py", 'id="deep_reset_daily"', True, "收盘16:00清空入选深筛(v2.10.136)"),
    # ── v2.10.140：开机补完立刻初筛 ──
    ("src/调度/orchestrator.py", "开机追补后的初筛失败", True, "补完即初筛(v2.10.140)"),
    # ── v2.10.139：建日志失败不再丢消息 ──
    ("src/调度/orchestrator.py", "log_entry = None", True, "建日志失败不丢消息(v2.10.139)"),
    ("src/调度/orchestrator.py", "if log_entry is not None:", True, "日志更新判空(v2.10.139)"),
    # ── v2.10.138：入选深筛开机补清（17点开机也能清）──
    ("src/分析/核心/manual_deep.py", "def reset_if_due(", True, "开机补清函数(v2.10.138)"),
    ("src/分析/核心/manual_deep.py", "_RESET_MARK", True, "一天只自动清一次标记(v2.10.138)"),
    ("src/调度/orchestrator.py", "reset_if_due()", True, "启动时补清入选深筛(v2.10.138)"),
    # ── v2.10.137：服务假死根因（日志同步写盘卡死主线程）──
    ("src/工具/logging_config.py", "QueueHandler", True, "日志改异步写(v2.10.137)"),
    ("src/工具/logging_config.py", "QueueListener", True, "后台线程落盘(v2.10.137)"),
    ("src/工具/logging_config.py", "if _LISTENER is not None:", True, "setup_logging幂等(v2.10.137)"),
    # ── v2.10.135：概念板块无分时 → 显示小字「概念」（2026-10-22 左总截图问"为什么没有分时图"）──
    ("src/展示/api/routes/stats.py", '"kind": "concept"', True, "板块接口标 kind=concept(v2.10.135)"),
    ("src/展示/api/routes/stats.py", '"kind": "industry"', True, "板块接口标 kind=industry(v2.10.135)"),
    ("src/展示/api/routes/dashboard.py", 'data-ctag', True, "板块卡片概念占位字(v2.10.135)"),
    # ── v2.10.38：看板卡死修复（2026-10-13 左总"短线看板又没啦"） ──
    ("src/工具/http_client.py", "_FAIL_LIMIT = 8", True, "看板:单域名熔断阈值(原_CONSEC_FAIL_LIMIT)"),
    ("src/工具/http_client.py", "_reset_client", True, "看板:重建http客户端(v2.10.38)"),
    ("src/展示/api/routes/dashboard.py", "async def _budget", True, "看板:取数时间预算(v2.10.38)"),
    ("src/展示/api/routes/dashboard.py", "asyncio.shield", True, "看板:预算不取消内部请求(v2.10.38)"),
    ("src/展示/api/routes/dashboard.py", "await _budget(check_prices_cached(codes), 3)", True, "看板:行情3s预算(缓存版)"),
    # v2.10.106（2026-10-20）：并发 6→12（150 只票 6.46s → 1.89s，原 6 秒预算被吃满）
    ("src/展示/api/routes/dashboard.py", "await _budget(intraday_sparks(codes, concurrency=12), 3)", True, "看板:分时3s预算+并发12"),
    ("src/展示/api/routes/dashboard.py", "await _budget(index_snapshot(), 5)", True, "看板:指数5s预算(v2.10.38)"),
    ("src/调度/自检.py", "await asyncio.to_thread(fn)", True, "自检:同步检查下线程(v2.10.38)"),
    ("src/调度/orchestrator.py", "await asyncio.to_thread(check_api_all)", True, "探活下线程(v2.10.38)"),
    # ── v2.10.39：消息看板板块自愈（2026-10-13 左总"消息看板上还是没有"） ──
    ("src/展示/api/routes/news_board.py", "function scheduleSecRetry", True, "消息看板:板块退避重试(v2.10.39)"),
    ("src/展示/api/routes/news_board.py", "setInterval(refreshSectors,300000)", True, "消息看板:冻结期板块慢心跳(v2.10.39)"),
    ("src/展示/api/routes/news_board.py", "if(list.length===0){scheduleSecRetry();}", True, "消息看板:空板块触发重试(v2.10.39)"),
    # ── v2.10.61（2026-10-18 左总"自检/探活/拦截AI 三类告警取消推送"）──
    #   三条"异常才推"全关微信，但检测/自愈/落盘照常 → 必须逐条守住
    ("src/调度/自检.py", "PUSH_SELFCHECK_ALERT = False", True, "自检告警不再推微信(v2.10.73)"),
    ("src/调度/orchestrator.py", "PUSH_API_ALERT = False", True, "接口探活告警不再推微信(v2.10.73)"),
    ("src/分析/核心/llm_client.py", "早盘拦截（微信推送已关闭）", True, "拦截AI告警不再推微信(v2.10.73)"),
    ("src/分析/核心/llm_client.py", "🟡 短线AI 早盘拦截 DeepSeek", False, "拦截AI微信推送已删净(v2.10.73)"),
    # ── v2.10.62（2026-10-18 左总"异常能自己修就别催我"）──
    ("src/调度/自检.py", "async def _heal_sim_settled", True, "模拟盘未结算可自愈(v2.10.73)"),
    ("src/调度/自检.py", 'if name == "sim_settled"', True, "自愈已挂到 sim_settled(v2.10.73)"),
    # ── v2.10.74（2026-10-18 左总"早盘选股删了，不要推微信"）──
    #   选股照跑（模拟盘/看板依赖快照），只关微信推送；必须 return True 防反复补推
    ("../微信推送/推送控制器.py", "PUSH_MORNING_SCAN = False", True, "早盘选股不推微信(v2.10.74)"),
    ("src/调度/扫描/closing_scan.py", "from 推送控制器 import push_sab_scan as _push_sab_scan", True,
     "选股仍照跑(只关推送)(v2.10.74)"),
    # ── v2.10.75（2026-10-18 左总"人工入选并分析的同时就把股票选出来"）──
    ("src/分析/核心/manual_deep.py", "async def refresh_picks_from_manual", True, "人工分析后立刻出票"),
    ("src/分析/核心/manual_deep.py", "asyncio.create_task(refresh_picks_from_manual())", True,
     "分析落盘后自动触发出票"),
    ("src/分析/核心/ai_penetration.py", "async def picks_from_chains", True, "受益链直出票入口"),
    ("src/分析/核心/llm_client.py", "def manual_pass", True, "人工触发放行早盘闸门"),
    ("src/调度/orchestrator.py", "MORNING_SCAN_ENABLED = False", True, "09:15定时全量选股已停用"),
    ("src/调度/自检.py", "if not MORNING_SCAN_ENABLED", True, "空产出告警随定时扫描联动"),
    # ── v2.10.76（2026-10-18 左总"现在已经没有sab了，相关代码改改"）──
    #   取消 SAB 后 tiers 恒为空 → 旧分档记账一条都记不到（胜率断流），改为按分数序记账；
    #   人工出票成主线后也要记账，否则 performance.json / 胜率统计永远不动。
    ("src/调度/扫描/closing_scan.py", "for p in ranked[:_show_limit]", True, "取消SAB:按分数记账(v2.10.76)"),
    ("src/调度/扫描/closing_scan.py", "_record_limit", False, "旧分档记账上限已删"),
    ("src/分析/核心/manual_deep.py", '"人工分析"', True, "人工出票也记账(v2.10.76)"),
    ("../胜率统计-AI/胜率更新.py", "def rebuild_matrix_sheet", True, "矩阵重建:日期+总胜率"),
    ("../胜率统计-AI/胜率更新.py", "WIN_RATE_COLUMNS", False, "S/A/B 分列已删净"),
    ("../胜率统计-AI/胜率更新.py", "os.replace(tmp_path, XLSX_PATH)", True, "保存改原子写入"),
    ("../胜率统计-AI/胜率更新.py", 'if t not in ("S", "A", "B"):', False, "旧按档位过滤已删"),
    # ── v2.10.77（2026-10-18 左总"短线看板上还是没有我已经分析出来的消息"）──
    #   人工分析原来只写股票快照、不写三列链路（_dump_board_links 只在自动选股里调）
    #   → .board_links.json 停在旧日期，总看板永远看不到人工分析结果。
    ("src/分析/核心/manual_deep.py", "_dump_board_links(chains, picks, news_items)", True,
     "人工分析补写三列链路(v2.10.77)"),
    ("src/分析/核心/manual_deep.py", 'conduction_sector"] = _p.get', True,
     "出票字段映射sector→conduction_sector(v2.10.77)"),
    # ── v2.10.78（同日）非交易日不再吞掉当天链路 ──
    ("src/展示/api/routes/dashboard.py", "先看有没有当天的 .board_links.json", True,
     "非交易日也显示当天链路(v2.10.78)"),
    # ── v2.10.79（左总"我休盘的时候才要你分析，开盘了就冻结"）──
    #   原来只要初筛快照落盘就冻结、不分时段 → 休盘点不了「分析」
    ("src/展示/api/routes/news_board.py", "news.scan_done&&(_ph==='morning'||_ph==='afternoon')", True,
     "冻结只在盘中(v2.10.79)"),
    ("src/展示/api/routes/news_board.py", "_ph0==='morning'", True,
     "盘中禁止跑分析·改为按时段判断(v2.10.79→v2.10.85)"),
    # ── v2.10.80（左总"暂时禁用深筛，停掉深筛"）──
    ("src/调度/orchestrator.py", "_SHADOW_DEEPSCREEN = False", True, "影子深筛总开关关(v2.10.80)"),
    ("src/调度/orchestrator.py", "if not _SHADOW_DEEPSCREEN:", True, "影子深筛函数早退(v2.10.80)"),
    # ── v2.10.81/82（左总"看板层还是存在" / "左侧板块栏要一起删"）──
    ("src/展示/api/routes/news_board.py", "SHOW_SECTORS_BEFORE_DEEP=false", True,
     "初筛阶段不显示任何板块(v2.10.81)"),
    ("src/展示/api/routes/news_board.py", "SHOW_SECTOR_SIDEBAR=false", True,
     "左侧热门板块侧栏关闭(v2.10.82)"),
    # ── v2.10.83（2026-10-19 左总"这个不要，太丑了，而且9点这个早没用了"）──
    ("src/展示/api/routes/dashboard.py", 'note info">✅ 实时链路', False, "删掉落盘元信息提示条(v2.10.83)"),
    ("src/展示/api/routes/stats.py", 'note = "等待9:00快照"', False, "删掉等待9点快照(v2.10.83)"),
    ("src/展示/api/routes/stats.py", "snapshot = None", True, "先查快照再看时间(v2.10.83)"),
    # ── v2.10.116（2026-10-21 左总截图"板块都是同花顺的，不用重复显示，留一个"）──
    #   同花顺只有一级板块 ⇒ 分组名 sw1_display ≡ 卡片名 name，原来渲染两遍。
    #   单板块组不再渲染 .sw1-head，板块名只由 .chain-sec 显示一次。
    ("src/展示/api/routes/dashboard.py", "const _single = v.cards.length===1;", True,
     "单板块组判定存在(v2.10.116)"),
    ("src/展示/api/routes/dashboard.py", "_single?'<span class=\"sub\">'", True,
     "统计并入卡片头(v2.10.116)"),
    ("src/展示/api/routes/dashboard.py", "if(!_single){\n      h+='<div class=\"sw1-head\"", True,
     "分组头仅多板块组渲染(v2.10.116)"),
    # ── v2.10.84（2026-10-19 左总"为什么除了第一个后面都没有显示板块"）──
    #   预计算旁路原来整批返回、不检查覆盖 → 未命中的条目 sectors 空、变成死行
    ("src/分析/核心/benefit_chain.py", "deep_read = _miss", True,
     "预计算未命中回退真跑AI(v2.10.84)"),
    ("src/分析/核心/benefit_chain.py", "out = out + _pre_hit", True,
     "预计算命中与AI结果合并(v2.10.84)"),
    ("src/展示/api/routes/news_board.py", "_secArr", True,
     "板块为空也显示可重试(v2.10.84)"),
    ("src/展示/api/routes/news_board.py", "_ph0=getMarketPhase", True,
     "分析按钮按时段判断(盘前可点)(v2.10.85)"),
    # ── v2.10.86（2026-10-19 左总"南京世界AI大会开幕都不算利好吗？你要想办法去优化"）──
    #   ① 提示词：会议/大会不再一律排除，改成"能不能说出会涨的板块"
    #   ② 新源：量子位（AI/机器人/世界模型垂直媒体）—— 全国财经快讯不报这类会
    ("src/配置/初筛提示词_单问.txt", "产业大会 / 重要展会 / 行业峰会", True,
     "产业大会算利好(需能说出板块)(v2.10.87)"),
    ("src/配置/初筛提示词_单问.txt", "产业级利好", True, "召回版:产业级利好就写(v2.10.87)"),
    ("src/配置/初筛提示词_单问.txt", "物理AI与世界模型大会", True,
     "产业大会正例写进提示词(v2.10.86)"),
    ("src/采集/scrapers/qbitai.py", "class QbitaiScraper", True, "量子位抓取器(v2.10.86)"),
    ("src/采集/scrapers/registry.py", "QbitaiScraper", True, "量子位已注册(v2.10.86)"),
    ("src/配置/sources.yaml", "qbitai:", True, "量子位源配置(v2.10.86)"),
    ("src/展示/api/routes/news_board.py", "if(frozen){ alert", False,
     "旧frozen拦截已删(v2.10.85)"),
]

# ── ② 已知被删除的符号 ──
DEAD_SYMBOLS = ["has_stock_tags", "is_actionable", "_record_stock_picks", "_refine_picks"]

# 注释里出现这些词是正常的（说明性注释），不算残留引用
COMMENT_OK = ("#", "已删", "已下线", "已取消", "已停用", "去掉死导入", "历史字段")


def sec(t):
    print("\n" + "=" * 68)
    print(t)
    print("=" * 68)


def main():
    fails = 0

    sec("① 全模块导入检查")
    ok = 0
    bad = []
    for f in sorted((ROOT / "src").rglob("*.py")):
        rel = str(f.relative_to(ROOT)).replace("\\", "/")
        if "__pycache__" in rel or rel.endswith("__init__.py"):
            continue
        mod = rel[:-3].replace("/", ".")
        try:
            importlib.import_module(mod)
            ok += 1
        except Exception as e:
            bad.append((mod, type(e).__name__, str(e)[:140]))
    print(f"成功 {ok} / 失败 {len(bad)}")
    for m, t, e in bad:
        print(f"  ❌ {m}\n     {t}: {e}")
    fails += len(bad)

    sec("② 已删除符号的残留引用")
    for sym in DEAD_SYMBOLS:
        hits = []
        for f in (ROOT / "src").rglob("*.py"):
            if "__pycache__" in str(f):
                continue
            try:
                for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                    if sym in line and not any(c in line for c in COMMENT_OK):
                        hits.append(f"{f.relative_to(ROOT)}:{i}")
            except Exception:
                pass
        if hits:
            print(f"  ⚠️ {sym}: {len(hits)} 处 → {hits[:3]}")
            fails += len(hits)
        else:
            print(f"  ✅ {sym} 干净")

    sec("③ 关键改动是否在位")
    for path, key, should, desc in KEY_CHECKS:
        try:
            txt = (ROOT / path).read_text(encoding="utf-8")
        except Exception as e:
            print(f"  ❓ {path}: 读不到（{e}）")
            fails += 1
            continue
        has = key in txt
        if has == should:
            print(f"  ✅ {desc:<22} {path}")
        else:
            print(f"  ❌ {desc:<22} {path}  （{'应有' if should else '应已删除'}: {key[:40]}）")
            fails += 1

    if CHECK_API:
        sec("④ 接口冒烟（需服务在 8000）")
        for u in ("/api/v1/health", "/", "/news-board", "/sim", "/all",
                  "/api/v1/stats/hot_sectors", "/api/v1/stats/dashboard",
                  # 🔴 v2.10.38：这两个是「短线看板 / 消息看板板块」的唯一数据源，
                  #   2026-10-13 卡死 25~35 秒导致看板全空 —— 必须纳入冒烟。
                  "/api/v1/board/links", "/api/v1/board/summary"):
            try:
                # ⚠️ timeout 必须给足（25s）：服务刚重启时会跑「开机追补」
                #   （补抓消息 + 结算716条 + 刷新胜率矩阵，实测约 80 秒），
                #   8 秒会撞上这个重活 → 接口明明正常却误报 TimeoutError（2026-09-23 踩过）。
                code = urllib.request.urlopen(f"http://127.0.0.1:8000{u}", timeout=25).status
                print(f"  {'✅' if code == 200 else '⚠️'} {u} → {code}")
            except Exception as e:
                print(f"  ❌ {u} → {type(e).__name__}")
                fails += 1

    print("\n" + "=" * 68)
    print(f"{'✅ 回查通过，可以放心' if fails == 0 else f'🔴 有 {fails} 项异常，先别提交/推送'}")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
