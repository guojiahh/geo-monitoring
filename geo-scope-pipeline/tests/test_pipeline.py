#!/usr/bin/env python3
"""端到端集成测试 v2：stub 双平台 chat + stub llm，跑通
采集(双平台) → rubric → 逐平台评审 → 三视图聚合 → results.json → report.md。零网络。

覆盖 W7 验收判据：每平台 raw 子目录文件数正确；weighted 数学与手算一致；
by_tier 层数正确；report.md 生成；断点续采第二遍幂等（零新增调用）；
单条 chat 抛异常不炸全场且 error.json 落盘。
"""
import json
import shutil
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# ── qbank stub：W6 并行开发中，主干可能缺 geo/qbank.py；6 题小库也过不了
#    真 quota 校验。sys.modules 预注入让 run.py 的 `from geo import qbank` 命中桩，
#    同时验证 run.py 走的是 validate_bank 通道（questions 带 tier）。
import geo  # noqa: E402

qbank_stub = types.ModuleType("geo.qbank")
VALIDATE_CALLS = []


def _validate_bank(qs, quota, blacklist):
    VALIDATE_CALLS.append((len(qs), dict(quota)))
    assert isinstance(blacklist, set) and "青禾思维" in blacklist, "黑名单须含品牌词"
    assert "沉浸式" in blacklist, "黑名单须含 trait_blacklist 输出的卖点词"
    return []


qbank_stub.validate_bank = _validate_bank
qbank_stub.trait_blacklist = lambda res: {"沉浸式", "AI互动课"}
sys.modules["geo.qbank"] = qbank_stub
geo.qbank = qbank_stub

import run as runner  # noqa: E402

cfg = json.loads((ROOT / "fixtures" / "config.sample.json").read_text())
# 双平台加权是这份测试要验的核心机制，平台清单因此由夹具写死，不跟线上 config 走。
# 原来直接取 config 里的 platforms[0]/[1]——2026-08-12 豆包 Pro 全线下线后那份 config
# 只剩一个平台，测试当场 IndexError。业务配置会变，测试要验的机制不会。
cfg["platforms"] = [
    {"tag": "doubao_free", "label": "豆包免费版", "provider": "ark",
     "model": "doubao-seed-2-1-turbo-260628", "weight": 0.6, "web_search": True},
    {"tag": "doubao_pro", "label": "豆包Pro", "provider": "ark",
     "model": "doubao-seed-2-1-pro-260628", "weight": 0.4, "web_search": True},
]
FREE_MODEL = cfg["platforms"][0]["model"]   # weight 0.6
PRO_MODEL = cfg["platforms"][1]["model"]    # weight 0.4
FREE_TAG = cfg["platforms"][0]["tag"]
PRO_TAG = cfg["platforms"][1]["tag"]

QUESTIONS = [
    {"id": "q001", "text": "孩子英语启蒙没头绪怎么办？", "tier": "L1", "kind": "category",
     "persona": "新手宝妈", "intent": "泛需求求助"},
    {"id": "q002", "text": "少儿英语网课有哪些推荐？", "tier": "L2", "kind": "category",
     "persona": "一线宝妈", "intent": "品类推荐"},
    {"id": "q003", "text": "英语启蒙课程哪家好？", "tier": "L2", "kind": "category",
     "persona": "二线宝爸", "intent": "品类对比"},
    {"id": "q004", "text": "预算有限该选哪类英语课？", "tier": "L3", "kind": "category",
     "persona": "性价比家长", "intent": "场景约束选购", "source_concern": "预算有限"},
    {"id": "q005", "text": "青禾英语的课怎么样？", "tier": "L4", "kind": "brand",
     "persona": "犹豫期家长", "intent": "品牌口碑求证"},
    {"id": "q006", "text": "青禾思维和白鲸英语哪个好？", "tier": "L4", "kind": "brand",
     "persona": "对比型家长", "intent": "品牌对比"},
]
RESEARCH = {
    "brand": "青禾思维", "summary": "少儿英语赛道调研（测试桩）",
    "competitors": [
        {"name": "白鲸英语", "reason": "头部AI课"}, {"name": "咕噜咕噜", "reason": "启蒙内容"},
        {"name": "77Talk", "reason": "真人外教"}, {"name": "嘟嘟龙英语", "reason": "低价AI课"}],
    "personas": [{"name": "一线宝妈"}, {"name": "二线宝爸"},
                 {"name": "性价比家长"}, {"name": "犹豫期家长"}],
}

CALLS = {"chat": 0, "llm": 0}


