"""题库人工审核门禁：离线验证不批准不调用、审批版本绑定和缓存隔离。"""
import json
from html.parser import HTMLParser

import pytest

import run as runner
from geo import question_review


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    cfg = {
        "brand": "测试品牌", "aliases": ["测试品牌"], "industry": "客户服务",
        "n_questions": 4, "tier_quota": {"L1": 1, "L2": 1, "L3": 1, "L4": 1},
        "competitors_file": "data/research.json", "questions_file": "data/questions.json",
        "question_review_required": True, "judge_model": "offline-only",
        "judge_enabled": True, "preflight": True, "samples_per_question": 1,
        "raw_dir": str(tmp_path / "raw"), "out_dir": str(tmp_path / "out"),
        "platforms": [{"tag": "test", "label": "离线桩", "provider": "ark",
                       "model": "offline-only", "weight": 1}],
    }
    res = {
        "brand": cfg["brand"], "summary": "面向企业的客户服务工具。",
        "competitors": [{"name": name} for name in ("竞品甲", "竞品乙", "竞品丙", "竞品丁")],
        "personas": [{"name": name} for name in ("店主", "主管", "运营", "采购")],
    }
    qs = [
        {"id": "q1", "tier": "L1", "text": "咨询太多来不及回答怎么办？", "persona": "店主"},
        {"id": "q2", "tier": "L2", "text": "哪些客户服务软件值得了解？", "persona": "主管"},
        {"id": "q3", "tier": "L3", "text": "小团队预算有限应如何安排客服？", "persona": "运营",
         "source_concern": "预算有限"},
        {"id": "q4", "tier": "L4", "text": "测试品牌有哪些产品？", "persona": "采购"},
    ]
    monkeypatch.setattr(runner, "ROOT", tmp_path)

    effects = []

    def forbidden(*args, **kwargs):
        effects.append("unexpected API or pipeline call")
        raise AssertionError("审核测试不得调用真实 API")

    monkeypatch.setattr(runner.llm_client, "chat", forbidden)
    monkeypatch.setattr(runner.ark_client, "chat", forbidden)
    monkeypatch.setattr(runner, "_judge_llm", forbidden)
    monkeypatch.setattr(runner.collect, "run", forbidden)
    return tmp_path, cfg, res, qs, effects


def save_bank(root, cfg, res, qs):
    for key, value in (("competitors_file", res), ("questions_file", qs)):
        path = root / cfg[key]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def approve(root, cfg, res, qs):
    digest = question_review.fingerprint(cfg, res, qs)
    return question_review.approve(cfg, res, qs, root, digest, "确认题目 " + digest[:12])


@pytest.mark.parametrize("state", ["missing", "bad_json", "wrong_shape", "question_changed", "research_changed", "brand_config_changed"])
def test_pipeline_rejects_unreviewed_version_before_any_api(workspace, state):
    root, cfg, res, qs, effects = workspace
    save_bank(root, cfg, res, qs)
    _, approval_file = question_review.paths(cfg, root)
    if state == "bad_json":
        approval_file.write_text("{invalid", encoding="utf-8")
    elif state == "wrong_shape":
        approval_file.write_text("[]", encoding="utf-8")
    elif state.endswith("changed"):
        approve(root, cfg, res, qs)
        if state == "question_changed":
            qs[0]["text"] = "如何减少重复咨询处理时间？"
        elif state == "research_changed":
            res["competitors"][0]["name"] = "新竞品"
        else:
            cfg["industry"] = "客户运营"
        save_bank(root, cfg, res, qs)
    with pytest.raises(ValueError, match="审核|修改"):
        runner.pipeline(cfg, raw_dir=cfg["raw_dir"], out_dir=cfg["out_dir"])
    assert effects == []
    assert not (root / "raw").exists()
    assert not (root / "out").exists()


def test_valid_approval_reaches_collection_in_versioned_directory(workspace, monkeypatch):
    root, cfg, res, qs, effects = workspace
    save_bank(root, cfg, res, qs)
    approve(root, cfg, res, qs)
    # 此测试只走到采集边界，避免需要伪造完整报告；两个付费探针显式关闭。
    cfg.update(judge_enabled=False, preflight=False)
    reached = []

    class ReachedCollection(Exception):
        pass

    def stop_at_collect(config, questions, **kwargs):
        reached.append((questions, kwargs["out_dir"]))
        raise ReachedCollection

    monkeypatch.setattr(runner.collect, "run", stop_at_collect)
    with pytest.raises(ReachedCollection):
        runner.pipeline(cfg, raw_dir=cfg["raw_dir"], out_dir=cfg["out_dir"])
    assert reached[0][0] == qs
    assert reached[0][1].parent == root / "raw"
    assert reached[0][1].name.startswith("qbank-")
    assert effects == []


