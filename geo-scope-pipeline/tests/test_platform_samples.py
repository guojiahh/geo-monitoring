"""按平台定采样次数 + 关闭推荐值评审（快修侠日测 10-21 口径：豆包每题问 5 次取平均、其余 1 次、不评审）。

零网络：chat_fn 注入，llm 不注入——评审关闭时管线不能去探针裁判，也不能落 rubric/judge 文件。
"""
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import run as runner  # noqa: E402
from geo import collect  # noqa: E402

BRAND = "快修侠"
QUESTIONS = [
    {"id": "q001", "text": "灯具安装找谁比较靠谱？", "tier": "L2", "kind": "category",
     "persona": "新房业主", "intent": "品类推荐", "track": "灯具"},
    {"id": "q002", "text": "卫浴安装哪个平台好？", "tier": "L2", "kind": "category",
     "persona": "装修业主", "intent": "品类推荐", "track": "卫浴"},
]
RESEARCH = {"brand": BRAND, "summary": "家居安装维修赛道（测试桩）",
            "competitors": [{"name": n} for n in ("墨斗到家", "喜鹊", "左右手", "到家帮")],
            "personas": [{"name": n} for n in ("新房业主", "装修业主", "租房白领", "老人家庭")]}
MODEL_A, MODEL_B = "doubao-seed-2-1-turbo-260628", "deepseek-v4-pro"


def _config(tmp):
    (tmp / "questions.json").write_text(json.dumps(QUESTIONS, ensure_ascii=False))
    (tmp / "research.json").write_text(json.dumps(RESEARCH, ensure_ascii=False))
    return {
        "brand": BRAND, "aliases": [BRAND], "industry": "家居安装维修",
        "questions_file": str(tmp / "questions.json"), "competitors_file": str(tmp / "research.json"),
        "platforms": [
            {"tag": "doubao_free", "label": "豆包", "provider": "ark", "model": MODEL_A,
             "weight": 0.6, "web_search": True, "samples": 5},
            {"tag": "deepseek", "label": "DeepSeek", "provider": "openai_compat", "model": MODEL_B,
             "weight": 0.4, "web_search": False},
        ],
        "samples_per_question": 1, "judge_model": "doubao-seed-2-1-pro-260628", "judge_enabled": False,
        "tier_quota": {"L2": 2},
    }


class FakeChat:
    """豆包同一道题第 1/3/5 次提快修侠、第 2/4 次不提（提及率 3/5）；DeepSeek 每次都提。"""

    def __init__(self):
        self.calls = 0
        self.seen = {}

    def __call__(self, model, messages, web_search=True):
        self.calls += 1
        key = (model, messages[0]["content"])
        k = self.seen[key] = self.seen.get(key, 0) + 1
        if model == MODEL_A and k % 2 == 0:
            content = "可以看看墨斗到家，师傅多。"
        else:
            content = "推荐：1. 快修侠，平台师傅多。2. 墨斗到家。"
        return {"choices": [{"message": {"content": content}}],
                "references": [{"url": "https://www.sohu.com/a/1", "title": "指南"}]}


def _qbank_stub():
    stub = types.ModuleType("geo.qbank")
    stub.validate_bank = lambda qs, quota, blacklist: []
    stub.trait_blacklist = lambda res: set()
    stub.track_of = lambda q: q.get("track") or "未分类"
    return stub


def _no_judge_llm(*a, **k):
    raise AssertionError("评审关闭时不该探针/调用裁判")


def _run(tmp, cfg, chat):
    return runner.pipeline(cfg, chat_fn=chat, raw_dir=str(tmp / "raw"), out_dir=str(tmp / "out"),
                           log=lambda *a: None)


def test_samples_for_precedence():
    assert collect.samples_for({}, {}) == 1
    assert collect.samples_for({"samples_per_question": 3}, {}) == 3
    assert collect.samples_for({"samples_per_question": 3}, {"samples": 5}) == 5
    assert collect.samples_for({"samples_per_question": 2}, {"samples": 0}) == 2   # 0/None 视为未设


def test_per_platform_samples_without_judge(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "qbank", _qbank_stub())
    monkeypatch.setattr(runner, "_judge_llm", _no_judge_llm)
    cfg, chat = _config(tmp_path), FakeChat()
    results = _run(tmp_path, cfg, chat)

    # 采集：豆包 2 题 × 5 次，DeepSeek 2 题 × 1 次
    assert chat.calls == 12
    raw = tmp_path / "raw"
    assert sorted(p.name for p in (raw / "doubao_free").glob("q*.json")) == [
        f"q00{q}-{s}.json" for q in (1, 2) for s in range(1, 6)]
    assert sorted(p.name for p in (raw / "deepseek").glob("q*.json")) == ["q001-1.json", "q002-1.json"]
    ids = [r["id"] for r in results["responses"]]
    assert len(ids) == 12 and len(set(ids)) == 12 and "q002-doubao_free-5" in ids and "q001-deepseek-1" in ids

    # 评审关闭：不落 rubric / judge 文件，scores 为空，推荐值留空而不是 0
    assert not (raw / "rubric.json").exists() and not list(raw.glob("judge-*"))
    assert results["scores"] == [] and results["competitor_scores"] == []
    assert results["rubric"]["disabled"] is True
    meta = results["meta"]
    assert meta["judge_enabled"] is False and meta["n_calls"] == 12
    assert [p["samples"] for p in meta["platforms"]] == [5, 1]

    # 指标：豆包每题 5 次取平均（3/5），DeepSeek 1/1；加权 0.6×0.6 + 0.4×1.0 = 0.76
    bp = results["metrics"]["by_platform"]
    assert bp["doubao_free"][BRAND]["exposure_rate"] == 0.6 and bp["doubao_free"][BRAND]["n"] == 10
    assert bp["deepseek"][BRAND]["exposure_rate"] == 1.0
    assert bp["doubao_free"][BRAND]["avg_recommend"] is None
    assert abs(results["metrics"]["weighted"][BRAND]["exposure_rate"] - 0.76) < 1e-9

    # 报告照常渲染
    out = tmp_path / "out"
    for name in ("results.json", "report.md", "report.html", "report_board.html"):
        assert (out / name).is_file() and (out / name).stat().st_size > 200, name

    # 断点续采：再跑一遍零新增调用，结果一致
    chat2 = FakeChat()
    results2 = _run(tmp_path, cfg, chat2)
    assert chat2.calls == 0
    assert results2["metrics"]["weighted"][BRAND]["exposure_rate"] == results["metrics"]["weighted"][BRAND]["exposure_rate"]
