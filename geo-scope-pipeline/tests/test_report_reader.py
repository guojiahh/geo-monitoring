"""阅读版渲染器（geo/report_reader.py）离线测试：口径、必填项、转义、配色对比度、命令行。"""
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo import report_reader as rr  # noqa: E402

BRANDS = ["本品牌", "对手甲", "对手乙", "对手丙"]
PLATFORMS = [("p1", "平台一", 0.5), ("p2", "平台二", 0.3), ("p3", "DeepSeek", 0.2)]
LOGO = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="4"><path fill="#123456" d="M0 0h10v4H0z"/></svg>'
THEME = {"source": {"page": "https://brand.example/", "checked_on": "2026-11-11"}, "primary": "#123456", "accent": "#b08d57"}


def make_results(question_text=None):
    """两个品类各 3 道自然题 + 1 道点名题，三个平台。品牌出现规律写死，便于手算。"""
    questions, responses = [], []
    plan = {  # 题 → 每个平台的 brand_order
        "q1": {"p1": ["本品牌", "对手甲"], "p2": ["对手甲"], "p3": []},
        "q2": {"p1": ["对手甲", "本品牌"], "p2": ["本品牌"], "p3": ["本品牌"]},
        "q3": {"p1": ["对手乙"], "p2": ["对手乙"], "p3": ["对手乙"]},
        "q4": {"p1": ["对手甲"], "p2": [], "p3": ["对手丙", "本品牌"]},
        "q5": {"p1": [], "p2": [], "p3": []},
        "q6": {"p1": ["本品牌"], "p2": ["本品牌", "对手丙"], "p3": ["对手甲"]},
    }
    for i, qid in enumerate(plan):
        questions.append({"id": qid, "text": question_text if (question_text and qid == "q3") else f"问题{qid}",
                          "tier": "L2", "track": "甲类" if i < 3 else "乙类",
                          "intent": "比较" if i % 2 else "推荐"})
    questions.append({"id": "q9", "text": "本品牌怎么样？", "tier": "L4", "track": "甲类", "intent": "品牌点名"})
    plan["q9"] = {"p1": ["本品牌"], "p2": ["本品牌"], "p3": ["本品牌"]}
    for qid, per in plan.items():
        for tag, order in per.items():
            responses.append({"id": f"{qid}-{tag}-1", "question_id": qid, "platform_tag": tag,
                              "mentioned": "本品牌" in order, "brand_order": order,
                              "citations": [{"url": "https://www.zhihu.com/a"}, {"url": "https://m.brand.example/p"}]})
    row = {"exposure_rate": 0.4, "avg_rank": 1.5, "avg_recommend": 0.7, "n": 18}
    return {
        "meta": {"brand": "本品牌", "platforms": [{"tag": t, "label": n, "weight": w, "web_search": True, "samples": 1}
                                                 for t, n, w in PLATFORMS],
                 "collected_start": "2026-11-10T10:00:05+08:00", "collected_end": "2026-11-10T11:20:30+08:00"},
        "competitors": BRANDS[1:],
        "questions": questions,
        "responses": responses,
        "metrics": {"natural": {"weighted": {b: dict(row, exposure_rate=0.4 - 0.1 * i) for i, b in enumerate(BRANDS)}},
                    "outcomes": {"natural": {b: {"提及·推荐": 6 - i, "n": 18} for i, b in enumerate(BRANDS)}}},
    }


@pytest.fixture
def assets(tmp_path):
    (tmp_path / "logo.svg").write_text(LOGO, encoding="utf-8")
    return tmp_path


def content(**extra):
    return {"logo": {"path": "logo.svg", "alt": "本品牌"}, "theme": THEME, **extra}


def test_weighted_rates_and_matrix_counts():
    data = rr.build_data(make_results())
    # 本品牌提及：q1 p1、q2 p1 p2 p3、q4 p3、q6 p1 p2 → 平台一 3/6、平台二 2/6、平台三 2/6
    expected = 100 * (0.5 * 3 / 6 + 0.3 * 2 / 6 + 0.2 * 2 / 6)
    me = next(b for b in data["brands"] if b["name"] == "本品牌")
    assert me["mention"] == round(expected, 1)
    # 首推：q1 p1、q2 p2 p3、q6 p1 p2
    assert me["first"] == round(100 * (0.5 * 2 / 6 + 0.3 * 2 / 6 + 0.2 * 1 / 6), 1)
    cell = data["matrix"]["scopes"][rr.ALL_SCOPE]["brands"]["本品牌"]["platforms"]["p1"]
    assert (cell["n"], cell["mentionCount"], cell["firstCount"]) == (6, 3, 2)
    # 点名题（L4）不进入自然口径
    assert data["summary"]["questions"] == 6 and data["summary"]["named"] == 1
    assert data["summary"]["zero"] == 2  # q3、q5
    # 品类按本品牌提及率降序：甲类 50.0%（平台一 2/3、其余 1/3），乙类 33.3%
    assert [(c["name"], c["mention"]) for c in data["categories"]] == [("甲类", 50.0), ("乙类", 33.3)]
    assert data["summary"]["window"] == "2026-11-10 10:00–11:21（北京时间）"


