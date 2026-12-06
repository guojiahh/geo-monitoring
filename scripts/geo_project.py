#!/usr/bin/env python3
"""项目工具：默认算法与配置 → 项目微调 → 批次配置 → 按模板出报告。

全部命令只读写本地文件，不调用模型、不联网；真实采集仍由流水线 run.py 或项目专用执行器发起。

  list                              已登记项目
  show <项目> [--type 类型]          解析后的完整配置（--provenance 显示每个键来自哪一层）
  diff <项目> [--type 类型]          项目相对默认值改了什么
  build-config <项目> --type 类型 --version v01 [--date] [--set 段落.键=值]
                                    在项目数据目录下新建批次并写入解析后的 config.json
  verify [<项目>]                   核对登记的基线批次可由分层配置复现
  map <项目>                        运行数据批次与报告批次的对应关系
  templates [--project 项目]        报告模板库
  render <项目> --results 文件 --out 文件 [--template 模板] [--format html|md]
                                    用模板把 results.json 渲染成报告
  adopt <项目> --from config.json [--type 类型]
                                    计算一份现有配置相对分层结果的差异（迁移或登记新基线用）
  check                             校验 defaults/、projects/、templates/ 的一致性
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime
import hashlib
import importlib
import json
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import geo_layers as L  # noqa: E402

TZ = ZoneInfo("Asia/Shanghai")


def today() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d")


def out(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def parse_sets(items: list[str] | None) -> dict:
    """--set 段落.键.子键=值；值按 JSON 解析，失败时当字符串。"""
    patch: dict = {}
    for item in items or []:
        if "=" not in item:
            raise L.LayerError(f"--set 需要 路径=值 形式：{item}")
        path, raw = item.split("=", 1)
        parts = [p for p in path.strip().split(".") if p]
        if len(parts) < 2:
            raise L.LayerError(f"--set 路径至少两级（段落.键）：{path}")
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            value = raw
        node = patch
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    return patch


def batch_patch(args) -> dict:
    patch = parse_sets(getattr(args, "set", None))
    if getattr(args, "override_file", None):
        extra = L.load_json(Path(args.override_file))
        patch = L.merge(extra, patch, "", {})
    return patch


# ───────────────────────── 基线核对 ─────────────────────────

def residual_keys(patch: dict) -> set[str]:
    keys = set()
    for key in (patch.get("brand") or {}):
        keys.add({"name": "brand"}.get(key, key))
    keys.update(patch.get("inputs") or {})
    for path, flat in L.ALGO_FLAT.items():
        node = patch.get("algorithm") or {}
        for part in path[:-1]:
            node = node.get(part) if isinstance(node, dict) else {}
        if isinstance(node, dict) and path[-1] in node:
            keys.add(flat)
    plats = patch.get("platforms") or {}
    if "set" in plats:
        keys.add("platforms.set")
    if "weights" in plats or "weight_profile" in plats:
        keys.add("platforms.weights")
    for tag, params in (plats.get("params") or {}).items():
        keys.update(f"platforms.{tag}.{k}" for k in params)
    keys.update(patch.get("pipeline") or {})
    return keys


def verify_baseline(project: dict, rtype: str, spec: dict) -> tuple[list[str], list[str]]:
    base = spec.get("baseline")
    if not base:
        return [], []
    target = L.load_json(L.ROOT / base["config"])
    patch = L.adopt(project, rtype, target)
    extra = sorted(residual_keys(patch) - set(base.get("batch_only") or []))
    errors = [f"{rtype} 基线 {base['config']}：分层配置无法复现 {k}" for k in extra]
    _, notes = L.verify(project, rtype, target, patch)
    return errors, [f"{rtype} 基线注记差异（流水线不读取）：{n}" for n in notes]


# ───────────────────────── 命令 ─────────────────────────

def cmd_list(args) -> int:
    for pid in L.project_ids():
        p = L.load_project(pid)
        types = "、".join(p.get("report_types") or {}) or "—"
        print(f"{pid:<14} {p['name']:<8} 报告类型：{types}  默认模板：{default_template(p)}")
    return 0


def cmd_show(args) -> int:
    project = L.load_project(args.project)
    res = L.resolve(project, args.type, batch_patch(args))
    if args.provenance:
        width = max(len(k) for k in res["config"])
        for key, value in res["config"].items():
            text = json.dumps(value, ensure_ascii=False)
            text = text if len(text) <= 70 else text[:67] + "..."
            print(f"{key:<{width}}  [{res['provenance'].get(key, '—')}]  {text}")
        print("\n层次：" + " → ".join(name for name, _, _ in res["layers"]))
    else:
        out(res["config"])
    return 0


def cmd_diff(args) -> int:
    project = L.load_project(args.project)
    layers = L.project_layers(project, args.type)
    base, _ = L.merged_doc([x for x in layers if x[0] in ("默认配置", "默认算法")])
    full, origin = L.merged_doc(layers)
    patch = L.diff(base, full)
    if not patch:
        print(f"{project['name']} 完全沿用默认配置与算法。")
        return 0
    print(f"{project['name']}{'·' + args.type if args.type else ''} 相对默认值的改动：")
    def walk(node, under, prefix=()):
        for key, value in node.items():
            path = prefix + (key,)
            below = under.get(key) if isinstance(under, dict) else None
            if isinstance(value, dict) and value and isinstance(below, dict):
                walk(value, below, path)
                continue
            layer = origin.get(path) or next((v for p, v in origin.items() if p[:len(path)] == path), "—")
            shown = "删除" if value is None else json.dumps(value, ensure_ascii=False)
            shown = shown if len(shown) <= 90 else shown[:87] + "..."
            print(f"  {'.'.join(path)} = {shown}   ← {layer}")
    walk(patch, base)
    return 0


def cmd_build_config(args) -> int:
    project = L.load_project(args.project)
    spec = L.report_type(project, args.type)
    if spec.get("collects") is False:
        raise L.LayerError(f"「{args.type}」不单独采集：{spec.get('note', '')}")
    if spec.get("runner") and not args.dry_run:
        runner = spec["runner"]
        raise L.LayerError(f"「{args.type}」使用专用执行器，不从分层配置新建批次：\n  {runner['command']}\n"
                           f"  原因：{runner.get('reason', '')}")
    res = L.resolve(project, args.type, batch_patch(args))
    config = res["config"]
    name = f"{args.date}_{args.type}_{args.version}"
    batch = L.data_root(project) / name
    raw, outd = batch / "raw", batch / "out"
    config["raw_dir"] = str(raw.relative_to(L.REPO.resolve()))
    config["out_dir"] = str(outd.relative_to(L.REPO.resolve()))
    ordered = {k: config[k] for k in L.FLAT_ORDER if k in config}
    ordered.update({k: v for k, v in config.items() if k not in ordered})
    config = ordered
    errors = L.isolation_errors(project, config)
    for key in ("competitors_file", "questions_file"):
        if key not in config:
            errors.append(f"缺少 inputs.{key}：在 project.json 或 --set inputs.{key}=路径 中给出")
    if errors:
        raise L.LayerError("配置未通过项目隔离校验：\n  · " + "\n  · ".join(errors))
    layers = [{"layer": n, "file": L.rel(f) if f else None, "sha256": L.sha256(f) if f else None,
               **({"patch": p} if f is None else {})} for n, f, p in res["layers"]]
    record = {"schema": 1, "project": project["id"], "report_type": args.type, "batch": name,
              "generated_at": datetime.now(TZ).isoformat(timespec="seconds"),
              "generator": "scripts/geo_project.py build-config",
              "layers": layers, "provenance": res["provenance"],
              "engine_constants": L.engine_constants()}
    if args.dry_run:
        out({"batch": L.rel(batch), "config": config, "layers": record["layers"]})
        return 0
    if batch.exists():
        raise L.LayerError(f"批次已存在，不覆盖：{L.rel(batch)}；新批次请递增版本")
    batch.mkdir(parents=True)
    payload = L.dump(config).encode()
    (batch / "config.json").write_bytes(payload)
    record["config_sha256"] = hashlib.sha256(payload).hexdigest()
    (batch / "config.layers.json").write_text(L.dump(record), encoding="utf-8")
    (batch / "README.md").write_text(
        f"# {name}\n\n- 状态：准备中；尚未调用 API。\n"
        f"- 项目：{project['name']}（{project['id']}）；报告类型：{args.type}。\n"
        f"- 配置由 `scripts/geo_project.py build-config` 从分层配置生成，来源与哈希见 `config.layers.json`。\n"
        f"- raw：`{config['raw_dir']}`；out：`{config['out_dir']}`（题库审核后可能追加题库指纹目录）。\n"
        f"- 采集（真实计费）：在 `geo-scope-pipeline/` 下执行 `python3 run.py {L.rel(batch / 'config.json').removeprefix('geo-scope-pipeline/')}`。\n"
        f"- 报告：`python3 scripts/geo_project.py render {project['id']} --type {args.type} --results <out 下的 results.json> --out <报告批次路径>`。\n",
        encoding="utf-8")
    print(f"已创建批次配置：{L.rel(batch / 'config.json')}")
    print(f"对应报告批次：python3 scripts/manage_files.py new-report --project {project['id']} "
          f"--type \"{args.type}\" --date {args.date} --version {args.version}")
    return 0


def cmd_adopt(args) -> int:
    project = L.load_project(args.project)
    target = L.load_json(Path(args.source))
    out(L.adopt(project, args.type, target))
    return 0


def cmd_verify(args) -> int:
    ids = [L.load_project(args.project)["id"]] if args.project else L.project_ids()
    failed = 0
    for pid in ids:
        project = L.load_project(pid)
        for rtype, spec in (project.get("report_types") or {}).items():
            if not spec.get("baseline"):
                continue
            errors, notes = verify_baseline(project, rtype, spec)
            status = "通过" if not errors else "不一致"
            print(f"{pid} · {rtype}：{status}（{spec['baseline']['config']}）")
            for line in errors + notes:
                print(f"    {line}")
            failed += bool(errors)
    return 1 if failed else 0


def data_batches(project: dict) -> list[Path]:
    root = L.data_root(project)
    return sorted(p for p in root.iterdir()
                  if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}_.+_v\d{2,}", p.name))


def cmd_map(args) -> int:
    project = L.load_project(args.project)
    reports = sorted(p for p in L.reports_root(project).iterdir() if p.is_dir())
    notes = {r: (r / "README.md").read_text(encoding="utf-8") if (r / "README.md").is_file() else ""
             for r in reports}
    data_rel = project["data_root"].removeprefix("geo-scope-pipeline/")
    used = set()
    print(f"{project['name']} 运行数据 → 报告批次")
    for batch in data_batches(project):
        keys = (f"{data_rel}/{batch.name}", f"{project['data_root']}/{batch.name}")
        hits = [r.name for r in reports if any(k in notes[r] for k in keys)]
        used.update(hits)
        cfg = batch / "config.json"
        state = "有配置" if cfg.is_file() else "无配置"
        if (batch / "config.layers.json").is_file():
            state += "·分层生成"
        print(f"  {batch.name:<28} [{state}] → {'、'.join(hits) if hits else '（暂无报告批次引用）'}")
    orphans = [r.name for r in reports if r.name not in used]
    if orphans:
        print("未引用本项目运行数据的报告批次（展示修订、外部资料或尚未登记）：")
        for name in orphans:
            print(f"  {name}")
    return 0


def load_templates() -> dict[str, dict]:
    found = {}
    if L.TEMPLATES.is_dir():
        for d in sorted(L.TEMPLATES.iterdir()):
            if (d / "template.json").is_file():
                found[d.name] = L.load_json(d / "template.json")
    return found


def default_template(project: dict, rtype: str | None = None) -> str:
    """报告类型登记的第一个可直接渲染模板；没有时用项目默认，再退回全局默认。"""
    if rtype:
        templates = load_templates()
        for name in L.report_type(project, rtype).get("templates") or []:
            if templates.get(name, {}).get("kind") == "renderer":
                return name
    return ((project.get("report") or {}).get("default_template")
            or L.load_json(L.DEFAULTS / "report.json")["default_template"])


def allowed(template: dict, project: dict) -> bool:
    scope = template.get("projects") or ["*"]
    return "*" in scope or project["id"] in scope


def cmd_templates(args) -> int:
    project = L.load_project(args.project) if args.project else None
    for tid, t in load_templates().items():
        if project and not allowed(t, project):
            continue
        kind = "可直接渲染" if t["kind"] == "renderer" else "参考样例"
        scope = "全部项目" if "*" in (t.get("projects") or ["*"]) else "、".join(t["projects"])
        print(f"{tid:<22} {t['name']}  [{kind}·{scope}]")
        print(f"{'':<22} 适用：{t.get('use_when', '')}")
        if t["kind"] == "renderer":
            print(f"{'':<22} 格式：{'、'.join(t['formats'])}；可调设置：{'、'.join(t.get('accepts') or []) or '无'}")
        for s in t.get("samples") or []:
            print(f"{'':<22} 样例：{s}")
    return 0


def render_settings(project: dict, rtype: str | None, template: dict, cli: dict) -> tuple[dict, list[str]]:
    origin: dict = {}
    settings: dict = {}
    L.merge(settings, L.load_json(L.DEFAULTS / "report.json")["settings"], "默认报告设置", origin)
    L.merge(settings, template.get("defaults") or {}, f"模板 {template['id']}", origin)
    rep = project.get("report") or {}
    L.merge(settings, rep.get("settings") or {}, "项目报告设置", origin)
    L.merge(settings, (rep.get("templates") or {}).get(template["id"]) or {}, "项目模板设置", origin)
    if rtype:
        spec = L.report_type(project, rtype).get("report") or {}
        L.merge(settings, spec.get("settings") or {}, f"报告类型设置·{rtype}", origin)
    L.merge(settings, cli, "命令行", origin)
    applied = [f"{'.'.join(k)} ← {v}" for k, v in sorted(origin.items())]
    return settings, applied


def output_allowed(project: dict, path: Path) -> bool:
    if path.is_relative_to(L.reports_root(project)) or path.is_relative_to(L.data_root(project)):
        return True
    work = (L.ROOT / "work").resolve()
    if path.is_relative_to(work):
        task = path.relative_to(work).parts[0]
        # new-work --brand 用固定标识命名，早期任务用工程任务前缀；两者都属于本项目
        prefixes = {project["id"], project.get("work_prefix") or project["id"]}
        return any(re.fullmatch(rf"\d{{4}}-\d{{2}}-\d{{2}}_{re.escape(prefix)}-.+", task) for prefix in prefixes)
    return False


def cmd_render(args) -> int:
    project = L.load_project(args.project)
    templates = load_templates()
    tid = args.template or default_template(project, args.type)
    if tid not in templates:
        raise L.LayerError(f"未知模板：{tid}；用 templates 命令查看模板库")
    template = templates[tid]
    if template["kind"] != "renderer":
        raise L.LayerError(f"模板 {tid} 是参考样例，不能直接渲染：{template.get('how_to_use', '')}")
    if not allowed(template, project):
        raise L.LayerError(f"模板 {tid} 只适用于 {'、'.join(template['projects'])}，不能用于 {project['id']}")
    fmt = args.format or next(iter(template["formats"]))
    if fmt not in template["formats"]:
        raise L.LayerError(f"模板 {tid} 不支持 {fmt}；可选 {'、'.join(template['formats'])}")
    results_path = Path(args.results).resolve()
    if not results_path.is_relative_to(L.data_root(project)):
        raise L.LayerError(f"results 不在项目数据目录 {project['data_root']} 内，拒绝跨项目取数：{results_path}")
    try:
        payload = results_path.read_bytes()
        results_digest = hashlib.sha256(payload).hexdigest()
        results = json.loads(payload.decode("utf-8"))
        del payload
    except FileNotFoundError:
        raise L.LayerError(f"找不到文件：{results_path}") from None
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise L.LayerError(f"JSON 格式错误：{results_path}：{exc}") from None
    brand = (results.get("meta") or {}).get("brand")
    if brand not in L.brand_names(project):
        raise L.LayerError(f"results 的主体「{brand}」不是项目 {project['id']} 登记的主体")
    algo = L.resolve(project, args.type, check_engine=False)["doc"].get("algorithm") or {}
    if template.get("algorithm") == "engine-fixed":
        problems = L.engine_fixed_mismatches(algo)
        if problems:
            raise L.LayerError("项目算法与该模板写死的口径不一致，拒绝渲染：\n  · " + "\n  · ".join(problems))
    settings, applied = render_settings(project, args.type, template, parse_sets(
        [f"settings.{s}" for s in args.set or []]).get("settings", {}))
    accepts = set(template.get("accepts") or [])
    ignored = [k for k, v in settings.items() if v not in (None, [], {}, "") and k not in accepts]
    target = Path(args.out).resolve()
    if not output_allowed(project, target):
        raise L.LayerError("输出只能写入本项目的报告目录、数据目录或带本项目前缀的工程任务目录")
    if target.exists():
        raise L.LayerError(f"输出文件已存在，不覆盖：{target}")
    data = copy.deepcopy(results)
    meta = data.setdefault("meta", {})
    if "issuer" in accepts and settings.get("issuer") is not None:
        meta["issuer"] = settings["issuer"]
    if "extra_notes" in accepts and settings.get("extra_notes"):
        # 放在最前：仪表盘只显示前几条披露，追加到末尾可能看不到
        meta["brand_notes"] = list(settings["extra_notes"]) + list(meta.get("brand_notes") or [])
    module_name, func_name = template["formats"][fmt].split(":")
    if str(L.REPO) not in sys.path:
        sys.path.insert(0, str(L.REPO))
    module = importlib.import_module(module_name)
    func = getattr(module, func_name)
    content_record = None
    if "content" in accepts and settings.get("content"):
        # 页面内容（品牌文案、标志、附件）必须属于本项目，引用的素材同样不得跨项目
        cpath = Path(settings["content"])
        cpath = (cpath if cpath.is_absolute() else L.ROOT / cpath).resolve()
        if not cpath.is_file():
            raise L.LayerError(f"页面内容文件不存在：{cpath}")
        if not output_allowed(project, cpath):
            raise L.LayerError(f"页面内容不在本项目的报告、数据或工程任务目录内：{L.rel(cpath)}")
        content = L.load_json(cpath)
        assets = getattr(module, "asset_paths", lambda *_: [])(content, cpath.parent)
        for asset in assets:
            if not asset.is_file():
                raise L.LayerError(f"页面内容引用的文件不存在：{asset}")
            if not output_allowed(project, asset):
                raise L.LayerError(f"页面内容引用了本项目以外的素材：{asset}")
        content_record = {"path": L.rel(cpath), "sha256": L.sha256(cpath),
                          "assets": [{"path": L.rel(a), "sha256": L.sha256(a)} for a in assets]}
        try:
            source_params = {"results_sha256": results_digest} if tid == "geo-visibility-reader" else {}
            text = func(data, content=content, base_dir=cpath.parent, **source_params)
        except ValueError as exc:
            raise L.LayerError(f"页面内容不符合模板要求：{exc}") from exc
    elif "content" in accepts:
        try:
            text = func(data)
        except ValueError as exc:
            raise L.LayerError(f"模板 {tid} 需要页面内容：{exc}；用 --set content=<页面内容.json> 指定") from exc
    elif "links" in accepts and settings.get("links"):
        text = func(data, [tuple(x) for x in settings["links"]])
    else:
        text = func(data)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as handle:
        handle.write(text)
    manifest = {"schema": 1, "project": project["id"], "report_type": args.type,
                "template": tid, **({"template_version": template["version"]} if "version" in template else {}),
                "format": fmt, "renderer": template["formats"][fmt],
                "results": L.rel(results_path), "results_sha256": results_digest,
                "output": L.rel(target), "output_sha256": L.sha256(target),
                "settings": settings, "settings_sources": applied, "ignored_settings": ignored,
                **({"content": content_record} if content_record else {}),
                "rendered_at": datetime.now(TZ).isoformat(timespec="seconds")}
    side = target.parent
    if side.name == "03-交付":
        side = side.parent / "02-过程"
        side.mkdir(exist_ok=True)
    mpath = side / (target.name + ".render.json")
    mpath.write_text(L.dump(manifest), encoding="utf-8")
    print(f"已渲染：{L.rel(target)}（模板 {tid}，{fmt}）\n渲染记录：{L.rel(mpath)}")
    if ignored:
        print(f"提示：模板 {tid} 不支持以下设置，已忽略：{'、'.join(ignored)}")
    return 0


def check_all() -> tuple[list[str], list[str]]:
    errors, notes = [], []
    for name in ("pipeline.json", "algorithm.json", "platforms.json", "weights.json", "report.json"):
        if not (L.DEFAULTS / name).is_file():
            errors.append(f"缺少默认文件 defaults/{name}")
    if errors:
        return errors, notes
    for pid, prof in L.weight_profiles().items():
        if abs(sum(prof["weights"].values()) - 1) > 1e-6:
            errors.append(f"权重方案 {pid} 合计不为 1")
        if not (L.ROOT / prof.get("evidence_file", "")).is_file():
            errors.append(f"权重方案 {pid} 的依据文件不存在：{prof.get('evidence_file')}")
    try:
        problems = L.engine_fixed_mismatches(L.load_json(L.DEFAULTS / "algorithm.json")["algorithm"])
        errors += [f"默认算法与流水线不一致：{p}" for p in problems]
    except Exception as exc:  # noqa: BLE001
        errors.append(f"无法读取流水线算法常量：{type(exc).__name__}: {exc}")
    templates = load_templates()
    readme = (L.TEMPLATES / "README.md").read_text(encoding="utf-8") if (L.TEMPLATES / "README.md").is_file() else ""
    for tid, t in templates.items():
        if t.get("id") != tid:
            errors.append(f"templates/{tid}/template.json 的 id 与目录名不一致")
        if f"{tid}/template.json" not in readme:
            errors.append(f"模板未登记在 templates/README.md：{tid}")
        for f in (t.get("source") or []) + (t.get("samples") or []):
            if not (L.ROOT / f).exists():
                errors.append(f"模板 {tid} 引用的文件不存在：{f}")
        if t.get("kind") == "renderer":
            if str(L.REPO) not in sys.path:
                sys.path.insert(0, str(L.REPO))
            for fmt, ref in t.get("formats", {}).items():
                module_name, func_name = ref.split(":")
                try:
                    getattr(importlib.import_module(module_name), func_name)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"模板 {tid} 的 {fmt} 渲染入口不可用：{ref}（{exc}）")
        elif t.get("kind") != "reference":
            errors.append(f"模板 {tid} 的 kind 只能是 renderer 或 reference")
    if L.load_json(L.DEFAULTS / "report.json")["default_template"] not in templates:
        errors.append("defaults/report.json 的默认模板不在模板库中")
    for d in sorted(L.PROJECTS.iterdir()) if L.PROJECTS.is_dir() else []:
        if d.is_dir() and not (d / "project.json").is_file():
            errors.append(f"项目目录缺少 project.json：projects/{d.name}")
    for pid in L.project_ids():
        try:
            project = L.load_project(pid)
        except L.LayerError as exc:
            errors.append(str(exc))
            continue
        where = f"项目 {pid}"
        for key in ("data_root", "reports_root"):
            if not (L.ROOT / project.get(key, "")).is_dir():
                errors.append(f"{where} 的 {key} 不存在：{project.get(key)}")
        ctx = project.get("context", "CONTEXT.md")
        if not (L.PROJECTS / pid / ctx).is_file():
            errors.append(f"{where} 缺少项目上下文 {ctx}")
        try:
            dt = default_template(project)
            if dt not in templates or not allowed(templates[dt], project):
                errors.append(f"{where} 的默认模板不可用：{dt}")
            for rtype in [None, *(project.get("report_types") or {})]:
                res = L.resolve(project, rtype)
                label = f"{where}{'·' + rtype if rtype else ''}"
                errors += [f"{label}：{e}" for e in L.isolation_errors(project, res["config"])
                           if "缺少" not in e]
                if rtype is None:
                    continue
                spec = project["report_types"][rtype]
                for tname in spec.get("templates") or []:
                    if tname not in templates or not allowed(templates[tname], project):
                        errors.append(f"{label} 登记的模板不可用：{tname}")
                if spec.get("baseline"):
                    if not (L.ROOT / spec["baseline"]["config"]).is_file():
                        errors.append(f"{label} 的基线配置不存在：{spec['baseline']['config']}")
                    else:
                        e, n = verify_baseline(project, rtype, spec)
                        errors += [f"{where}：{x}" for x in e]
                        notes += [f"{where}：{x}" for x in n]
        except L.LayerError as exc:
            errors.append(f"{where}：{exc}")
        for batch in data_batches(project):
            cfg = batch / "config.json"
            if not cfg.is_file():
                continue
            try:
                c = L.load_json(cfg)
            except L.LayerError as exc:
                errors.append(str(exc))
                continue
            if c.get("brand") not in L.brand_names(project):
                errors.append(f"{where} 的数据批次主体不符：{L.rel(batch)} 为「{c.get('brand')}」")
            for key in L.PATH_INPUTS:
                if c.get(key) and not L._repo_path(c[key]).is_relative_to(L.data_root(project)):
                    errors.append(f"{where} 的数据批次引用了其他目录的 {key}：{L.rel(batch)}")
    return errors, notes


def cmd_check(args) -> int:
    errors, notes = check_all()
    for n in notes:
        print(f"注：{n}")
    for e in errors:
        print(f"需处理：{e}", file=sys.stderr)
    if not errors:
        print(f"分层配置检查通过：{len(L.project_ids())} 个项目、{len(load_templates())} 个模板；"
              "默认算法与流水线常量一致，各项目基线可复现，数据批次未跨项目引用。")
    return 1 if errors else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    for name in ("show", "diff"):
        p = sub.add_parser(name)
        p.add_argument("project")
        p.add_argument("--type")
        if name == "show":
            p.add_argument("--provenance", action="store_true")
            p.add_argument("--set", action="append")
            p.add_argument("--override-file")
    p = sub.add_parser("build-config")
    p.add_argument("project")
    p.add_argument("--type", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--date", default=today())
    p.add_argument("--set", action="append")
    p.add_argument("--override-file")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("adopt")
    p.add_argument("project")
    p.add_argument("--from", dest="source", required=True)
    p.add_argument("--type")
    p = sub.add_parser("verify")
    p.add_argument("project", nargs="?")
    p = sub.add_parser("map")
    p.add_argument("project")
    p = sub.add_parser("templates")
    p.add_argument("--project")
    p = sub.add_parser("render")
    p.add_argument("project")
    p.add_argument("--results", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--template")
    p.add_argument("--type")
    p.add_argument("--format")
    p.add_argument("--set", action="append", help="模板设置，如 issuer='{\"name\":\"…\"}'")
    sub.add_parser("check")
    args = parser.parse_args(argv)
    if args.command == "build-config":
        if not re.fullmatch(r"v\d{2,}", args.version):
            parser.error("--version 须为 v01 形式")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
            parser.error("--date 须为 YYYY-MM-DD")
    handler = {"list": cmd_list, "show": cmd_show, "diff": cmd_diff, "build-config": cmd_build_config,
               "adopt": cmd_adopt, "verify": cmd_verify, "map": cmd_map, "templates": cmd_templates,
               "render": cmd_render, "check": cmd_check}[args.command]
    try:
        return handler(args)
    except L.LayerError as exc:
        print(f"未完成：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