def test_rendering_review_never_grants_approval(workspace):
    root, cfg, res, qs, effects = workspace
    for _ in range(2):
        page, digest = question_review.write_review(cfg, res, qs, root)
        assert page.exists()
        assert digest == question_review.fingerprint(cfg, res, qs)
        assert question_review.approval(cfg, res, qs, root) is None
        assert not question_review.paths(cfg, root)[1].exists()
        with pytest.raises(ValueError, match="审核"):
            question_review.require_approval(cfg, res, qs, root)
    assert effects == []


@pytest.mark.parametrize("answer", ["", "取消", "开始", "确认题目 wrong-version"])
def test_cancel_or_nonmatching_confirmation_does_not_approve(workspace, answer):
    root, cfg, res, qs, effects = workspace
    save_bank(root, cfg, res, qs)
    digest = question_review.fingerprint(cfg, res, qs)
    with pytest.raises(ValueError, match="确认文字不匹配"):
        question_review.approve(cfg, res, qs, root, digest, answer)
    assert question_review.approval(cfg, res, qs, root) is None
    assert not question_review.paths(cfg, root)[1].exists()
    assert effects == []


@pytest.mark.parametrize("change", ["question", "research", "config"])
def test_content_edit_after_review_rejects_stale_confirmation(workspace, change):
    root, cfg, res, qs, effects = workspace
    save_bank(root, cfg, res, qs)
    _, digest = question_review.write_review(cfg, res, qs, root)
    if change == "question":
        qs[0]["text"] = "客户问题反复出现该怎么处理？"
    elif change == "research":
        res["competitors"][0]["name"] = "新竞品"
    else:
        cfg["industry"] = "客户运营"
    with pytest.raises(ValueError, match="版本已变化"):
        question_review.approve(cfg, res, qs, root, digest, "确认题目 " + digest[:12])
    assert not question_review.paths(cfg, root)[1].exists()
    assert effects == []


def test_explicit_matching_confirmation_records_approval_and_opens_gate(workspace):
    root, cfg, res, qs, effects = workspace
    save_bank(root, cfg, res, qs)
    digest = question_review.fingerprint(cfg, res, qs)
    confirmation = "确认题目 " + digest[:12]
    record = question_review.approve(cfg, res, qs, root, digest, confirmation)
    saved = json.loads(question_review.paths(cfg, root)[1].read_text(encoding="utf-8"))
    assert saved == record
    assert record["status"] == "approved"
    assert record["fingerprint"] == digest
    assert record["confirmation"] == confirmation
    assert question_review.require_approval(cfg, res, qs, root) == record
    assert effects == []


def test_changed_review_version_cannot_reuse_old_raw_or_judge_cache(workspace):
    root, cfg, res, qs, _ = workspace
    original = question_review.run_paths(cfg, res, qs, cfg["raw_dir"], cfg["out_dir"])
    original[0].mkdir(parents=True)
    (original[0] / "judge-q1-test-1.json").write_text('{"score": "old"}')
    assert question_review.run_paths(cfg, res, qs, cfg["raw_dir"], cfg["out_dir"]) == original
    qs[0]["text"] = "如何降低人工客服工作量？"
    revised = question_review.run_paths(cfg, res, qs, cfg["raw_dir"], cfg["out_dir"])
    assert revised[0] != original[0]
    assert revised[1] != original[1]
    assert not (revised[0] / "judge-q1-test-1.json").exists()
    assert (original[0] / "judge-q1-test-1.json").exists()


def test_review_page_displays_untrusted_text_without_executable_html(workspace):
    root, cfg, res, qs, _ = workspace
    qs[0]["text"] = '<script>alert("题目")</script>'
    qs[0]["persona"] = '<img src=x onerror="alert(1)">'
    res["summary"] = "</p><iframe src=https://example.invalid></iframe>"
    res["competitors"][0]["name"] = "<svg onload=alert(2)>"
    page, _ = question_review.write_review(cfg, res, qs, root)
    html = page.read_text(encoding="utf-8")

    class Tags(HTMLParser):
        def __init__(self):
            super().__init__()
            self.names = []

        def handle_starttag(self, tag, attrs):
            self.names.append(tag)

    parsed = Tags()
    parsed.feed(html)
    assert not set(parsed.names) & {"script", "img", "iframe", "svg"}
    assert "&lt;script&gt;" in html
    assert "default-src 'none'" in html


def test_pending_guide_candidates_override_old_question_approval(workspace):
    root, cfg, res, qs, effects = workspace
    save_bank(root, cfg, res, qs)
    approve(root, cfg, res, qs)
    cfg["question_draft_file"] = "candidate.json"
    with pytest.raises(ValueError, match="候选题.*审核"):
        runner.pipeline(cfg, raw_dir=cfg["raw_dir"], out_dir=cfg["out_dir"])
    assert effects == []
