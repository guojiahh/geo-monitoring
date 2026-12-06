#!/usr/bin/env python3
"""① research 段：调研产物与问题库的装载/校验。零依赖 stdlib。

契约：
- data/out/questions.json:
    [{"id":"q01","text":"...","kind":"category"|"brand","persona":"...","intent":"..."}]
    category=品类推荐题（测露出率/排名，题面不得含品牌名），brand=品牌直询题（测推荐值/口碑）。
- data/out/research.json:
    {"brand","summary","competitors":[{"name","reason"},...],
     "personas":[{"name","description","concerns":[...]},...]}
- v2 增量：questions 可带 tier（L1~L4）与 source_concern（层配额与防引导校验
  由 geo/qbank.validate_bank 负责）；research 可带 brand_traits / competitors[].traits
  （卖点词黑名单原料，见 geo/qbank.trait_blacklist）。

品牌零硬编码：本模块不出现任何品牌字样；category 题面的品牌词黑名单由调用方注入
（validate_questions 的 forbidden_in_category 参数）。
"""
import json
from pathlib import Path

VALID_KINDS = ("category", "brand")
EXPECTED_TOTAL = 20      # 本期契约固定 20 问（config/<brand>.json 的 n_questions）
CATEGORY_SHARE = 0.7     # category:brand ≈ 7:3
RATIO_TOLERANCE = 2      # 比例容差 ±2（对 20 问即 category ∈ [12, 16]）
MIN_PERSONAS = 4         # 画像覆盖下限


def load_questions(path):
    """读 questions.json → list[dict]。文件缺失/JSON 坏/顶层非数组直接抛异常。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("questions.json 顶层必须是数组")
    return data


def validate_questions(qs, forbidden_in_category=()):
    """校验问题库，返回错误消息列表；空列表 = 合法。

    校验项：条目为 dict；id 非空且唯一；kind ∈ {category, brand}；
    category:brand ≈ 7:3（±RATIO_TOLERANCE）；persona 非空且覆盖 ≥ MIN_PERSONAS 类；
    text 非空且全库去重后仍为 EXPECTED_TOTAL 条。

    forbidden_in_category：可选品牌词表，category 题面出现任一词即报错——
    品类推荐题带着品牌名去问，测出来的就不是真实露出率。

    v2：带 tier（L1~L4）的梯度题库总量与层配额由 qbank.validate_bank 负责，
    此处跳过固定 20 问与 7:3 比例检查，其余字段校验照旧。
    """
    if not isinstance(qs, list):
        return ["问题库必须是 list"]

    tiered = any(isinstance(q, dict) and q.get("tier") for q in qs)
    expected_total = len(qs) if tiered else EXPECTED_TOTAL

    errors = []
    if not tiered and len(qs) != EXPECTED_TOTAL:
        errors.append(f"问题数应为 {EXPECTED_TOTAL}，实际 {len(qs)}")

    seen_ids = set()
    texts = []
    personas = set()
    n_cat = n_brand = 0
    for i, q in enumerate(qs):
        tag = f"第{i + 1}条"
        if not isinstance(q, dict):
            errors.append(f"{tag}: 不是对象")
            continue

        qid = str(q.get("id") or "").strip()
        if not qid:
            errors.append(f"{tag}: id 为空")
        elif qid in seen_ids:
            errors.append(f"{tag}: id 重复: {qid}")
        else:
            seen_ids.add(qid)
            tag = qid

        kind = q.get("kind")
        if kind not in VALID_KINDS:
            errors.append(f"{tag}: kind 非法: {kind!r}（须为 category|brand）")
        elif kind == "category":
            n_cat += 1
        else:
            n_brand += 1

        text = str(q.get("text") or "").strip()
        if not text:
            errors.append(f"{tag}: text 为空")
        else:
            texts.append(text)
            if kind == "category":
                for term in forbidden_in_category:
                    if term and term in text:
                        errors.append(f"{tag}: category 题面不得出现品牌词「{term}」")

        persona = str(q.get("persona") or "").strip()
        if not persona:
            errors.append(f"{tag}: persona 为空")
        else:
            personas.add(persona)

    if len(set(texts)) != expected_total:
        errors.append(
            f"text 去重后应为 {expected_total} 条，实际 {len(set(texts))} 条（有重复或空题面）"
        )

    expected_cat = round(EXPECTED_TOTAL * CATEGORY_SHARE)
    if not tiered and abs(n_cat - expected_cat) > RATIO_TOLERANCE:
        errors.append(
            f"kind 比例失衡：category={n_cat} brand={n_brand}，"
            f"category 应在 {expected_cat}±{RATIO_TOLERANCE}"
        )

    if len(personas) < MIN_PERSONAS:
        errors.append(f"persona 覆盖 {len(personas)} 类，应 ≥ {MIN_PERSONAS} 类")

    return errors


def load_research(path):
    """读 research.json → dict，不合法直接抛 ValueError。

    校验：顶层为对象；brand / summary 非空；competitors ≥ 4 家且每家有 name；
    personas ≥ MIN_PERSONAS 类且每类有 name。
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("research.json 顶层必须是对象")
    if not str(data.get("brand") or "").strip():
        raise ValueError("research.json 缺 brand")
    if not str(data.get("summary") or "").strip():
        raise ValueError("research.json 缺 summary")

    competitors = data.get("competitors")
    if not isinstance(competitors, list) or len(competitors) < 4:
        n = len(competitors) if isinstance(competitors, list) else 0
        raise ValueError(f"competitors 应 ≥ 4 家，实际 {n}")
    for c in competitors:
        if not isinstance(c, dict) or not str(c.get("name") or "").strip():
            raise ValueError(f"竞品条目缺 name: {c!r}")

    personas = data.get("personas")
    if not isinstance(personas, list) or len(personas) < MIN_PERSONAS:
        n = len(personas) if isinstance(personas, list) else 0
        raise ValueError(f"personas 应 ≥ {MIN_PERSONAS} 类，实际 {n}")
    for p in personas:
        if not isinstance(p, dict) or not str(p.get("name") or "").strip():
            raise ValueError(f"画像条目缺 name: {p!r}")

    # v2：卖点词字段（qbank 黑名单原料）。可缺省（v1 调研没有）；
    # 存在则必须是非空字符串数组。
    checks = [("brand_traits", data.get("brand_traits"))]
    checks += [(f"competitors[{c.get('name')}].traits", c.get("traits"))
               for c in competitors]
    for owner, traits in checks:
        if traits is not None and (
                not isinstance(traits, list)
                or not traits
                or any(not str(t).strip() for t in traits)):
            raise ValueError(f"{owner} 必须是非空字符串数组")

    return data
