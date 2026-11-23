"""
LLM 客户端 — OpenAI 兼容接口。

支持 DeepSeek / Qwen / OpenAI / 本地模型等任何兼容接口。
"""

import inspect
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from openai import AsyncOpenAI

from src.配置.settings import settings
from src.工具.logging_config import get_logger

logger = get_logger(__name__)


# ══════════════════════════════════════════════════════════════════════
# v2.10.27（2026-10-10 左总："token 花的钱太多了"）：**token 记账**
# ──────────────────────────────────────────────────────────────────────
# 背景：本客户端原来只记「耗时 + 输出字符数」，**没有 token 数** ⇒
#   "钱花在哪一步"完全没有数据，砍哪个都是拍脑袋。
# 本段把每次调用的 prompt/completion tokens 追加写 `日志/llm_tokens.jsonl`
# （一行一条），`tag` 记调用来源模块（如 `src.分析.核心.benefit_chain`），
# 事后可直接按环节汇总算出「哪一步最贵」。
#
# 🔑 三条约束：
#   ① **只追加记录，不改任何调用行为**（返回值/异常语义完全不变）；
#   ② 写失败静默忽略 —— 记账绝不能影响主流程；
#   ③ 不依赖调用方传参（用调用栈推 tag），所以**不用改动任何调用点**。
# ══════════════════════════════════════════════════════════════════════
_TOKEN_LOG = Path(settings.LOG_DIR) / "llm_tokens.jsonl"


def _caller_tag() -> str:
    """向上找第一个 `src.*` 调用者模块名（不依赖调用方显式传参）。"""
    try:
        for fr in inspect.stack()[2:9]:
            mod = inspect.getmodule(fr.frame)
            name = getattr(mod, "__name__", "") or ""
            if name.startswith("src."):
                return name
    except Exception:
        pass
    return "?"


