#!/usr/bin/env python3
"""骨架冒烟：契约示例可解析、必备字段齐全、config 合法。"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

results = json.loads((ROOT / "fixtures" / "results.sample.json").read_text())
for key in ("meta", "questions", "competitors", "responses", "rubric",
            "scores", "metrics", "sources", "impressions"):
    assert key in results, f"contract missing key: {key}"

for r in results["responses"]:
    for key in ("id", "question_id", "raw_file", "answer_text", "mentioned", "citations"):
        assert key in r, f"response missing: {key}"

cfg = json.loads((ROOT / "fixtures" / "config.sample.json").read_text())
assert cfg["brand"] == "青禾思维"
assert cfg["api_key_env"] == "ARK_API_KEY"
assert abs(sum(p["weight"] for p in cfg["platforms"]) - 1.0) < 1e-9, "platform weights must sum to 1"
assert sum(cfg["tier_quota"].values()) == cfg["n_questions"]
assert "ark-" not in json.dumps(cfg), "config must not contain literal key material"

# v2 契约新增字段
assert results["meta"]["platforms"], "meta.platforms required in v2"
for r in results["responses"]:
    assert "platform_tag" in r
for view in ("by_platform", "weighted", "by_tier", "natural"):
    assert view in results["metrics"], f"metrics.{view} required in v2"

fx = json.loads((ROOT / "fixtures" / "normalized_responses.json").read_text())
assert len(fx["items"]) >= 3

print("smoke OK")
