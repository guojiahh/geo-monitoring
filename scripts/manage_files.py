#!/usr/bin/env python3
"""Create organized local workspaces and check the existing file layout."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date, datetime
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata
from urllib.parse import quote, unquote, urlsplit
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
REPORT_DIRS = ("01-资料", "02-过程", "03-交付")
ROOT_FILES = {"AGENTS.md", "README.md", "package.json", ".gitignore", ".DS_Store"}
ROOT_DIRS = {"assets", "defaults", "docs", "examples", "geo-scope-pipeline", "lib", "projects", "templates",
             "reports", "scripts", "tests", "work", ".git", ".github", ".codex", ".agents",
             ".aws", "node_modules", ".venv", ".pytest_cache", "__pycache__"}
DISALLOWED_DELIVERY_SUFFIXES = {
    ".key", ".pem", ".p12", ".pfx", ".sqlite", ".sqlite3", ".db", ".log",
    ".py", ".pyc", ".mjs", ".sh", ".command", ".bat", ".ps1",
}
LINK_RE = re.compile(r"!?\[[^\]\n]*\]\(\s*(<[^>]+>|[^\s)]+)(?:\s+[^)]*)?\)")
HOME_MARKER = "<!-- generated-by: scripts/manage_files.py brand-catalog-v1 -->"
READABLE_SUFFIXES = {".pdf", ".html", ".md", ".docx", ".xlsx", ".pptx", ".csv", ".tsv"}


def slug(value: str) -> str:
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value) or len(value) > 80:
        raise argparse.ArgumentTypeError("固定标识与工程前缀须为小写 ASCII slug，如 example-brand")
    return value


def table_rows(text: str, section: str | None) -> list[list[str]]:
    """Read one Markdown table; the master tables remain the only manual sources."""
    lines = text.splitlines()
    start = 0
    if section:
        matches = [i for i, line in enumerate(lines) if line.strip() == section]
        if not matches:
            return []
        if len(matches) != 1:
            raise ValueError(f"索引章节重复：{section}")
        start = matches[0] + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines)) if section else len(lines)
    separator = next((i for i in range(start, end)
                      if re.fullmatch(r"\s*\|[\s:|\-]+\|\s*", lines[i])), None)
    if separator is None:
        if section:
            raise ValueError(f"索引章节缺少表格：{section}")
        return []
    rows = []
    for line in lines[separator + 1:end]:
        if not line.lstrip().startswith("|"):
            break
        rows.append([cell.strip().replace(r"\|", "|")
                     for cell in re.split(r"(?<!\\)\|", line.strip())[1:-1]])
    return rows


def cell_link(text: str, base: Path) -> Path | None:
    for match in LINK_RE.finditer(text):
        parsed = urlsplit(match.group(1).strip("<>"))
        if not parsed.scheme and not parsed.netloc and parsed.path:
            return (base / unquote(parsed.path)).resolve()
    return None


def brands_from_index(text: str, root: Path) -> list[dict[str, str]]:
    brands = []
    names, ids, prefixes = set(), set(), set()
    for cells in table_rows(text, "## 品牌导航"):
        if len(cells) != 4:
            raise ValueError("品牌导航必须是品牌、固定标识、工程任务前缀、运行数据四列")
        match = LINK_RE.fullmatch(cells[0])
        if not match:
            raise ValueError("品牌导航的品牌须链接到该品牌 README.md")
        name = component(re.match(r"\[([^]]+)\]", cells[0]).group(1))
        brand_id, prefix = slug(cells[1]), slug(cells[2])
        if name in names or brand_id in ids or prefix in prefixes:
            raise ValueError(f"品牌名称、固定标识或工程前缀重复：{name} / {brand_id}")
        if cell_link(cells[0], root / "reports") != (root / "reports" / name / "README.md").resolve():
            raise ValueError(f"品牌首页路径与名称不符：{name}")
        expected = root / "geo-scope-pipeline/data" / brand_id
        ensure_inside(expected, root)
        if cell_link(cells[3], root / "reports") != expected.resolve():
            raise ValueError(f"品牌数据路径与固定标识不符：{name}")
        brands.append({"name": name, "id": brand_id, "prefix": prefix})
        names.add(name); ids.add(brand_id); prefixes.add(prefix)
    for brand in brands:
        for other in brands:
            if brand is not other and (brand["name"] == other["id"]
                                      or brand["id"] == other["prefix"]):
                raise ValueError(f"品牌标识或工程前缀存在歧义：{brand['name']}")
    return brands


def find_brand(brands: list[dict[str, str]], value: str) -> dict[str, str] | None:
    return next((brand for brand in brands if value in {brand["name"], brand["id"]}), None)


def report_entries(text: str, root: Path) -> list[dict]:
    entries = []
    for cells in table_rows(text, "## 报告索引"):
        if len(cells) != 6:
            raise ValueError("报告索引必须保留原有六列")
        note = None
        for match in LINK_RE.finditer(cells[5]):
            candidate = cell_link(match.group(0), root / "reports")
            if candidate and candidate.name == "README.md" and candidate.is_relative_to(root / "reports"):
                relative = candidate.relative_to(root / "reports")
                if len(relative.parts) == 3:
                    note = candidate
                    break
        if note is None:
            raise ValueError(f"报告索引缺少批次说明入口：{cells[0]} / {cells[1]} / {cells[2]}")
        if note.parent.parent.name != cells[0]:
            raise ValueError(f"报告索引的品牌与批次路径不一致：{cells[0]} → {note}")
        parsed = re.fullmatch(r"(\d{4}-\d{2}-\d{2})_(.+)_(v\d{2,})", note.parent.name)
        if not parsed:
            raise ValueError(f"批次名称无法解析：{note.parent.name}")
        day, kind, revision = parsed.groups()
        calendar_date(day)
        delivery = note.parent / "03-交付"
        files = sorted((path for path in delivery.rglob("*")
                        if path.is_file() and path.suffix.lower() in READABLE_SUFFIXES),
                       key=lambda path: ({".pdf": 0, ".html": 1, ".md": 2}.get(path.suffix.lower(), 3), path.name)) if delivery.is_dir() else []
        entries.append({"name": cells[0], "date": day, "type": kind, "version": revision,
                        "status": cells[4], "note": note, "files": files})
    return entries


def home_link(label: str, path: Path, home: Path) -> str:
    return f"[{label}]({quote(os.path.relpath(path, home.parent), safe='/')})"


def markdown_cell(text: str) -> str:
    return text.replace("|", r"\|").replace("\n", " ")


def render_brand_home(brand: dict[str, str], master: str, root: Path) -> str:
    name, brand_id = brand["name"], brand["id"]
    home = root / "reports" / name / "README.md"
    entries = sorted((row for row in report_entries(master, root) if row["name"] == name),
                     key=lambda row: (row["date"], int(row["version"][1:]), row["type"]), reverse=True)
    lines = [HOME_MARKER, f"# {name} · 品牌目录", "",
             "本页由工具生成，品牌映射、报告状态与工程状态分别来自总索引，勿手工维护本页。",
             f"更新索引后运行 `python3 scripts/manage_files.py refresh-catalog`。", "",
             f"- 固定标识：`{brand_id}`。", f"- 工程任务前缀：`{brand['prefix']}`；新绑定任务使用 `{brand_id}`。",
             "- 原始运行数据：" + home_link("数据目录", root / "geo-scope-pipeline/data" / brand_id, home) + "。",
             "- 主索引：" + home_link("报告库", root / "reports/README.md", home) + "。"]
    contract = root / "docs" / f"{brand_id}-monitoring.md"
    if contract.is_file():
        lines.append("- 监测口径：" + home_link("品牌监测说明", contract, home) + "。")
    lines += ["", "## 各类最新可读交付", "",
              "仅选择总索引状态可作为当前阅读入口且交付目录确有文件的批次；准备稿及历史保留版仍在下方。", ""]
    latest = {}
    for row in entries:
        blocked = any(word in row["status"] for word in
                      ("准备", "待", "历史", "保留", "草稿", "候选", "进行中", "未交付", "替代", "撤回", "取消", "失败"))
        if row["files"] and not blocked:
            latest.setdefault(row["type"], row)
    if latest:
        lines += ["| 报告类型 | 日期 | 版本 | 状态 | 可读文件 |", "|---|---|---|---|---|"]
        for kind, row in sorted(latest.items()):
            main_stem = f"{row['date']}_{name}_{row['type']}_{row['version']}"
            file_links = []
            for path in row["files"]:
                purpose = path.stem.removeprefix(main_stem).lstrip("_") or "报告"
                file_links.append(home_link(f"{purpose} {path.suffix[1:].upper()}", path, home))
            links = " · ".join(file_links)
            lines.append(f"| {markdown_cell(kind)} | {row['date']} | {row['version']} | {markdown_cell(row['status'])} | {links} |")
    else:
        lines.append("尚无可作为当前阅读入口的交付件。")
    pending = [row for row in entries if any(word in row["status"] for word in ("准备", "待", "进行中"))
               and not any(word in row["status"] for word in ("历史", "保留", "替代", "取消"))]
    lines += ["", "## 准备中与待审核批次", ""]
    if pending:
        for row in pending:
            lines.append(f"- {home_link(row['note'].parent.name, row['note'], home)}：{row['status']}。")
    else:
        lines.append("无。")
    lines += ["", "## 完整批次记录", "", "| 批次 | 状态 | 资料入口 |", "|---|---|---|"]
    for row in entries:
        material = home_link("资料", row["note"].parent / "01-资料", home)
        lines.append(f"| {home_link(row['note'].parent.name, row['note'], home)} | {markdown_cell(row['status'])} | {material} |")
    if not entries:
        lines.append("| 尚无报告批次 | 准备中 | — |")
    lines += ["", "## 最近工程任务", "", "| 任务 | 用途 | 状态 |", "|---|---|---|"]
    work_index = root / "work/README.md"
    tasks = []
    if work_index.is_file():
        for cells in table_rows(work_index.read_text(encoding="utf-8"), None):
            if len(cells) != 4:
                raise ValueError("工程任务索引必须保留原有四列")
            note = cell_link(cells[0], root / "work")
            if not note:
                continue
            controlled_prefix = re.match(r"^\d{4}-\d{2}-\d{2}_(?:" +
                                         "|".join(re.escape(value) for value in {brand_id, brand["prefix"]}) + r")-", note.parent.name)
            associated = False
            for match in LINK_RE.finditer(cells[3]):
                target = cell_link(match.group(0), root / "work")
                if target and target.is_relative_to(home.parent):
                    associated = True
            if controlled_prefix or associated:
                tasks.append((note, cells[1], cells[2]))
    for note, purpose, status in sorted(tasks, key=lambda task: task[0].parent.name, reverse=True)[:12]:
        lines.append(f"| {home_link(note.parent.name, note, home)} | {markdown_cell(purpose)} | {markdown_cell(status)} |")
    if not tasks:
        lines.append("| 尚无关联工程任务 | — | — |")
    return "\n".join(lines) + "\n"


def generated_home_only(home: Path) -> None:
    if home.exists() and (not home.is_file() or not home.read_text(encoding="utf-8").startswith(HOME_MARKER + "\n")):
        raise ValueError(f"拒绝覆盖手工维护的品牌首页：{home}")


def refresh_catalog(root: Path, only: str | None = None) -> int:
    reports = root / "reports"
    with index_lock(reports):
        master = (reports / "README.md").read_text(encoding="utf-8")
        brands = brands_from_index(master, root)
        if only:
            brands = [brand for brand in brands if brand["name"] == only]
        prepared = []
        for brand in brands:
            home = reports / brand["name"] / "README.md"
            ensure_inside(home, root)
            generated_home_only(home)
            if not home.parent.is_dir():
                raise ValueError(f"品牌报告目录缺失：{home.parent}")
            prepared.append((home, render_brand_home(brand, master, root)))
        changed = 0
        for home, content in prepared:
            if not home.exists() or home.read_text(encoding="utf-8") != content:
                atomic_text(home, content)
                changed += 1
        return changed


def project_scaffold(brand: dict[str, str], today: str) -> tuple[str, str]:
    """新项目的 project.json 与 CONTEXT.md：全部沿用 defaults/，只写身份。"""
    doc = {
        "schema": 1, "id": brand["id"], "name": brand["name"], "work_prefix": brand["prefix"],
        "data_root": f"geo-scope-pipeline/data/{brand['id']}",
        "reports_root": f"reports/{brand['name']}", "context": "CONTEXT.md",
        "config": {"brand": {"name": brand["name"], "aliases": [brand["name"]], "industry": ""}},
        "report_types": {}, "report": {},
        "changelog": [{"date": today, "change": "登记项目；全部沿用默认配置与算法",
                       "evidence": "scripts/manage_files.py new-brand"}],
    }
    context = (f"# {brand['name']} · 项目上下文\n\n"
               "开始检测或制作报告前先读本页。状态：待补充。\n\n"
               "## 身份与边界\n\n"
               f"- 固定标识 `{brand['id']}`，工程任务前缀 `{brand['prefix']}`。\n"
               "- 主体与别名：待确认后写入 project.json 的 config.brand。\n"
               "- 题库与范围：待确认。\n\n"
               "## 配置相对默认值\n\n"
               "目前全部沿用[全项目默认](../../defaults/README.md)。改动写入 [project.json](project.json)，"
               f"用 `python3 scripts/geo_project.py diff {brand['id']}` 查看。\n\n"
               "## 已确认的决定\n\n- 暂无。\n")
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n", context


def new_brand(args: argparse.Namespace, root: Path) -> Path:
    reports = root / "reports"
    index = reports / "README.md"
    ensure_inside(index, root)
    home = reports / args.name / "README.md"
    data = root / "geo-scope-pipeline/data" / args.id
    project_dir = root / "projects" / args.id
    ensure_inside(home, root); ensure_inside(data, root); ensure_inside(project_dir, root)
    brand = {"name": args.name, "id": args.id, "prefix": args.work_prefix or args.id}
    with index_lock(reports):
        original = index.read_text(encoding="utf-8")
        brands = brands_from_index(original, root)
        for old in brands:
            if (old["name"] == brand["name"] or old["id"] == brand["id"]
                    or old["prefix"] == brand["prefix"] or old["name"] == brand["id"]
                    or old["id"] == brand["name"] or old["id"] == brand["prefix"]
                    or old["prefix"] == brand["id"]):
                raise ValueError(f"品牌名称、固定标识或工程前缀已注册或存在歧义：{old['name']}")
        if home.exists() or home.is_symlink():
            raise FileExistsError(f"品牌首页已存在，拒绝覆盖：{home}")
        if project_dir.exists() or project_dir.is_symlink():
            raise FileExistsError(f"项目目录已存在，拒绝覆盖：{project_dir}")
        if "## 品牌导航" not in original.splitlines():
            heading = "## 报告索引"
            if heading not in original.splitlines():
                raise ValueError("报告主索引缺少“报告索引”章节")
            original_with_nav = original.replace(heading, "## 品牌导航\n\n| 品牌 | 固定标识 | 工程任务前缀 | 运行数据 |\n|---|---|---|---|\n\n" + heading, 1)
        else:
            original_with_nav = original
        link = quote(f"{args.name}/README.md", safe="/")
        row = (f"| [{args.name}]({link}) | {args.id} | {brand['prefix']} | "
               f"[数据](../geo-scope-pipeline/data/{args.id}/) |")
        updated = index_with_row(original_with_nav, link, row, "## 品牌导航")
        content = render_brand_home(brand, updated, root)
        created_dirs = []
        created_home = False
        created_files: list[Path] = []
        try:
            for directory in [home.parent, data, project_dir]:
                missing = []
                cursor = directory
                while not cursor.exists():
                    missing.append(cursor)
                    cursor = cursor.parent
                for path in reversed(missing):
                    path.mkdir()
                    created_dirs.append(path)
                if not directory.is_dir():
                    raise ValueError(f"预期目录处已有文件：{directory}")
            with home.open("x", encoding="utf-8") as handle:
                created_home = True
                handle.write(content)
            for name, text in zip(("project.json", "CONTEXT.md"),
                                  project_scaffold(brand, beijing_today())):
                with (project_dir / name).open("x", encoding="utf-8") as handle:
                    created_files.append(project_dir / name)
                    handle.write(text)
            atomic_text(index, updated)
        except BaseException:
            for file in reversed(created_files):
                file.unlink()
            if created_home:
                home.unlink()
            for directory in reversed(created_dirs):
                directory.rmdir()
            raise
    return home


def component(value: str) -> str:
    """Validate a human-readable single filename component, including Markdown use."""
    if (not value or value != value.strip() or value.startswith(".")
            or len(value.encode("utf-8")) > 160
            or any(unicodedata.category(char).startswith("C") for char in value)
            or any(char in value for char in '/\\[]()|<>`*?!#:"')
            or value.endswith(".")):
        raise argparse.ArgumentTypeError("名称须为单个普通名称，不能含路径分隔符、控制符或 Markdown 特殊符号")
    return value


def calendar_date(value: str) -> str:
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError
        date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("日期必须是有效的 YYYY-MM-DD") from exc
    return value


def version(value: str) -> str:
    if not re.fullmatch(r"v\d{2,}", value) or int(value[1:]) < 1:
        raise argparse.ArgumentTypeError("版本必须是 v01、v02 等格式")
    return value


def beijing_today() -> str:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()


def ensure_inside(path: Path, root: Path) -> None:
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"路径指向项目范围外：{path}")


@contextmanager
def index_lock(folder: Path):
    lock = folder / ".manage-files.lock"
    ensure_inside(lock, folder)
    with lock.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def index_with_row(text: str, link: str, row: str,
                   section_title: str | None = "## 报告索引") -> str:
    if any(unquote(match.group(1).strip("<>")) == unquote(link)
           for match in LINK_RE.finditer(text)):
        raise ValueError("索引已存在该条目，请核对原记录；未创建或覆盖文件")
    lines = text.splitlines(keepends=True)
    section = next((i for i, line in enumerate(lines)
                    if line.strip() == section_title), None) if section_title else -1
    if section is None:
        raise ValueError("reports/README.md 缺少“报告索引”章节")
    separator = next((i for i in range(section + 1, len(lines))
                      if re.fullmatch(r"\s*\|[\s:|\-]+\|\s*", lines[i])), None)
    if separator is None or not lines[separator - 1].lstrip().startswith("|"):
        raise ValueError("索引表格式无法识别；未创建文件")
    lines.insert(separator + 1, row + "\n")
    return "".join(lines)


def atomic_text(path: Path, content: str) -> None:
    """Replace one text file without exposing a partially written index."""
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=path.parent, prefix=".index-", delete=False) as handle:
            temp_name = handle.name
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, (path.stat().st_mode & 0o777) if path.exists() else 0o644)
        os.replace(temp_name, path)
        temp_name = None
    finally:
        if temp_name:
            Path(temp_name).unlink(missing_ok=True)


def make_tree(target: Path, folders: tuple[str, ...], readme: str) -> None:
    """Create exclusively; on failure remove only this command's own new empty tree."""
    target.mkdir()  # Refuse existing files, directories, and symlinks.
    try:
        for folder in folders:
            (target / folder).mkdir()
        with (target / "README.md").open("x", encoding="utf-8") as handle:
            handle.write(readme)
    except BaseException:
        rollback_tree(target, folders, readme)
        raise


