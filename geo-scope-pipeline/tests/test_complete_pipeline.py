"""真实编排的离线完整性集成检查：缺回答/评审时不得输出正式报告。"""
import json

import pytest

import run as runner
from geo import question_review


@pytest.fixture
def batch(tmp_path, monkeypatch):
    brand = "测试品牌"
    questions = [
        {"id": "q1", "text": "竞品甲等智能客服软件如何选择？", "track": "AI员工", "tier": "L2", "persona": "店主"},
        {"id": "q2", "text": "测试品牌是否值得选择？", "track": "品牌", "tier": "L4", "persona": "采购"},
    ]
    research = {"brand": brand, "summary": "离线测试研究",
                "competitors": [{"name": n} for n in ["竞品甲", "竞品乙", "竞品丙", "竞品丁"]],
                "personas": [{"name": n} for n in ["店主", "采购", "主管", "运营"]]}
    config = {
        "brand": brand, "aliases": [brand], "n_questions": 2,
        "tier_quota": {"L2": 1, "L4": 1}, "samples_per_question": 1,
        "question_review_required": True, "require_complete": True,
        "judge_model": "offline-judge", "judge_enabled": True,
        "questions_file": str(tmp_path / "questions.json"),
        "competitors_file": str(tmp_path / "research.json"),
        "fixed_question_bank_file": str(tmp_path / "fixed.json"),
        "platforms": [{"tag": t, "model": t, "weight": 0.5, "web_search": False} for t in ["a", "b"]],
    }
    for file, data in [("questions.json", questions), ("research.json", research),
                       ("fixed.json", {"brand": brand, "source_revision": "offline-1",
                                       "questions": [{k: q[k] for k in ["id", "text", "track", "tier"]} for q in questions]})]:
        (tmp_path / file).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    digest = question_review.fingerprint(config, research, questions)
    question_review.approve(config, research, questions, tmp_path, digest, "确认题目 " + digest[:12])

    def no_network(*args, **kwargs):
        raise AssertionError("离线集成测试禁止网络调用")

    monkeypatch.setattr(runner.llm_client, "chat", no_network)
    monkeypatch.setattr(runner.ark_client, "chat", no_network)
    monkeypatch.setattr(runner, "_judge_llm", no_network)
    raw, out = question_review.run_paths(config, research, questions, tmp_path / "raw", tmp_path / "out")
    return tmp_path, config, raw, out


def answer(model, messages, web_search=True):
    return {"choices": [{"message": {"content": "推荐测试品牌，值得了解。"}}]}


def judge(prompt):
    if "recommend_value" in prompt:
        return json.dumps({"recommend_value": 0.8, "evidence_quote": "推荐测试品牌"})
    return json.dumps({"scale": "0~1", "levels": [{"score": 0.8, "label": "正面推荐"}]})


def execute(batch, chat=answer, llm=judge):
    root, cfg, _, _ = batch
    return runner.pipeline(cfg, chat_fn=chat, llm=llm,
                           raw_dir=root / "raw", out_dir=root / "out", log=lambda *args: None)


def assert_no_report(out):
    for name in ["results.json", "report.md", "report.html", "report_board.html"]:
        assert not (out / name).exists(), f"不完整数据生成了 {name}"


@pytest.mark.parametrize("all_platform_answers_fail", [False, True])
def test_missing_collection_blocks_report_and_preserves_raw(batch, all_platform_answers_fail):
    _, _, raw, out = batch
    judge_calls = []

    def partial_chat(model, messages, web_search=True):
        if model == "b" and (all_platform_answers_fail or "竞品甲" in messages[0]["content"]):
            raise RuntimeError("模拟平台调用失败")
        return answer(model, messages, web_search)

    def unexpected_judge(prompt):
        judge_calls.append(prompt)
        return judge(prompt)

    with pytest.raises(RuntimeError, match="采集完整性检查失败"):
        execute(batch, chat=partial_chat, llm=unexpected_judge)
    assert judge_calls == []
    assert (raw / "a" / "q1-1.json").exists()
    assert (raw / "b" / "q1-1.error.json").exists()
    assert_no_report(out)


def test_missing_judging_blocks_report_and_preserves_answers(batch):
    _, _, raw, out = batch

    def partial_judge(prompt):
        if "recommend_value" in prompt:
            raise RuntimeError("模拟评审失败")
        return judge(prompt)

    with pytest.raises(RuntimeError, match="评审完整性检查失败"):
        execute(batch, llm=partial_judge)
    assert len(list(raw.glob("*/q*-1.json"))) == 4
    assert (raw / "judge-q1-a-1.error.json").exists()
    assert_no_report(out)


def test_existing_invalid_judge_cache_cannot_bypass_completeness(batch):
    _, _, raw, out = batch
    raw.mkdir(parents=True)
    # run.py 原有断点评审会跳过已存在文件；完整性门禁必须再次核对内容。
    (raw / "judge-q1-a-1.json").write_text(json.dumps({"score": {"recommend_value": 0.8}}))
    with pytest.raises(RuntimeError, match="评审完整性检查失败"):
        execute(batch)
    assert_no_report(out)


def test_complete_approved_fixed_bank_produces_all_report_artifacts(batch):
    _, _, raw, out = batch
    results = execute(batch)
    assert results["meta"]["require_complete"] is True
    assert results["meta"]["n_calls"] == 4
    assert len(results["scores"]) == 4
    assert len(list(raw.glob("*/q*-1.json"))) == 4
    for name in ["results.json", "report.md", "report.html", "report_board.html"]:
        assert (out / name).is_file()


def test_pipeline_passes_search_candidates_through_without_final_citations(batch):
    def searched_answer(model, messages, web_search=True):
        raw = answer(model, messages, web_search)
        raw["moonshot_search_trace"] = [{"status": "completed", "response": {"search_results": [
            {"url": "https://example.test/candidate", "title": "候选资料"}]}}]
        return raw

    results = execute(batch, chat=searched_answer)
    assert len(results["responses"]) == 4
    for response in results["responses"]:
        assert response["citations"] == []
        assert response["search_candidates"] == [
            {"url": "https://example.test/candidate", "title": "候选资料"}]