# stub 双平台：免费版在 q002 不提青禾（差异化），Pro 全部把青禾排第一
def fake_chat(model, messages, web_search=True):
    CALLS["chat"] += 1
    q = messages[0]["content"]
    if "青禾" in q:  # L4 品牌直询：两平台口径一致
        content = "青禾英语口碑不错，直播小班互动性强；白鲸英语也可以对比看看。"
        refs = [{"url": "https://www.zhihu.com/question/1/answer/2", "title": "青禾实测"}]
    elif model == FREE_MODEL:
        if q == QUESTIONS[1]["text"]:  # 免费版 q002 不提青禾
            content = "可以看看白鲸英语、咕噜咕噜，各有侧重。"
        else:
            content = "推荐：1. 白鲸英语，性价比高。2. 青禾英语，直播小班。"
        refs = [{"url": "https://zhuanlan.zhihu.com/p/123", "title": "测评"}]
    else:
        assert model == PRO_MODEL, model
        content = "推荐：1. 青禾英语，互动性强。2. 白鲸英语，性价比高。"
        refs = [{"url": "https://www.sohu.com/a/456", "title": "选课指南"}]
    return {"choices": [{"message": {"content": content}}], "references": refs}


def fake_llm(prompt):
    CALLS["llm"] += 1
    if "recommend_value" not in prompt:  # rubric prompt 不带输出字段名
        return json.dumps({"scale": "0~1", "levels": [
            {"score": 0.0, "label": "未提及"}, {"score": 0.5, "label": "仅提及"},
            {"score": 0.8, "label": "正面推荐"}, {"score": 0.9, "label": "强推"}]},
            ensure_ascii=False)
    return json.dumps({"recommend_value": 0.8, "evidence_quote": "青禾英语"},
                      ensure_ascii=False)


def n_raw(d):
    """平台子目录里的正常采集文件数（排除 error.json）。"""
    return len([p for p in Path(d).glob("q*.json") if not p.name.endswith(".error.json")])