def rollback_tree(target: Path, folders: tuple[str, ...], readme: str) -> None:
    # Never recurse or remove any pre-existing / unexpected files.
    note = target / "README.md"
    if note.is_file() and note.read_text(encoding="utf-8") == readme:
        note.unlink()
    for folder in reversed(folders):
        path = target / folder
        if path.is_dir():
            path.rmdir()  # Fails safely if another process added content.
    target.rmdir()


def new_report(args: argparse.Namespace, root: Path) -> Path:
    reports = root / "reports"
    index = reports / "README.md"
    ensure_inside(index, root)
    if not index.is_file():
        raise ValueError("请先建立 reports/README.md 报告索引")
    brand = None
    with index_lock(reports):
        original = index.read_text(encoding="utf-8")
        brands = brands_from_index(original, root)
        brand = find_brand(brands, args.project)
        project = brand["name"] if brand else args.project
        if "## 品牌导航" in original.splitlines() and brand is None and project not in {"系统验收", "系统配置"}:
            raise ValueError("品牌尚未注册，请先执行 new-brand --name 品牌名称 --id 固定标识")
        if brand:
            generated_home_only(reports / project / "README.md")
        batch_name = f"{args.date}_{args.type}_{args.version}"
        target = reports / project / batch_name
        ensure_inside(target, reports)
        link = quote(f"{project}/{batch_name}/README.md", safe="/")
        readme = (f"# {project} · {args.type} · {args.version}\n\n"
              f"- 日期：{args.date}（北京时间）。\n"
              "- 状态：准备中，尚无正式交付件。\n"
              "- 主文件：待生成。\n"
              "- 资料与证据来源：待补充；运行数据保留原位，在此记录路径。\n"
              "- 检测时间范围：待执行后填写。\n"
              "- 版本说明：新建独立批次。\n\n"
              "资料放入 `01-资料/`；草稿、分析源文件放入 `02-过程/`；"
              "完成的报告与附件放入 `03-交付/`。\n\n"
              f"交付文件主名：`{args.date}_{project}_{args.type}_{args.version}`。\n\n"
              "交付或状态更新后，同步维护本说明及 [报告总索引](../../README.md)。\n")
        row = (f"| {project} | {args.date} | {args.type} | {args.version} | "
           f"准备中，尚无正式交付件 | [批次说明]({link}) |")
        updated = index_with_row(original, link, row)
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"批次已存在，拒绝覆盖：{target}")
        project_created = not target.parent.exists()
        target.parent.mkdir(exist_ok=True)
        try:
            make_tree(target, REPORT_DIRS, readme)
            try:
                atomic_text(index, updated)
            except BaseException:
                rollback_tree(target, REPORT_DIRS, readme)
                raise
        except BaseException:
            if project_created:
                target.parent.rmdir()
            raise
    if brand:
        refresh_after_create(root, brand, target)
    return target