def _log_usage(tag: str, model: str, usage, elapsed_ms: int, out_chars: int) -> None:
    """把一次调用的 token 用量追加到 jsonl（失败静默）。"""
    try:
        rec = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "date": datetime.now().strftime("%Y-%m-%d"),
            "tag": tag,
            "model": model,
            "prompt_tokens": int(getattr(usage, "prompt_tokens", 0) or 0),
            "completion_tokens": int(getattr(usage, "completion_tokens", 0) or 0),
            "total_tokens": int(getattr(usage, "total_tokens", 0) or 0),
            "ms": elapsed_ms,
            "out_chars": out_chars,
        }
        with open(_TOKEN_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════════
# v2.10.36（2026-10-12 左总："早上全部交给你，不要用任何 DeepSeek 的额度"）
#        早盘**选股链路**禁用 DeepSeek —— 未命中预计算就拦截，绝不烧钱。
# ──────────────────────────────────────────────────────────────────────
# 背景：早盘链路（初筛/精读/受益链/六问/板块推荐）已全部接 AI 预计算
#   （`.ai_precomputed.json`，由 WorkBuddy 每日 8:45 定时预判）。
#   但原设计"读不到就回退 DeepSeek" ⇒ 2026-10-12 预计算没赶上 9:00，
#   服务全线回退，白烧约 24 万 tokens。左总定案：早盘一律不碰 DeepSeek。
# 策略：**按调用方模块白名单**拦截（不做一刀切），因为这些模块的 AI 判断
#   已由预计算覆盖；采集打标签（分析.质控 moderate/deep）与盘后复盘不在名单内，
#   照常走 DeepSeek。
# 命中条件（三条同时满足才拦）：开关开 + 工作日 + 时间落在早盘窗口 + 调用方在名单内。
# 回滚：settings.MORNING_LLM_BLOCK = False，或删本段 + 两处调用。
# ══════════════════════════════════════════════════════════════════════
_MORNING_BLOCK_MODULES = (
    "src.分析.核心.ai_news_filter",      # 初筛
    "src.分析.核心.news_deep_read",      # 精读
    "src.分析.核心.benefit_chain",       # 受益链
    "src.分析.核心.ai_penetration",      # 六问定档 / 板块挑股
    "src.分析.核心.sector_recommender",  # 板块推荐 / 打分
    "src.分析.核心.深筛交叉验证",         # 9:35 影子深筛
    "src.调度.扫描.closing_scan",        # 推送理由
    "src.调度.扫描.intraday_picks",      # 盘中选股
)
_BLOCK_LOG = Path(settings.LOG_DIR) / "llm_blocked.jsonl"
_block_alerted: set = set()

# ── v2.10.75（2026-10-18 左总"人工入选并分析的同时就把股票选出来"）────────
#   左总的选题窗口：**上一交易日收盘 → 次日 09:15 之前**（"9:15 股价就开始变了"）。
#   晚上做本来就不在闸门时段；只有次日 08:00~09:40 补做的那几条会被拦。
#   ⇒ 人工**亲手点**的分析/选股放行 DeepSeek（量极小，一天几条）；
#     定时自动跑的照旧一律拦。
#   实现用 contextvar：`run_manual_benefit_chain` 入口置 True，
#     其内 create_task 出的后台任务会自动继承该上下文 → 出票链路一起放行。
#   回滚：删本段 + `_morning_block_reason` 里的 `_MANUAL_PASS.get()` 判断。
import contextvars as _ctxvars

_MANUAL_PASS: "_ctxvars.ContextVar[bool]" = _ctxvars.ContextVar("manual_llm_pass", default=False)


def manual_pass(on: bool = True) -> None:
    """人工触发的分析/选股：在早盘闸门窗口内也放行 DeepSeek。"""
    _MANUAL_PASS.set(bool(on))



def _caller_module() -> str:
    """向上找第一个 `src.*` 调用者模块（跳过 llm_client 自身）。"""
    try:
        for fr in inspect.stack()[2:12]:
            name = getattr(inspect.getmodule(fr.frame), "__name__", "") or ""
            if name.startswith("src.") and name != __name__:
                return name
    except Exception:
        pass
    return "?"


def _morning_block_reason(bypass: bool = False) -> str | None:
    """早盘窗口 + 选股链路模块 → 返回被拦模块名；否则 None（放行）。

    v2.10.53（2026-10-16）新增 `bypass` —— **仅**给"消息看板的增量初筛"用：
      左总 8:50 开机就要看「入选初筛」标记，而闸门窗口是 08:00~09:40，
      不放行就永远判不出来（2026-10-16 08:31 实测被拦 ⇒ 入选 0 条）。
      它只做**看板标注**、不参与选股，故允许早盘调用（成本约 ¥0.05/次）。
    """
    try:
        if bypass:
            return None
        # v2.10.75：人工亲手触发的分析/选股 → 早盘也放行（见上方 manual_pass 说明）
        if _MANUAL_PASS.get():
            return None
        if not getattr(settings, "MORNING_LLM_BLOCK", False):
            return None
        now = datetime.now()
        if now.weekday() >= 5:                      # 周末不拦（无早盘）
            return None
        hm = now.strftime("%H:%M")
        if not (settings.MORNING_BLOCK_START <= hm <= settings.MORNING_BLOCK_END):
            return None
        tag = _caller_module()
        if any(tag.startswith(m) for m in _MORNING_BLOCK_MODULES):
            return tag
        return None
    except Exception:
        return None


def _alert_blocked(tag: str) -> None:
    """落一条拦截记录；同一模块当天首次 → pushplus 告警（均静默失败）。"""
    try:
        with open(_BLOCK_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts": datetime.now().isoformat(timespec="seconds"),
                "date": datetime.now().strftime("%Y-%m-%d"),
                "module": tag,
                "reason": "早盘禁调 DeepSeek（未命中预计算）",
            }, ensure_ascii=False) + "\n")
    except Exception:
        pass
    key = datetime.now().strftime("%Y-%m-%d") + "|" + tag
    if key in _block_alerted:
        return
    _block_alerted.add(key)
    # v2.10.73（2026-10-18 左总："拦截 AI 告警取消"）：
    #   拦截记录照写 日志/llm_blocked.jsonl，**不再推微信**。
    #   回滚：从 llm_client.py.bak-关告警推送 恢复下面这段 dispatch 代码。
    logger.warning(f"早盘拦截（微信推送已关闭）：模块「{tag}」未命中预计算")