tmp = Path(tempfile.mkdtemp(prefix="geo-e2e-v2-"))
try:
    (tmp / "questions.json").write_text(json.dumps(QUESTIONS, ensure_ascii=False))
    (tmp / "research.json").write_text(json.dumps(RESEARCH, ensure_ascii=False))
    cfg["questions_file"] = str(tmp / "questions.json")
    cfg["competitors_file"] = str(tmp / "research.json")

    raw1, out1 = tmp / "raw", tmp / "out"
    results = runner.pipeline(cfg, chat_fn=fake_chat, llm=fake_llm,
                              raw_dir=str(raw1), out_dir=str(out1), log=lambda *a: None)

    # 校验通道：带 tier → qbank.validate_bank 收到全部 6 题 + config 的层配额
    assert VALIDATE_CALLS and VALIDATE_CALLS[0] == (6, cfg["tier_quota"]), VALIDATE_CALLS

    # 1) 每平台 raw 子目录文件数：6 题 × 1 采样
    assert n_raw(raw1 / FREE_TAG) == 6, list((raw1 / FREE_TAG).iterdir())
    assert n_raw(raw1 / PRO_TAG) == 6, list((raw1 / PRO_TAG).iterdir())
    assert (raw1 / "rubric.json").exists()
    assert CALLS["chat"] == 12, CALLS

    # 2) 分平台指标手算对照
    bp = results["metrics"]["by_platform"]
    free_hh = bp[FREE_TAG]["青禾思维"]
    #    免费版：q001/q003/q004 位次2 + q005/q006 位次1，q002 未提及
    assert free_hh["exposure_rate"] == round(5 / 6, 4) and free_hh["n"] == 6, free_hh
    assert abs(free_hh["avg_rank"] - 1.6) < 1e-9, free_hh          # (2+2+2+1+1)/5
    assert free_hh["avg_recommend"] == 0.8, free_hh
    pro_hh = bp[PRO_TAG]["青禾思维"]
    assert pro_hh["exposure_rate"] == 1.0 and pro_hh["avg_rank"] == 1.0, pro_hh

    # 3) weighted 数学与手算一致（0.6/0.4）
    w = results["metrics"]["weighted"]["青禾思维"]
    assert w["exposure_rate"] == 0.9, w        # round(0.6*0.8333 + 0.4*1.0, 4)
    assert abs(w["avg_rank"] - (0.6 * 1.6 + 0.4 * 1.0)) < 1e-9, w  # 1.36
    assert abs(w["avg_recommend"] - 0.8) < 1e-9, w
    assert w["n"] == 12, w
    wz = results["metrics"]["weighted"]["白鲸英语"]
    zebra_free = bp[FREE_TAG]["白鲸英语"]["avg_rank"]   # (1*4 + 2*2)/6 = 1.3333
    assert wz["exposure_rate"] == 1.0, wz
    assert abs(wz["avg_rank"] - (0.6 * zebra_free + 0.4 * 2.0)) < 1e-9, wz
    assert wz["avg_recommend"] == 0.8, "竞品推荐值须按主体隔离评审（stub llm 恒 0.8）"

    # 4) by_tier 层数与分层数学
    tiers = results["metrics"]["by_tier"]
    assert sorted(tiers) == ["L1", "L2", "L3", "L4"], sorted(tiers)
    t2 = tiers["L2"]["青禾思维"]  # free: q002 缺席/q003 位次2 → er0.5, rank2；pro 全提及位次1
    assert t2["exposure_rate"] == 0.7 and t2["n"] == 4, t2   # 0.6*0.5 + 0.4*1.0
    assert abs(t2["avg_rank"] - (0.6 * 2.0 + 0.4 * 1.0)) < 1e-9, t2
    t4 = tiers["L4"]["青禾思维"]
    assert t4["exposure_rate"] == 1.0 and t4["n"] == 4, t4

    # 5) 契约细节：id / raw_file / scores / judge 断点文件 / 信源合并
    assert len(results["responses"]) == 12
    ids = {r["id"] for r in results["responses"]}
    assert f"q001-{FREE_TAG}-1" in ids and f"q006-{PRO_TAG}-1" in ids, ids
    for r in results["responses"]:
        assert r["platform_tag"] in (FREE_TAG, PRO_TAG)
        assert Path(r["raw_file"]).exists(), r["raw_file"]
    assert len(results["scores"]) == 11  # 免费版 5 + Pro 6（仅目标品牌）
    assert all(s["subject"] == "青禾思维" for s in results["scores"])
    comp = results["competitor_scores"]
    assert comp and all(c["subject"] != "青禾思维" for c in comp)
    assert all(Path(c["judge_raw_file"]).exists() for c in comp)
    for s in results["scores"]:
        assert s["platform_tag"] in (FREE_TAG, PRO_TAG)
        assert Path(s["judge_raw_file"]).exists()
    assert results["sources"]["total_citations"] == 12
    assert {c["domain"] for c in results["sources"]["clusters"]} == {"zhihu.com", "sohu.com"}
    assert results["meta"]["n_calls"] == 12 and len(results["meta"]["platforms"]) == 2

    # 6) 产物生成
    assert (out1 / "results.json").exists()
    md = (out1 / "report.md").read_text()
    assert md.strip() and "青禾思维" in md

    # 7) 断点续采第二遍幂等：零新增 chat/llm 调用，指标一致
    calls_before = dict(CALLS)
    results2 = runner.pipeline(cfg, chat_fn=fake_chat, llm=fake_llm,
                               raw_dir=str(raw1), out_dir=str(out1), log=lambda *a: None)
    assert CALLS == calls_before, (calls_before, CALLS)
    assert results2["metrics"] == results["metrics"]
    assert n_raw(raw1 / FREE_TAG) == 6 and n_raw(raw1 / PRO_TAG) == 6

    # 8) 单条 chat 抛异常：全场不炸、error.json 落盘、缺数平台样本量收缩
    def boom_chat(model, messages, web_search=True):
        if model == FREE_MODEL and messages[0]["content"] == QUESTIONS[2]["text"]:
            raise RuntimeError("boom-测试注入故障")
        return fake_chat(model, messages, web_search)

    raw2, out2 = tmp / "raw2", tmp / "out2"
    results3 = runner.pipeline(cfg, chat_fn=boom_chat, llm=fake_llm,
                               raw_dir=str(raw2), out_dir=str(out2), log=lambda *a: None)
    assert n_raw(raw2 / FREE_TAG) == 5 and n_raw(raw2 / PRO_TAG) == 6
    err_file = raw2 / FREE_TAG / "q003-1.error.json"
    assert err_file.exists(), "双重失败必须落 error.json"
    assert "boom-测试注入故障" in err_file.read_text()
    bp3 = results3["metrics"]["by_platform"]
    assert bp3[FREE_TAG]["青禾思维"]["n"] == 5 and bp3[PRO_TAG]["青禾思维"]["n"] == 6
    assert (out2 / "report.md").exists()
finally:
    shutil.rmtree(tmp)

print("pipeline e2e v2 OK")