def new_work(args: argparse.Namespace, root: Path) -> Path:
    brand = None
    task_name = args.name
    if args.brand:
        master = (root / "reports/README.md").read_text(encoding="utf-8")
        brand = find_brand(brands_from_index(master, root), args.brand)
        if not brand:
            raise ValueError(f"品牌尚未注册：{args.brand}；请先执行 new-brand")
        generated_home_only(root / "reports" / brand["name"] / "README.md")
        if not task_name.startswith(brand["id"] + "-"):
            task_name = brand["id"] + "-" + task_name
    target = root / "work" / f"{args.date}_{task_name}"
    ensure_inside(target, root)
    brand_home = root / "reports" / brand["name"] / "README.md" if brand else None
    association = home_link(brand["name"], brand_home, target / "README.md") if brand else "待补充"
    readme = (f"# {task_name}\n\n- 日期：{args.date}（北京时间）。\n"
              "- 状态：准备中。\n- 用途：待补充。\n"
              f"- 关联报告或任务：{association}。\n"
              + (f"- 品牌标识：`{brand['id']}`。\n" if brand else "") +
              "- 输入与运行数据位置：待补充。\n\n"
              "`scripts/` 放本任务的一次性脚本；`outputs/` 放临时结果与截图；"
              "`logs/` 放日志。正式交付件归档至 `reports/`；"
              "可复用工具经整理后放入项目 `scripts/`。\n")
    work = target.parent
    work.mkdir(exist_ok=True)
    index = work / "README.md"
    ensure_inside(index, root)
    if not index.is_file():
        raise ValueError("请先建立含任务索引表的 work/README.md")
    folders = ("scripts", "outputs", "logs")
    link = quote(f"{target.name}/README.md", safe="/")
    work_association = home_link(brand["name"], brand_home, index) if brand else "待关联"
    row = f"| [{target.name}]({link}) | 待补充 | 准备中 | {work_association} |"
    with index_lock(work):
        updated = index_with_row(index.read_text(encoding="utf-8"), link, row, None)
        make_tree(target, folders, readme)
        try:
            atomic_text(index, updated)
        except BaseException:
            rollback_tree(target, folders, readme)
            raise
    if brand:
        refresh_after_create(root, brand, target)
    return target