def test_sources_count_citations_by_domain():
    data = rr.build_data(make_results())
    domains = {d["name"]: d["citations"] for d in data["sources"]["domains"]}
    assert domains == {"zhihu.com": 18, "brand.example": 18}
    assert data["sources"]["totalCitations"] == 36


def test_logo_and_theme_are_required(assets):
    results = make_results()
    with pytest.raises(ValueError, match="品牌标志"):
        rr.render(results, {"theme": THEME}, assets)
    with pytest.raises(ValueError, match="品牌配色"):
        rr.render(results, {"logo": {"path": "logo.svg"}}, assets)
    draft = rr.render(results, {"logo": {"draft_wordmark": True}, "theme": {"draft": True}})
    assert "草稿底色" in draft


def test_render_is_self_contained_and_records_palette_source(assets):
    html = rr.render(make_results(), content(), assets)
    assert "data:image/svg+xml;base64," in html
    assert "取自https://brand.example/" in html
    assert not re.search(r'<(?:script|link|img)[^>]+(?:src|href)="https?://', html)
    payload = json.loads(re.search(r'<script id="report-data" type="application/json">(.*?)</script>', html, re.S).group(1))
    assert payload["config"]["focusBrand"] == "本品牌"
    assert len(payload["questions"]) == 6


def test_untrusted_text_cannot_break_out_of_script(assets):
    evil = '</script><img src=x onerror=alert(1)>'
    html = rr.render(make_results(question_text=evil), content(), assets)
    assert evil not in html
    assert html.count("</script>") == html.count("<script")
    payload = json.loads(re.search(r'<script id="report-data" type="application/json">(.*?)</script>', html, re.S).group(1))
    assert any(q["text"] == evil for q in payload["questions"])


@pytest.mark.parametrize("primary,accent,dark", [
    ("#040a2b", "#bea972", None), ("#e60012", None, None), ("#00704a", "#cba258", None),
    ("#ffd100", None, None), ("#ffd100", None, "#1a1a1a"), ("#7ec8e3", None, None), ("#000000", "#c8a96a", None),
])
def test_derived_palettes_meet_contrast(primary, accent, dark):
    tokens, _ = rr.resolve_theme({"source": {"page": "https://x/"}, "primary": primary, "accent": accent, "dark": dark})
    for fg, bg, ratio, _use in rr.CONTRAST_PAIRS:
        assert rr.contrast(tokens.get(fg, fg), tokens.get(bg, bg)) >= ratio


def test_overrides_that_break_contrast_are_rejected():
    with pytest.raises(ValueError, match="对比度不足"):
        rr.resolve_theme(dict(THEME, overrides={"muted": "#dddddd"}))
    with pytest.raises(ValueError, match="不支持"):
        rr.resolve_theme(dict(THEME, overrides={"unknown": "#000000"}))


def test_external_ranking_needs_source_and_same_brands(assets):
    rows = [{"name": b, "score": 50 - i, "rank": i + 1} for i, b in enumerate(BRANDS)]
    with pytest.raises(ValueError, match="source"):
        rr.render(make_results(), content(ranking={"rows": rows}), assets)
    with pytest.raises(ValueError, match="不一致"):
        rr.render(make_results(), content(ranking={"source": "原报告", "rows": rows[:2]}), assets)
    html = rr.render(make_results(), content(ranking={"source": "原报告第 8 页", "rows": rows}), assets)
    assert "沿用原报告第 8 页的综合分" in html


def test_targets_must_match_measured_categories(assets):
    with pytest.raises(ValueError, match="本批没有"):
        rr.render(make_results(), content(categories={"targets": {"丙类": 50}}), assets)
    html = rr.render(make_results(), content(categories={"targets": {"甲类": 60}}), assets)
    assert "目标提及率" in html


def test_cli_writes_once(tmp_path, assets):
    results = tmp_path / "results.json"
    results.write_text(json.dumps(make_results(), ensure_ascii=False), encoding="utf-8")
    page = assets / "content.json"
    page.write_text(json.dumps(content(), ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "page.html"
    assert rr.main([str(results), "--content", str(page), "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8").startswith("<!doctype html>")
    assert rr.main([str(results), "--content", str(page), "--out", str(out)]) == 2


def test_sample_fixture_renders(assets):
    """仓库自带的 fixtures/results.sample.json（无 track 字段）也能渲染：品类退回画像分组。"""
    results = json.loads((ROOT / "fixtures/results.sample.json").read_text(encoding="utf-8"))
    html = rr.render(results, content(), assets)
    assert results["meta"]["brand"] in html
