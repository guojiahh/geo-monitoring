"""Conservative final-answer checks, independent of brand exposure and scoring.

No answer rewriting: suspicious process/tool text is rejected with evidence so
the caller can complete the same request or mark it failed. Search candidates
are permitted and no citation is required. Short substantive refusals are valid.
"""
import hashlib
import json
import re


QUALITY_VERSION = "final-answer-v2"
_PROTOCOL = re.compile(
    r"<\s*/?\s*(?:function_calls|tool_calls?|invoke|parameter)\b|"
    r"<\s*Parameter\s+name\s*=|[<｜|]DSML[｜|>]|:ml-search\s*\[",
    re.IGNORECASE)
_PLAN = re.compile(
    r"(?:让我(?:再|先|继续|重新|最后)?(?:搜索|搜一下|查一下|查证|确认|整理)|"
    r"我(?:需要|应该|决定|会|将)(?:确保|给出|搜索|搜|查|回答|直接回答|组织|说明|用|再|继续|核实)|"
    r"让我组织回答结构|我先基于已有搜索结果)")
_ONLY_SEARCH = re.compile(
    r"^(?:好的[，,。\s]*)?(?:让我|我(?:再|先|会|将|需要|要|继续))"
    r"[\s\S]{0,100}?(?:搜索|检索|搜一下|查一下|再查|再搜)")
_SUBSTANTIVE_LIMITATION = re.compile(
    r"(?:无法确认|不能确认|不确定|没有找到|未找到|证据不足|缺乏证据|"
    r"没有足够|无法核实|不能核实|无法联网|不能联网|暂无可靠|尚无可靠)")

# Keys affecting generated content or search budget. Operational scheduling,
# credentials, scoring weights and labels intentionally do not invalidate cache.
_GENERATION_KEYS = (
    "provider", "model", "base_url", "native_api_url", "api_format",
    "web_search", "search_strategy", "search_source", "search_options",
    "thinking", "reasoning_effort", "max_tokens", "max_completion_tokens",
    "temperature", "top_p", "seed", "frequency_penalty", "presence_penalty",
    "tools", "tool_choice", "forced_search", "search_max_rounds",
    "max_search_calls", "max_search_calls_per_round", "finalize_retries",
    "finalization_instruction", "finalization_mode", "final_max_tokens", "final_thinking",
)


class AnswerQualityError(RuntimeError):
    def __init__(self, issues, record=None):
        self.issues = list(issues)
        self.answer_quality = list(issues)
        self.record = record
        super().__init__("最终答复质量检查失败：" + "; ".join(self.issues))


def inspect_answer(answer_text):
    """Return deterministic issue codes; does not judge facts or recommendations."""
    if not isinstance(answer_text, str) or not answer_text.strip():
        return ["empty_answer"]
    text = answer_text.strip()
    issues = []
    if _PROTOCOL.search(text):
        issues.append("tool_protocol_in_answer")
    if text.count("\ufe0f") > max(30, len(text) // 100):
        issues.append("excessive_variation_selectors")
    # Do not reject Markdown rules/table borders or ordinary punctuation runs.
    if re.search(r"([^\s\W_])\1{31,}", text, re.UNICODE):
        issues.append("repeated_character_loop")
    plans = list(_PLAN.finditer(text))
    if len(plans) >= 4:
        issues.append("repeated_process_planning")
    if (len(text) <= 300 and _ONLY_SEARCH.search(text)
            and not _SUBSTANTIVE_LIMITATION.search(text)):
        issues.append("search_plan_without_final_answer")
    return issues


def require_answer(answer_text):
    issues = inspect_answer(answer_text)
    if issues:
        raise AnswerQualityError(issues)


def validate_record(record, platform=None):
    """Check normalized final text and observable completion markers.

    Historical records without a completion marker remain inspectable. Cache
    identity is checked separately by collect, including collection_signature.
    """
    if not isinstance(record, dict):
        return ["invalid_record"]
    norm = record.get("normalized")
    answer = norm.get("answer_text") if isinstance(norm, dict) else None
    issues = inspect_answer(answer)
    raw = record.get("provider_response") or {}
    if isinstance(raw, dict):
        if raw.get("status") == "incomplete":
            issues.append("incomplete_response")
        output = raw.get("output") if isinstance(raw.get("output"), dict) else raw
        for choice in output.get("choices") or []:
            if isinstance(choice, dict):
                finish = choice.get("finish_reason")
                if finish == "length":
                    issues.append("truncated_response")
                elif finish in ("tool_calls", "function_call"):
                    issues.append("unfinished_tool_call")
                message = choice.get("message") or {}
                if isinstance(message, dict) and (message.get("tool_calls") or message.get("function_call")):
                    issues.append("unresolved_tool_calls")
        if raw.get("moonshot_stream_done") is False:
            issues.append("incomplete_stream")
    return list(dict.fromkeys(issues))


def collection_signature(platform):
    """Stable generation identity; contains no key, account or scheduling state."""
    values = {k: platform[k] for k in _GENERATION_KEYS if k in platform}
    values.setdefault("provider", "ark")
    values.setdefault("web_search", True)
    data = {"schema": QUALITY_VERSION, "generation": values}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":")).encode()).hexdigest()