def refresh_after_create(root: Path, brand: dict[str, str], target: Path) -> None:
    try:
        refresh_catalog(root, brand["name"])
    except (OSError, ValueError, argparse.ArgumentTypeError) as exc:
        raise ValueError(f"目录与主索引已创建并保留：{target}；品牌首页刷新失败：{exc}。"
                         "修复原因后运行 refresh-catalog 即可重建视图，不要重复创建批次。") from exc


def local_links(file: Path) -> list[Path]:
    # Ignore fenced code examples; do not follow network links or read targets.
    content = re.sub(r"```.*?```", "", file.read_text(encoding="utf-8"), flags=re.S)
    found = []
    for match in LINK_RE.finditer(content):
        ref = match.group(1).strip("<>")
        parsed = urlsplit(ref)
        if parsed.scheme or parsed.netloc or not parsed.path:
            continue
        found.append((file.parent / unquote(parsed.path)).resolve())
    return found


def check(root: Path) -> list[str]:
    root = root.resolve()
    errors = []
    for path in sorted(root.iterdir()):
        allowed = ROOT_DIRS if path.is_dir() else ROOT_FILES
        if path.name not in allowed:
            errors.append(f"根目录出现未归类项目：{path.name}")
    reports = root / "reports"
    if not (reports / "README.md").is_file():
        errors.append("缺少 reports/README.md 报告索引")
    master, brands = "", []
    try:
        if (reports / "README.md").is_file():
            master = (reports / "README.md").read_text(encoding="utf-8")
            brands = brands_from_index(master, root)
            report_entries(master, root)  # Includes report-row / directory ownership checks.
    except (OSError, ValueError, argparse.ArgumentTypeError) as exc:
        errors.append(f"品牌导航或报告索引有误：{exc}")
    registered = {brand["name"] for brand in brands}
    for brand in brands:
        home = reports / brand["name"] / "README.md"
        if not home.is_file():
            errors.append(f"已注册品牌缺少首页：{brand['name']}")
        else:
            try:
                generated_home_only(home)
                if home.read_text(encoding="utf-8") != render_brand_home(brand, master, root):
                    errors.append(f"品牌首页已过期：{brand['name']}；请运行 refresh-catalog")
            except (OSError, ValueError, argparse.ArgumentTypeError) as exc:
                errors.append(str(exc))
        if not (root / "geo-scope-pipeline/data" / brand["id"]).is_dir():
            errors.append(f"已注册品牌缺少数据目录：{brand['name']} / {brand['id']}")
        project_file = root / "projects" / brand["id"] / "project.json"
        if not project_file.is_file():
            errors.append(f"已注册品牌缺少项目上下文：projects/{brand['id']}/project.json")
        else:
            try:
                doc = json.loads(project_file.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                errors.append(f"无法读取 projects/{brand['id']}/project.json：{exc}")
            else:
                for key, want in (("id", brand["id"]), ("name", brand["name"]),
                                  ("work_prefix", brand["prefix"])):
                    if doc.get(key) != want:
                        errors.append(f"projects/{brand['id']}/project.json 的 {key} 与品牌导航不一致："
                                      f"{doc.get(key)!r} ≠ {want!r}")
    projects = root / "projects"
    for entry in sorted(projects.iterdir()) if projects.is_dir() else []:
        if entry.is_dir() and entry.name not in {b["id"] for b in brands}:
            errors.append(f"项目目录未在品牌导航登记：projects/{entry.name}")
        elif entry.is_file() and entry.name not in {"README.md", ".DS_Store"}:
            errors.append(f"项目根目录出现零散文件：projects/{entry.name}")
    batches = []
    for project in sorted(reports.iterdir()) if reports.is_dir() else []:
        if project.name in {"README.md", ".DS_Store", ".manage-files.lock"} or project.name.startswith(("._", ".index-")):
            continue
        if not project.is_dir():
            errors.append(f"报告库根目录出现零散文件：{project.relative_to(root)}")
            continue
        if "## 品牌导航" in master.splitlines() and project.name not in registered | {"系统验收", "系统配置"}:
            errors.append(f"业务项目目录尚未登记品牌导航：{project.name}")
        for batch in sorted(project.iterdir()):
            if batch.name == ".DS_Store" or (batch.name == "README.md" and batch.is_file()):
                continue
            if not batch.is_dir():
                errors.append(f"品牌或项目目录出现零散文件：{batch.relative_to(root)}")
                continue
            batches.append(batch)
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}_.+_v\d{2,}", batch.name):
                errors.append(f"批次名称不符合约定：{batch.relative_to(root)}")
            for name in ("README.md", *REPORT_DIRS):
                entry = batch / name
                valid = entry.is_file() if name == "README.md" else entry.is_dir()
                if not valid:
                    errors.append(f"批次缺少 {name}：{batch.relative_to(root)}")
            for entry in sorted(batch.iterdir()):
                if (entry.name not in {"README.md", *REPORT_DIRS, ".DS_Store"}
                        and not entry.name.startswith("._")):
                    errors.append(f"报告批次根目录出现未分类文件或目录：{entry.relative_to(root)}")
            delivery = batch / "03-交付"
            for path in delivery.rglob("*") if delivery.is_dir() else []:
                lower = path.name.lower()
                if (lower == ".env" or lower.startswith(".env.")
                        or path.suffix.lower() in DISALLOWED_DELIVERY_SUFFIXES
                        or lower.endswith((".sqlite-wal", ".sqlite-shm", ".db-wal", ".db-shm"))):
                    errors.append(f"交付目录混入运行、凭据或脚本文件：{path.relative_to(root)}")
    index = reports / "README.md"
    if index.is_file():
        try:
            indexed = local_links(index)
        except (OSError, UnicodeError, ValueError) as exc:
            errors.append(f"无法读取报告索引链接：{exc}")
        else:
            for batch in batches:
                note = (batch / "README.md").resolve()
                count = indexed.count(note)
                if count != 1:
                    errors.append(f"报告批次应在总索引登记一次（当前 {count} 次）：{batch.relative_to(root)}")
            known = {(batch / "README.md").resolve() for batch in batches}
            for target in indexed:
                if (target.name == "README.md" and target.is_relative_to(reports.resolve())
                        and len(target.relative_to(reports.resolve()).parts) == 3
                        and target not in known):
                    errors.append(f"索引指向不存在的报告批次：{target}")
    work = root / "work"
    for task in sorted(work.iterdir()) if work.is_dir() else []:
        if task.name in {"README.md", ".DS_Store", ".manage-files.lock"}:
            continue
        if not task.is_dir():
            errors.append(f"工作区根目录出现零散文件：{task.relative_to(root)}")
        elif not (task / "README.md").is_file():
            errors.append(f"工作任务缺少 README.md：{task.relative_to(root)}")
    md_files = set(reports.rglob("*.md")) if reports.is_dir() else set()
    md_files.update(path for path in [root / "README.md", root / "AGENTS.md"] if path.is_file())
    for folder, pattern in [(root / "docs", "*.md"), (root / "defaults", "*.md"),
                            (root / "projects", "*.md"), (root / "templates", "*.md"),
                            (work, "README.md"),
                            (root / "geo-scope-pipeline/work", "README.md")]:
        if folder.is_dir():
            md_files.update(folder.rglob(pattern))
    for file in sorted(md_files):
        try:
            for target in local_links(file):
                if not target.exists():
                    errors.append(f"本地链接失效：{file.relative_to(root)} → {target}")
        except (OSError, UnicodeError, ValueError) as exc:
            errors.append(f"无法检查 Markdown：{file.relative_to(root)}：{exc}")
    if not errors:
        print(f"检查通过：{len(batches)} 个报告批次、{len(md_files)} 个 Markdown 文件；"
              "根目录、批次结构、本地链接与交付目录文件类型符合规则。")
    return errors


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description="本地文件管理：先建目录，再开始工作；检查不移动、不删除文件。")
    commands = parser.add_subparsers(dest="command", required=True)
    brand_parser = commands.add_parser("new-brand", help="注册品牌、数据根和自动品牌首页；可接入已有目录")
    brand_parser.add_argument("--name", required=True, type=component)
    brand_parser.add_argument("--id", required=True, type=slug)
    brand_parser.add_argument("--work-prefix", type=slug)
    commands.add_parser("refresh-catalog", help="按主索引重新生成品牌首页，不覆盖手写页面")
    report_parser = commands.add_parser("new-report", help="新建报告批次并登记总索引")
    report_parser.add_argument("--project", required=True, type=component)
    report_parser.add_argument("--type", required=True, type=component)
    report_parser.add_argument("--date", type=calendar_date, default=beijing_today())
    report_parser.add_argument("--version", type=version, default="v01")
    work_parser = commands.add_parser("new-work", help="新建一次性工作目录")
    work_parser.add_argument("--name", required=True, type=component)
    work_parser.add_argument("--date", type=calendar_date, default=beijing_today())
    work_parser.add_argument("--brand", type=component, help="已注册品牌名或固定标识，用于隔离任务目录")
    commands.add_parser("check", help="只读检查布局、本地链接和交付目录")
    args = parser.parse_args(argv)
    root = (root or ROOT).resolve()
    try:
        if args.command == "new-brand":
            print(f"已注册品牌并创建首页：{new_brand(args, root)}")
        elif args.command == "refresh-catalog":
            print(f"品牌目录刷新完成：{refresh_catalog(root)} 个首页有更新。")
        elif args.command == "new-report":
            target = new_report(args, root)
            print(f"已创建报告批次并登记索引：{target}")
        elif args.command == "new-work":
            print(f"已创建工作目录：{new_work(args, root)}")
        else:
            errors = check(root)
            for message in errors:
                print(f"需整理：{message}", file=sys.stderr)
            return 1 if errors else 0
    except (OSError, ValueError, argparse.ArgumentTypeError) as exc:
        print(f"未完成：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
