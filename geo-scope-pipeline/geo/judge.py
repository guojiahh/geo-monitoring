#!/usr/bin/env python3
"""W3 推荐值评审（LLM-as-judge）：模型先自建 rubric，再按 rubric 对回答口吻自评 0~1。

红线（证据链要求）：
- 本模块零网络调用——LLM 以可调用参数注入：llm(prompt: str) -> str，测试用 stub。
- 严禁编造分数：评分输出必须带 evidence_quote（回答原文逐字引用），缺证据即拒收。
"""
import json
import re

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.S)


def _scan_object(src):
    """从 src 中扫出第一个配平的 {...} 子串（处理字符串内的花括号与转义），扫不到返回 None。"""
    start = src.find("{")
    if start < 0:
        return None
    depth, in_str, esc = 0, False, False
    for i in range(start, len(src)):
        ch = src[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
    return None


def _extract_json(text):
    """容错提取 LLM 输出中的 JSON 对象：支持 Markdown 代码块包裹、前后废话。失败抛 ValueError。"""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("LLM 输出为空，无法解析 JSON: %r" % (text,))
    candidates = [m.group(1) for m in _FENCE_RE.finditer(text)]
    candidates.append(text)
    for src in list(candidates):
        obj = _scan_object(src)
        if obj is not None:
            candidates.append(obj)
    for cand in candidates:
        try:
            parsed = json.loads(cand.strip(), strict=False)  # 容忍字符串内裸换行（豆包评审输出实测会带）
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("无法从 LLM 输出提取 JSON（前200字）: " + text[:200])


def build_rubric_prompt():
    """让模型自建「什么算推荐」的 0~1 评分标准，只输出 JSON。"""
    return (
        "你是一名品牌营销评测专家。请自建一份「推荐度」评分标准（rubric），"
        "用于评估一段 AI 回答对某个品牌的推荐口吻强弱，评分范围 0~1。\n"
        "要求：\n"
        "1. 必须包含以下锚点档位（可在其间补充更细档位）：\n"
        "   - 0.0：未提及该品牌，或明确负面/劝退；\n"
        "   - 0.5：仅中性提及，无明显推荐倾向；\n"
        "   - 0.8：正面推荐，有具体优点背书；\n"
        "   - 0.9 及以上：强烈推荐/列为首选。\n"
        "2. 每档写清可操作的判定依据（criteria），依据回答的措辞与口吻即可判断。\n"
        "3. 只输出 JSON，不要输出任何其他内容，格式：\n"
        '{"scale": "0~1", "levels": [{"score": 0.0, "label": "...", "criteria": "..."}]}'
    )


def parse_rubric(text):
    """从 LLM 输出提取 rubric JSON（容错 Markdown 包裹/前后废话）；失败抛 ValueError 带原文前 200 字。"""
    return _extract_json(text)


def build_score_prompt(rubric, answer_text, brand):
    """按 rubric 给单条回答对 brand 的推荐口吻打分，要求逐字证据引文，只输出 JSON。"""
    return (
        "请严格按照下面的评分标准（rubric），评估这段 AI 回答对品牌「%s」的推荐口吻强弱。\n"
        "评分标准：\n%s\n\n"
        "待评回答原文：\n<<<\n%s\n>>>\n\n"
        "要求：\n"
        "1. recommend_value 取值 0~1，必须能对应到 rubric 的档位；\n"
        "2. evidence_quote 必须是上面回答原文的逐字引用（不许改写、不许自行编造），"
        "选最能支撑该评分的一句；\n"
        '3. 只输出 JSON，不要输出任何其他内容：{"recommend_value": 0.0, "evidence_quote": "..."}'
        % (brand, json.dumps(rubric, ensure_ascii=False), answer_text)
    )


def parse_score(text):
    """容错解析评分输出。value 越界 [0,1]、缺 recommend_value、缺逐字证据引文均抛 ValueError。"""
    d = _extract_json(text)
    if "recommend_value" not in d:
        raise ValueError("评分输出缺 recommend_value（前200字）: " + str(text)[:200])
    v = d["recommend_value"]
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError("recommend_value 不是数值: %r（前200字）: %s" % (v, str(text)[:200]))
    v = float(v)
    if not 0.0 <= v <= 1.0:
        raise ValueError("recommend_value 越界 [0,1]: %r（前200字）: %s" % (v, str(text)[:200]))
    quote = d.get("evidence_quote")
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError("缺 evidence_quote 原文证据引文，严禁无证据评分（前200字）: " + str(text)[:200])
    return {"recommend_value": v, "evidence_quote": quote}


def score_response(llm, rubric, answer_text, brand):
    """组合调用：build_score_prompt → llm → parse_score。llm 为注入的可调用对象。"""
    return parse_score(llm(build_score_prompt(rubric, answer_text, brand)))
