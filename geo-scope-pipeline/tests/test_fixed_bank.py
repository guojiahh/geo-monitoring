"""固定题库与完整性检查，全部使用临时文件和离线样本。"""
import copy
import json

import pytest

from geo import fixed_bank


@pytest.fixture
def bank(tmp_path):
    qs = [
        {"id": "q1", "text": "竞品甲的智能客服和其他工具如何选择？", "track": "AI员工", "tier": "L1", "persona": "店主"},
        {"id": "q2", "text": "智能客服预算有限时如何选择？", "track": "FDE", "tier": "L3", "persona": "主管", "source_concern": "预算有限"},
        {"id": "q3", "text": "目标别名有哪些产品？", "track": "品牌", "tier": "L4", "persona": "采购"},
    ]
    path = tmp_path / "fixed.json"
    manifest = {"brand": "目标品牌", "source_revision": "human-1",
                "questions": [{k: q[k] for k in fixed_bank.LOCKED_FIELDS} for q in qs]}
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    cfg = {"fixed_question_bank_file": str(path), "brand": "目标品牌", "aliases": ["目标别名"],
           "n_questions": 3, "tier_quota": {"L1": 1, "L3": 1, "L4": 1},
           "platforms": [{"tag": "a"}, {"tag": "b", "samples": 2}], "samples_per_question": 1}
    research = {"brand": "目标品牌", "brand_traits": ["智能客服"]}
    brands = {"目标品牌": ["目标品牌", "目标别名"], "竞品甲": ["竞品甲"]}
    return qs, cfg, research, brands


def test_fixed_questions_accept_approved_competitor_and_common_trait_words(bank):
    assert fixed_bank.validate(*bank) == []


@pytest.mark.parametrize("field,value", [("id", "q-new"), ("text", "修改后的题面？"), ("track", "另一个方向"), ("tier", "L2")])
def test_locked_fields_cannot_change(bank, field, value):
    qs, *_ = bank
    qs[0][field] = value
    assert any(field in e and "不一致" in e for e in fixed_bank.validate(*bank))


@pytest.mark.parametrize("change", ["missing", "duplicate", "reorder", "no_concern", "no_persona", "bad_quota"])
def test_fixed_bank_keeps_structure_and_exact_sequence(bank, change):
    qs, cfg, *_ = bank
    if change == "missing":
        qs.pop()
    elif change == "duplicate":
        qs[1]["id"] = qs[0]["id"]
    elif change == "reorder":
        qs.reverse()
    elif change == "no_concern":
        qs[1].pop("source_concern")
    elif change == "no_persona":
        qs[0]["persona"] = ""
    else:
        cfg["tier_quota"] = {"L1": 2, "L3": 0, "L4": 1}
    assert fixed_bank.validate(*bank)


@pytest.mark.parametrize("index,text", [(0, "目标别名适合哪些需求？"), (2, "有哪些客服产品？")])
def test_approved_manifest_cannot_override_target_brand_tier_rules(bank, index, text):
    qs, cfg, *_ = bank
    qs[index]["text"] = text
    path = fixed_bank.ROOT / cfg["fixed_question_bank_file"]
    manifest = json.loads(path.read_text())
    manifest["questions"][index]["text"] = text
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert any("品牌" in e for e in fixed_bank.validate(*bank))


@pytest.mark.parametrize("content", ["{bad", "[]", '{"brand":"目标品牌","questions":[]}'])
def test_unreadable_or_invalid_manifest_returns_errors(bank, content):
    (fixed_bank.ROOT / bank[1]["fixed_question_bank_file"]).write_text(content, encoding="utf-8")
    assert fixed_bank.validate(*bank)


def records_for(bank):
    qs, cfg, *_ = bank
    return {p["tag"]: [{"question_id": q["id"], "sample_no": s, "platform_tag": p["tag"],
                        "normalized": {"answer_text": "已完成回答"}}
                       for q in qs for s in range(1, p.get("samples", 1) + 1)]
            for p in cfg["platforms"]}


def test_complete_collection_obeys_platform_sample_overrides(bank):
    qs, cfg, *_ = bank
    assert fixed_bank.require_collection_complete(cfg, qs, records_for(bank)) is None


@pytest.mark.parametrize("change", ["missing", "duplicate", "wrong_qid", "sample_zero", "sample_bool", "empty", "whitespace", "wrong_platform"])
def test_incomplete_or_invalid_collection_cannot_be_reported(bank, change):
    qs, cfg, *_ = bank
    records = records_for(bank)
    if change == "missing":
        records["b"].pop()
    elif change == "duplicate":
        records["a"].append(copy.deepcopy(records["a"][0]))
    else:
        rec = records["a"][0]
        if change == "wrong_qid":
            rec["question_id"] = "unexpected"
        elif change == "sample_zero":
            rec["sample_no"] = 0
        elif change == "sample_bool":
            rec["sample_no"] = True
        elif change in ("empty", "whitespace"):
            rec["normalized"]["answer_text"] = "" if change == "empty" else " \n "
        else:
            rec["platform_tag"] = "b"
    with pytest.raises(RuntimeError, match="采集完整性"):
        fixed_bank.require_collection_complete(cfg, qs, records)


@pytest.mark.parametrize("value", [0, 0.6, 1])
def test_valid_judging_boundaries_are_accepted(tmp_path, value):
    path = tmp_path / "judge.json"
    path.write_text(json.dumps({"score": {"recommend_value": value, "evidence_quote": "原文证据"}}))
    assert fixed_bank.require_judging_complete([("品牌", {"id": "q1-a-1"}, path)]) is None


@pytest.mark.parametrize("value", [True, "0.6", None, -0.1, 1.1, float("nan"), float("inf")])
def test_invalid_judging_values_are_rejected(tmp_path, value):
    path = tmp_path / "judge.json"
    path.write_text(json.dumps({"score": {"recommend_value": value, "evidence_quote": "证据"}}))
    with pytest.raises(RuntimeError, match="推荐值"):
        fixed_bank.require_judging_complete([("品牌", {"id": "q1-a-1"}, path)])


@pytest.mark.parametrize("content", [None, "{bad", "[]", '{"score":{}}', '{"score":{"recommend_value":0.6,"evidence_quote":" "}}'])
def test_missing_bad_or_evidence_free_judge_files_are_rejected(tmp_path, content):
    path = tmp_path / "judge.json"
    if content is not None:
        path.write_text(content)
    with pytest.raises(RuntimeError, match="评审完整性"):
        fixed_bank.require_judging_complete([("品牌", {"id": "q1-a-1"}, path)])
