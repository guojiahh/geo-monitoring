#!/usr/bin/env python3
"""示例配置与示例题库必须一直能过校验，并能用桩函数零网络跑通整条管线。"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import run as runner  # noqa: E402
from geo import research  # noqa: E402

cfg = json.loads((ROOT / "config" / "example.json").read_text(encoding="utf-8"))
assert abs(sum(p["weight"] for p in cfg["platforms"]) - 1.0) < 1e-9, "平台权重之和须为 1"
assert sum(cfg["tier_quota"].values()) == cfg["n_questions"]
for p in cfg["platforms"]:
    assert "api_key" not in p, "配置里只能写环境变量名（api_key_env），不能写密钥本身"

res = research.load_research(ROOT / cfg["competitors_file"])
qs = research.load_questions(ROOT / cfg["questions_file"])
brand, aliases, all_brands = runner._brand_maps(cfg, res)
errs = runner._validate(qs, cfg, res, all_brands)
assert not errs, errs


def fake_chat(model, messages, web_search=True):
    q = messages[0]["content"]
    text = "可以看看追觅和石头，两家都有自清洁基站。" if ("扫" in q or "追觅" in q) else "建议先确认需求。"
    return {"choices": [{"message": {"content": text}}]}


def fake_llm(prompt):
    if "rubric" in prompt.lower() or "评分标准" in prompt:
        return json.dumps({"dimensions": [{"name": "推荐强度", "weight": 1.0, "desc": "是否明确推荐"}],
                           "scale": "0~1"}, ensure_ascii=False)
    return json.dumps({"recommend_value": 0.7, "evidence_quote": "可以看看追觅"}, ensure_ascii=False)


tmp = Path(tempfile.mkdtemp())
try:
    plats = [{"tag": "stub", "label": "桩平台", "provider": "ark", "model": "stub-model", "weight": 1.0, "web_search": False}]
    out = runner.pipeline(dict(cfg, platforms=plats), chat_fn=fake_chat, llm=fake_llm,
                          raw_dir=str(tmp / "raw"), out_dir=str(tmp / "out"), log=lambda *a: None)
    assert out["meta"]["n_calls"] == len(qs)
    for name in ("results.json", "report.md", "report.html", "report_board.html"):
        assert (tmp / "out" / name).exists(), name
    html = (tmp / "out" / "report_board.html").read_text(encoding="utf-8")
    assert "GEO-Scope" in html and "追觅" in html
finally:
    shutil.rmtree(tmp, ignore_errors=True)
print("example config OK")
