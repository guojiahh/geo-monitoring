#!/usr/bin/env python3
"""Build the public GitHub Pages demo from the checked-in synthetic fixture."""

from __future__ import annotations

import argparse
from collections import defaultdict
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "geo-scope-pipeline"
FIXTURE = ENGINE / "examples/reader-brand.example"
LANDING = ROOT / "docs/demo"
ASSETS = (
    "index.html",
    "demo.css",
    "demo.js",
    "showcase/estee-lauder.html",
    "showcase/estee-lauder-preview.png",
    "showcase/estee-lauder-source.pdf",
    "showcase/estee-lauder-supplement.pdf",
    "showcase/rio.html",
    "showcase/rio-preview.jpg",
)

sys.path.insert(0, str(ENGINE))
from geo import blend, intents, metrics, qbank, report, report_board, report_html, report_reader, sources

DISCLOSURE = "演示数据｜品牌、回答及评分均为虚构，未调用模型接口。"
NAV = f"""
<nav id="geo-demo-nav" aria-label="演示导航">
  <a href="index.html">← 返回演示首页</a>
  <span>{DISCLOSURE}</span>
</nav>
"""
NAV_CSS = """
#geo-demo-nav{display:flex;flex-wrap:wrap;align-items:center;gap:.4rem 1.2rem;
padding:.75rem max(1rem,calc((100% - 1320px)/2));background:#f2f7f4;color:#23483f;
border-bottom:1px solid #d7e5df;font:normal 14px/1.6 system-ui,sans-serif}
#geo-demo-nav a{color:#16483d;font-weight:700;text-decoration:underline;text-underline-offset:.17em}
#geo-demo-nav a:focus-visible{outline:2px solid #16483d;outline-offset:3px}
"""
REPORT_CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f6f8f7;color:#192e29;font:16px/1.75 system-ui,sans-serif}
main{max-width:960px;margin:auto;padding:2rem 1.2rem 4rem}
article>div,article>p{margin:.6rem 0}
h1,h2,h3,h4{line-height:1.28}
h1{font-size:clamp(1.8rem,5vw,2.6rem)}
h2{margin-top:2.2rem;border-bottom:1px solid #dce7e2;padding-bottom:.4rem}
h3{margin-top:1.5rem}
blockquote{margin:.8rem 0;padding:.2rem .8rem;border-left:3px solid #9ebfb2;color:#405a52}
a{color:#155848}
code{overflow-wrap:anywhere;background:#eaf1ee;padding:.08em .2em}
.md-tw{overflow-x:auto}
table{width:100%;background:#fff;border-collapse:collapse;font-size:.9rem}
th,td{padding:.55rem .65rem;border:1px solid #dce7e2;text-align:left}
th{background:#e8f0ec}
"""

# Existing report templates describe live collection. These phrases are changed
# only in the synthetic site copies, never in the production renderers.
DEMO_COPY = (
    ("以真实用户视角构造", "用"),
    ("个分层问题，共发起", "个分层问题和"),
    ("次真实接口调用，逐条记录模型回答后计算各项指标。", "份合成回答演示指标计算。"),
    ("以真实用户视角，在", "示例使用"),
    ("个 AI 入口发起", "个虚构平台的"),
    ("次真实接口调用，逐条记录模型回答，", "份合成回答，"),
    ("所有数据来自真实接口调用，原始响应存档于 data/raw/（按平台 tag 分目录），可复核。本报告不含任何人工编造数据。", DISCLOSURE),
    ("所有数字来自真实接口调用，原始响应逐条落盘，可复核。", "所有数字均根据示例回答计算。"),
    ("<b>真实数据声明：</b>所有数据来自真实接口调用，原始响应逐条存档于 <code>data/raw/</code>，评审证据与评分标准全部落盘，可逐项复核，无任何虚构数据。", f"<b>演示说明：</b>{DISCLOSURE}"),
    ("本报告不含任何估算值、行业均值引用或第三方数据源。每个百分比都由本轮 ", "每个百分比均根据本页 "),
    ("次真实 API 调用逐条计数得到，原始回答与裁判引文全部落盘，可按任意一条数字反查到具体是哪次调用、哪个平台、原话是什么。", "份合成回答逐条计算，可查看回答示例与评分引文。"),
    ("本报告全部数字由实测生成，无估算、无外部数据引用。", DISCLOSURE),
    ("均可对照附录证据链中的原始响应文件复核。", "可对照附录中的回答记录标识，在演示阅读版查阅。"),
    ("分层指标由同一批真实调用按题目 tier 拆分（加权口径），n 见各行末列，可溯源至 data/raw/。", "分层指标按同一批演示问题的层级计算，n 见各行末列。"),
    ("同一批问题在各 AI 入口分别独立采集：免费版代表大众用户的真实入口，Pro 代表深度用户。分平台明细与加权合成并排给出：", "以下对照同一批问题的两个演示平台及其加权结果："),
    ("矩阵各行基于同一批真实调用样本计算，n 见各行末列，明细可溯源至 data/raw/。", "矩阵各行基于同一批演示回答计算，n 见各行末列。"),
    ("信源统计来自各次回答附带的真实引用链接，原始记录存档于 data/raw/。", "信源统计使用合成回答中的演示链接。"),
    ("上述文件均为采集时原样落盘的模型响应（data/raw/<平台tag>/ 目录），不可变、可回放，供逐项复核。", "可在交互阅读版按问题和平台查看合成回答。"),
    ("回溯到原始回答文件复核", "对照附录中的合成回答"),
    ("题库、评分标准、加权公式与原始文件——每个数字可复核。", "查阅题库、合成回答和加权公式。"),
    ("评分标准由模型「—」自建后用于逐条自评（量表 —），rubric 原始记录：—。", "演示提供编写的评分与对应摘录。"),
    ("五步做完一份报告", "正式监测流程"),
    ("，双平台并行采集，断点续采保证零遗漏。", "（模拟日期）。"),
    ("均基于真实调用逐条计算", "均基于演示回答逐条计算"),
    ("本轮实测值", "本轮演示值"),
    ("由实测数字", "由演示数据"),
    ("真实调用次数", "合成回答数量"),
    ("次真实调用", "份合成回答"),
    ("真实接口调用", "合成回答"),
    ("条真实回答", "份合成回答"),
    ("原始响应文件", "演示回答记录"),
    ("采集时间窗", "模拟时间窗"),
    ("实测完成日", "演示日期"),
    ("实测区间", "模拟时间段"),
    ("<br>实测 ", "<br>演示 "),
)


def summarize(results: dict) -> None:
    """Fill the report views using the same aggregation functions as the runner."""
    meta = results["meta"]
    questions, responses = results["questions"], results["responses"]
    platforms = meta["platforms"]
    aliases = {meta["brand"]: meta["aliases"]}
    aliases.update({name: [name] for name in results["competitors"]})
    scores = defaultdict(list)
    for score in results["scores"] + results["competitor_scores"]:
        scores[score["subject"]].append(score)

    by_platform = {}
    for platform in platforms:
        tag = platform["tag"]
        answers = [answer for answer in responses if answer["platform_tag"] == tag]
        by_platform[tag] = {
            subject: metrics.aggregate(answers, scores[subject], names)
            for subject, names in aliases.items()
        }

    buckets = {
        "by_intent_group": intents.group_of,
        "by_scene": qbank.track_of,
        "by_persona": lambda question: question.get("persona"),
    }
    dimensions = {}
    for view, identify in buckets.items():
        dimensions[view] = blend.by_bucket(
            questions, responses, scores, aliases, platforms,
            lambda question: identify(question) if question["tier"] != "L4" else None,
        )

    tiers = {question["id"]: question["tier"] for question in questions}
    groups = {"natural": [], "l4": []}
    for answer in responses:
        group = "l4" if tiers[answer["question_id"]] == "L4" else "natural"
        groups[group].append(answer)
    results["metrics"] = {
        "by_platform": by_platform,
        "weighted": blend.combine(by_platform, platforms),
        "by_tier": blend.by_tier(questions, responses, scores, aliases, platforms),
        "natural": blend.natural(questions, responses, scores, aliases, platforms),
        **dimensions,
        "outcomes": {
            "threshold": metrics.RECOMMEND_THRESHOLD,
            **{
                group: {
                    subject: metrics.outcome_dist(answers, scores[subject], list(names) + [subject])
                    for subject, names in aliases.items()
                }
                for group, answers in groups.items()
            },
        },
    }
    citations = [citation for answer in responses for citation in answer["citations"]]
    results["sources"] = {"clusters": sources.cluster(citations), "total_citations": len(citations)}
    for answer in responses:
        answer["raw_file"] = "合成回答"


def relabel_demo(text: str) -> str:
    for original, synthetic in DEMO_COPY:
        text = text.replace(original, synthetic)
    return text


def add_navigation(page: str) -> str:
    page = page.replace("</head>", f"<style>{NAV_CSS}</style></head>", 1)
    return re.sub(r"<body\b[^>]*>", lambda match: match[0] + NAV, page, count=1)


def markdown_page(markdown: str) -> str:
    body = report_html._md_render(escape(markdown, quote=False))
    body = re.sub(r'<div class="md-h md-h([1-4])">([^\n]*?)</div>', r'<h\1>\2</h\1>', body)
    body = re.sub(r"<div>&gt;\s*([^\n]*?)</div>", r"<blockquote>\1</blockquote>", body)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Markdown 报告 · GEO 监测演示</title>
<style>{REPORT_CSS}</style>
</head>
<body>
<main>
<p><a href="report.md" download>下载 Markdown 原文</a></p>
<article>{body}</article>
</main>
</body>
</html>
"""


def build(output: Path) -> None:
    static_files = {name: (LANDING / name).read_bytes() for name in ASSETS}
    results_bytes = (FIXTURE / "results.json").read_bytes()
    results = json.loads(results_bytes)
    content = json.loads((FIXTURE / "content.json").read_bytes())
    reader = report_reader.render(results, content, FIXTURE, results_sha256=sha256(results_bytes).hexdigest())
    summarize(results)
    markdown = relabel_demo(report.render(results))
    heading, _, remainder = markdown.partition("\n")
    markdown = f"{heading}\n\n> {DISCLOSURE}\n{remainder}\n"
    pages = {
        "reader.html": reader,
        "board.html": relabel_demo(report_board.render(results)),
        "data-report.html": relabel_demo(report_html.render_html(results)),
        "report.html": markdown_page(markdown),
    }
    output.mkdir(parents=True)
    for name, data in static_files.items():
        asset = output / name
        asset.parent.mkdir(parents=True, exist_ok=True)
        asset.write_bytes(data)
    for name, page in pages.items():
        (output / name).write_text(add_navigation(page), encoding="utf-8")
    (output / "report.md").write_text(markdown, encoding="utf-8")
    (output / ".nojekyll").touch()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path, help="新的静态站点输出目录")
    args = parser.parse_args()
    output = args.output_dir.expanduser()
    if output.exists():
        parser.error(f"输出目录已存在：{output}")
    build(output)
    print(f"GitHub Pages 演示已生成：{output.resolve()}")


if __name__ == "__main__":
    main()
