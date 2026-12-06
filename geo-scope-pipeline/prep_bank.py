#!/usr/bin/env python3
"""品牌 → 调研 + 题库，落到任务目录。run.py 之前的那一步。

调研、出题、汰选、落盘一次做完；多主体出题按 autogen 的默认口径走（默认 4 个视角轮转）。
出题默认走智谱 GLM（环境变量 ZHIPU_API_KEY），降级到豆包（ARK_API_KEY），见 geo/autogen.py。

用法：
  python3 prep_bank.py 追觅 --out data/dreame \\
      --aliases "追觅科技,Dreame" --industry "扫地机器人" \\
      --competitors "石头,科沃斯,云鲸" --quota 8,18,15,9
"""
import argparse
import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from geo import autogen  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("brand")
    ap.add_argument("--out", required=True, help="任务目录，落 research.json / questions.json")
    ap.add_argument("--aliases", default="")
    ap.add_argument("--industry", default="")
    ap.add_argument("--competitors", default="", help="竞品提示，逗号分隔（只是提示，仍过出处闸）")
    ap.add_argument("--quota", default="8,18,15,9", help="L1,L2,L3,L4")
    ap.add_argument("--n-competitors", type=int, default=8)
    ap.add_argument("--vantages", type=int, default=None,
                    help="多主体出题视角数；不传走 autogen 默认（{}）".format(
                        autogen.DEFAULT_VANTAGES))
    a = ap.parse_args()

    l1, l2, l3, l4 = [int(x) for x in a.quota.split(",")]
    quota = {"L1": l1, "L2": l2, "L3": l3, "L4": l4}
    kw = {} if a.vantages is None else {"n_vantages": a.vantages}
    research, questions, plog = autogen.generate(
        a.brand,
        industry=a.industry,
        competitors_hint=a.competitors,
        aliases=[x.strip() for x in a.aliases.split(",") if x.strip()],
        quota=quota, n_competitors=a.n_competitors,
        log=lambda *x: print("   ", *x, flush=True), **kw)

    d = Path(a.out)
    d.mkdir(parents=True, exist_ok=True)
    (d / "research.json").write_text(json.dumps(research, ensure_ascii=False, indent=1))
    (d / "questions.json").write_text(json.dumps(questions, ensure_ascii=False, indent=1))
    (d / "qbank_prune_log.json").write_text(json.dumps(plog, ensure_ascii=False, indent=1))

    print("\n竞品：", [c["name"] for c in research["competitors"]])
    print("画像：", [p.get("name") for p in research.get("personas", [])])
    print("赛道：", [t.get("name") for t in research.get("tracks", [])])
    print("题量：", len(questions),
          dict(collections.Counter(q.get("tier") for q in questions)))
    print("视角：", dict(collections.Counter(
        q.get("origin_subject") for q in questions if q.get("origin_subject"))))
    print("场景：", dict(collections.Counter(
        q.get("track") for q in questions if q.get("tier") != "L4")))
    print("→", d)


if __name__ == "__main__":
    main()