class LLMClient:
    """OpenAI 兼容的 LLM 客户端。"""

    def __init__(self):
        self._clients: dict[str, AsyncOpenAI] = {}

    def _get_client(self, model: str) -> AsyncOpenAI:
        """获取或创建模型对应的客户端。"""
        if model not in self._clients:
            self._clients[model] = AsyncOpenAI(
                api_key=settings.LLM_API_KEY,
                base_url=settings.LLM_BASE_URL,
                timeout=120.0,
            )
        return self._clients[model]

    async def chat_text(
        self,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
        max_tokens: int = 1024,
        temperature: float = 0.3,
    ) -> str:
        """调用 LLM 返回纯文本输出。

        Args:
            system_prompt: 系统提示词
            user_prompt: 用户消息
            model: 模型名称，默认用 settings.LLM_MODEL_MODERATE
            max_tokens: 最大输出 token
            temperature: 温度参数

        Returns:
            LLM 回复的文本内容，失败返回空字符串
        """
        if model is None:
            model = settings.LLM_MODEL_MODERATE

        if not settings.LLM_API_KEY:
            logger.warning("LLM_API_KEY 未配置，返回空结果")
            return ""

        _blk = _morning_block_reason()
        if _blk:
            logger.error(f"🔴 早盘禁调 DeepSeek：{_blk} 未命中预计算 → 已拦截（不烧钱）")
            _alert_blocked(_blk)
            return ""

        start_time = time.monotonic()
        client = self._get_client(model)

        try:
            response = await client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=max_tokens,
                temperature=temperature,
            )

            elapsed_ms = int((time.monotonic() - start_time) * 1000)
            content = response.choices[0].message.content or ""
            logger.info(f"LLM chat_text 完成 ({elapsed_ms}ms, {len(content)}字符)")
            _log_usage(_caller_tag(), model, getattr(response, "usage", None), elapsed_ms, len(content))
            return content

        except Exception as e:
            elapsed_ms = int((time.monotonic() - start_time) * 1000)
            logger.error(f"LLM 调用失败 ({elapsed_ms}ms): {e}")
            return ""

    async def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
        max_tokens: int = 1024,
        temperature: float = 0.3,
        bypass_morning_block: bool = False,
    ) -> dict[str, Any]:
        """调用 LLM 并解析 JSON 输出。

        Args:
            system_prompt: 系统提示词
            user_prompt: 用户消息
            model: 模型名称，默认用 settings.LLM_MODEL_MODERATE
            max_tokens: 最大输出 token
            temperature: 温度参数

        Returns:
            解析后的字典，失败返回空字典
        """
        if model is None:
            model = settings.LLM_MODEL_MODERATE

        if not settings.LLM_API_KEY:
            logger.warning("LLM_API_KEY 未配置，返回空结果")
            return {}

        _blk = _morning_block_reason(bypass=bypass_morning_block)
        if _blk:
            logger.error(f"🔴 早盘禁调 DeepSeek：{_blk} 未命中预计算 → 已拦截（不烧钱）")
            _alert_blocked(_blk)
            return {}

        start_time = time.monotonic()
        client = self._get_client(model)

        # v2.9.8：失败重试一次（原来一次失败就静默 return {}，调用方分不清
        # "AI 说没有" 和 "调用挂了"）。
        # 2026-09-21 实盘事故：受益链推断要 AI 一次输出 60 条 item，输出超出
        # max_tokens 被截断 → JSON 非法 → 静默 return {} → chains=[] →
        # _merge_sector_candidates 直接返回 → **整条"板块传导"链断掉**。
        # ⚠️ v2.9.32 起路1「消息直接点名个股」已下线，这里断了就是**当天一只票都没有**——
        #    比 9/21 那次（还能靠 direct 兜出 8 只）严重得多，重试与 max_tokens 必须守住。
        # 重试可救偶发抖动；截断类问题另需调用方给足 max_tokens（benefit_chain 已同步调大）。
        last_err = ""
        for attempt in range(2):
            try:
                response = await client.chat.completions.create(
                    model=model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    max_tokens=max_tokens,
                    temperature=temperature,
                    response_format={"type": "json_object"},
                )

                content = response.choices[0].message.content or "{}"

                # 尝试解析 JSON
                result = None
                try:
                    result = json.loads(content)
                except json.JSONDecodeError:
                    # 有些模型可能不在纯 JSON 中返回，尝试提取
                    import re
                    match = re.search(r'\{.*\}', content, re.DOTALL)
                    if match:
                        try:
                            result = json.loads(match.group())
                        except json.JSONDecodeError:
                            result = None
                if result is None:
                    last_err = f"输出不是有效 JSON（长度 {len(content)}）"
                    logger.warning(
                        f"LLM 输出不是有效 JSON（第{attempt + 1}/2 次）: {content[:200]}"
                    )
                    continue

                elapsed_ms = int((time.monotonic() - start_time) * 1000)
                _log_usage(_caller_tag(), model, getattr(response, "usage", None), elapsed_ms, len(content))
                result["model_used"] = model
                result["processing_ms"] = elapsed_ms
                return result

            except Exception as e:
                last_err = f"{type(e).__name__}: {e}"
                logger.warning(f"LLM 调用失败（第{attempt + 1}/2 次）: {e}")
                continue

        elapsed_ms = int((time.monotonic() - start_time) * 1000)
        logger.error(f"LLM 调用失败 ({elapsed_ms}ms, 已重试 1 次): {last_err}")
        return {}


# 全局单例
llm_client = LLMClient()
