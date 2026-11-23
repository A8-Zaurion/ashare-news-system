# 单点穿透式验证 — 改造进度

## 改造范围

2026-07-29：将整个系统的验证范式从"多源比对式验证"改为"单点穿透式验证"。

## 核心变化

### 理念
- **旧**："别的源也报了"→ 消息可信 → 推A级
- **新**："这条消息本身能被逻辑穿透"→ 值得交易 → 推

### 六个追问
1. 改变了什么？2. 变化幅度？3. 谁直接受益？4. 落地周期？5. 市场定价了多少？6. 逻辑有没有漏洞？

### 多源角色变化
从"交叉确认"变为"图景拼接"——各源独立穿透后拼成完整产业链逻辑。

## 已改文件

### 记忆文件
- [x] 新建 `2026-07-29-single-point-penetration.md`
- [x] 更新 `duanxian-system.md`
- [x] 更新 `news-strength-framework.md`
- [x] 更新 `ai-signal-quality.md`
- [x] 更新 `MEMORY.md` 索引

### 系统代码
- [x] `AGENTS.md` — SABC分级定义、数据流、P7、推送节奏
- [x] `src/analysis/news_tier.py` — 废弃 min_sources_for_tier()
- [x] `src/analysis/news_strength.py` — 移除 source_count 参数，维度7改为消息自身关联度
- [x] `src/analysis/signal_quality.py` — 注释标注
- [x] `src/scheduler/orchestrator.py` — 移除 confirmed_by/交叉验证/多源确认相关文字
- [x] `src/scheduler/intraday_picks.py` — 移除 min_sources_for_tier 门槛，降低回退门槛
- [x] `src/scheduler/closing_scan.py` — 移除 2源硬门槛，S/A档描述改为单点穿透
- [x] `src/scheduler/morning_brief.py` — 三档描述改为逻辑穿透
- [x] `src/scheduler/auction_scan.py` — 移除 2源硬门槛
- [x] `src/scheduler/evening_review.py` — 改进建议文字
- [x] `src/analysis/pattern_matcher.py` — 选股门槛描述

## 验证
- [x] Python import 全部通过
- [x] evaluate_strength() 不传 source_count 正常工作
- [x] 维度7从消息自身关联度打分（stock_count + sector_count + importance）
