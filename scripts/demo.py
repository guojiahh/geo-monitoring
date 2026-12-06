#!/usr/bin/env python3
"""Build the sample project and render four reports from fictional data offline."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from manage_files import beijing_today


SOURCE = Path(__file__).resolve().parents[1]
ENGINE = "geo-scope-pipeline"
FIXTURE = Path(ENGINE) / "examples/reader-brand.example"
BRAND_ID = "geo-demo"
REPORT_TYPE = "GEO演示"
TEMPLATES = {
    "geo-board": ".html",
    "geo-data-report": "_数据版.html",
    "geo-markdown": ".md",
    "geo-visibility-reader": "_阅读版.html",
}


def write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(root: Path, script: str, *args: str) -> None:
    subprocess.run([sys.executable, "-B", f"scripts/{script}.py", *args], cwd=root, check=True)


def prepare_workspace(root: Path) -> None:
    directories = ("defaults", "docs", "templates", f"{ENGINE}/geo",
                   f"{ENGINE}/docs", f"{ENGINE}/config/weighting", FIXTURE)
    for directory in directories:
        shutil.copytree(SOURCE / directory, root / directory,
                        ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
    for filename in ("README.md", "LICENSE"):
        shutil.copy2(SOURCE / ENGINE / filename, root / ENGINE / filename)
    (root / "examples").mkdir()
    shutil.copy2(SOURCE / "examples/README.md", root / "examples/README.md")
    (root / "scripts").mkdir()
    for script in ("geo_layers.py", "geo_project.py", "manage_files.py"):
        shutil.copy2(SOURCE / "scripts" / script, root / "scripts" / script)
    (root / "reports").mkdir()
    (root / "reports/README.md").write_text(
        "# 演示报告库\n\n## 报告索引\n\n| 项目 | 日期 | 报告类型 | 版本 | 状态 | 入口 |\n"
        "|---|---|---|---|---|---|\n", encoding="utf-8",
    )
    (root / "work").mkdir()
    (root / "work/README.md").write_text(
        "# 演示工程任务\n\n| 任务 | 用途 | 状态 | 关联项目 |\n|---|---|---|---|\n",
        encoding="utf-8",
    )


def prepare_project(root: Path, fixture: dict) -> Path:
    meta = fixture["meta"]
    run(root, "manage_files", "new-brand", "--name", meta["brand"], "--id", BRAND_ID)
    data = root / ENGINE / "data" / BRAND_ID
    materials = data / "sample"
    shutil.copytree(root / FIXTURE, materials)
    questions = fixture["questions"]
    write_json(materials / "questions.json", questions)
    write_json(materials / "research.json", {
        "brand": meta["brand"],
        "summary": "虚构演示品牌及竞品",
        "competitors": [item if isinstance(item, dict) else {"name": item}
                        for item in fixture["competitors"]],
        "personas": [{"name": name} for name in sorted({q.get("persona", "示例用户") for q in questions})],
    })
    project_path = root / "projects" / BRAND_ID / "project.json"
    project = json.loads(project_path.read_text(encoding="utf-8"))
    source_prefix = f"data/{BRAND_ID}/sample"
    project["config"]["brand"]["aliases"] = meta["aliases"]
    project["config"]["inputs"] = {
        "competitors_file": f"{source_prefix}/research.json",
        "questions_file": f"{source_prefix}/questions.json",
        "tier_quota": dict(Counter(question["tier"] for question in questions)),
        "n_questions": len(questions),
    }
    project["config"]["platforms"] = {
        "set": [platform["tag"] for platform in meta["platforms"]],
        "weights": {platform["tag"]: platform["weight"] for platform in meta["platforms"]},
    }
    project["report_types"][REPORT_TYPE] = {"templates": list(TEMPLATES)}
    write_json(project_path, project)
    return materials


def mark_demo_complete(root: Path, batch: Path, stem: str) -> None:
    batch.joinpath("README.md").write_text(
        "# GEO 离线演示\n\n"
        "- 状态：演示已生成，数据与品牌均为虚构。\n"
        f"- 主文件：[仪表盘](03-交付/{stem}.html) · [阅读版](03-交付/{stem}_阅读版.html)\n"
        "- 资料来源：与演示一同分发的合成问题、回答及引用。\n"
        "- 检测时间：离线演示，无实际采集。\n"
        "- 渲染记录位于 `02-过程/`。\n",
        encoding="utf-8",
    )
    index = root / "reports/README.md"
    text = index.read_text(encoding="utf-8")
    index.write_text(text.replace("准备中，尚无正式交付件", "演示已生成（虚构数据）"), encoding="utf-8")
    run(root, "manage_files", "refresh-catalog")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="新建目录；省略时使用系统临时目录")
    args = parser.parse_args()
    if args.output_dir:
        requested = args.output_dir.expanduser()
        try:
            requested.mkdir(parents=True)
        except FileExistsError:
            parser.error(f"输出目录已存在：{requested}")
        root = requested.resolve()
    else:
        root = Path(tempfile.mkdtemp(prefix="geo-monitoring-demo-")).resolve()
    print(f"离线演示目录：{root}", flush=True)

    fixture = json.loads((SOURCE / FIXTURE / "results.json").read_text(encoding="utf-8"))
    prepare_workspace(root)
    materials = prepare_project(root, fixture)
    date = beijing_today()
    brand = fixture["meta"]["brand"]
    batch_name = f"{date}_{REPORT_TYPE}_v01"
    batch = root / "reports" / brand / batch_name
    stem = f"{date}_{brand}_{REPORT_TYPE}_v01"
    run(root, "manage_files", "new-report", "--project", BRAND_ID,
        "--type", REPORT_TYPE, "--date", date, "--version", "v01")
    run(root, "geo_project", "build-config", BRAND_ID,
        "--type", REPORT_TYPE, "--date", date, "--version", "v01")
    for template, suffix in TEMPLATES.items():
        output = batch / "03-交付" / (stem + suffix)
        options = ("--set", f"content={materials / 'content.json'}") if template == "geo-visibility-reader" else ()
        run(root, "geo_project", "render", BRAND_ID, "--type", REPORT_TYPE, "--template", template,
            "--results", str(materials / "results.json"), "--out", str(output), *options)
    mark_demo_complete(root, batch, stem)
    print(f"阅读版：{batch / '03-交付' / (stem + TEMPLATES['geo-visibility-reader'])}")


if __name__ == "__main__":
    main()
