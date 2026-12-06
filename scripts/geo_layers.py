"""分层配置：全项目默认 → 项目覆盖 → 报告类型覆盖 → 本批覆盖 → 流水线配置。

本模块只读写本地 JSON，不调用任何模型或网络。被 scripts/geo_project.py 使用。

分层文档统一为五个段落（任一层都可以只写其中一部分）：
  brand      {name, aliases, industry}
  inputs     {competitors_file, questions_file, fixed_question_bank_file, question_source,
              tier_quota, n_questions}
  algorithm  见 defaults/algorithm.json
  platforms  {set: [平台], weight_profile: 方案, weights: {平台: 权重}, params: {平台: {参数}}}
  pipeline   其余 run.py 配置键

合并规则：字典逐键递归合并；列表与标量整体替换；值为 null 表示删除下层的该键。
platforms.weight_profile 与 platforms.weights 互斥：上层写了其中一个，下层的另一个失效。
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT / "geo-scope-pipeline"
DEFAULTS = ROOT / "defaults"
PROJECTS = ROOT / "projects"
TEMPLATES = ROOT / "templates"

SECTIONS = ("brand", "inputs", "algorithm", "platforms", "pipeline")
INPUT_KEYS = ("competitors_file", "questions_file", "fixed_question_bank_file",
              "question_source", "tier_quota", "n_questions")
PATH_INPUTS = ("competitors_file", "questions_file", "fixed_question_bank_file")
# algorithm 段落中直接映射到流水线配置键的参数
ALGO_FLAT = {("judge", "enabled"): "judge_enabled", ("judge", "model"): "judge_model",
             ("judge", "api_key_env"): "api_key_env", ("judge", "chain"): "judge_chain",
             ("natural_tier_weights",): "natural_tier_weights"}
# 按平台给出的并发表：自动裁剪到所选平台
PER_PLATFORM_MAPS = (("collect_workers_by_platform",),
                     ("collect_adaptive", "initial_workers_by_platform"))
# 流水线缺省即等价的键：缺失与该值视为相同（run.py 中 preflight 默认开启）
ENGINE_IMPLICIT = {"preflight": True}
# 纯注记键：流水线不读取，只随配置留档（权重方案说明）；核对时差异单列，不算计算口径变化
ANNOTATION_KEYS = ("weighting",)
FLAT_ORDER = ("brand", "aliases", "industry", "competitors_file", "questions_file",
              "fixed_question_bank_file", "question_source", "raw_dir", "out_dir",
              "n_questions", "tier_quota", "platforms", "weighting", "judge_model",
              "judge_enabled", "judge_chain", "api_key_env", "natural_tier_weights")
DELETE = object()


class LayerError(ValueError):
    """配置无法解析或违反项目隔离规则。"""


def load_json(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise LayerError(f"找不到文件：{path}") from None
    except json.JSONDecodeError as exc:
        raise LayerError(f"JSON 格式错误：{path}：{exc}") from None


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def rel(path: Path) -> str:
    path = Path(path).resolve()
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)


# ───────────────────────── 合并与溯源 ─────────────────────────

def merge(base: dict, patch: dict, layer: str, origin: dict, prefix: tuple = ()) -> dict:
    """把 patch 合并进 base（原地），origin 记录每个叶子路径最后由哪一层设定。"""
    for key, value in patch.items():
        path = prefix + (key,)
        if value is None:
            base.pop(key, None)
            for known in [p for p in origin if p[:len(path)] == path]:
                del origin[known]
            origin[path] = layer + "（删除）"
            continue
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merge(base[key], value, layer, origin, path)
        else:
            base[key] = copy.deepcopy(value)
            for known in [p for p in origin if p[:len(path)] == path and p != path]:
                del origin[known]
            origin[path] = layer
    return base


def diff(base, target):
    """返回补丁 patch，使 merge(base, patch) == target；无差异时返回 DELETE 哨兵以外的 {}。"""
    if isinstance(base, dict) and isinstance(target, dict):
        patch = {}
        for key in target:
            if key not in base:
                patch[key] = copy.deepcopy(target[key])
            elif base[key] != target[key]:
                patch[key] = diff(base[key], target[key])
        for key in base:
            if key not in target:
                patch[key] = None
        return patch
    return copy.deepcopy(target)


# ───────────────────────── 读取各层 ─────────────────────────

def defaults_layers() -> list[tuple[str, Path, dict]]:
    pipeline = load_json(DEFAULTS / "pipeline.json")
    algorithm = load_json(DEFAULTS / "algorithm.json")
    return [
        ("默认配置", DEFAULTS / "pipeline.json",
         {k: pipeline[k] for k in ("platforms", "pipeline") if k in pipeline}),
        ("默认算法", DEFAULTS / "algorithm.json", {"algorithm": algorithm["algorithm"]}),
    ]


def catalog() -> dict:
    return load_json(DEFAULTS / "platforms.json")["platforms"]


def weight_profiles() -> dict:
    return load_json(DEFAULTS / "weights.json")["profiles"]


def project_ids() -> list[str]:
    if not PROJECTS.is_dir():
        return []
    return sorted(p.name for p in PROJECTS.iterdir() if (p / "project.json").is_file())


def load_project(project: str) -> dict:
    """按固定标识或显示名查找项目。"""
    for pid in project_ids():
        doc = load_json(PROJECTS / pid / "project.json")
        if project in {pid, doc.get("name")}:
            if doc.get("id") != pid:
                raise LayerError(f"projects/{pid}/project.json 的 id 与目录名不一致")
            doc["_path"] = PROJECTS / pid / "project.json"
            return doc
    known = "、".join(project_ids()) or "无"
    raise LayerError(f"未登记的项目：{project}（已登记：{known}）")


def report_type(project: dict, rtype: str | None) -> dict:
    types = project.get("report_types") or {}
    if rtype is None:
        return {}
    if rtype not in types:
        raise LayerError(f"项目 {project['id']} 未登记报告类型「{rtype}」；"
                         f"已登记：{'、'.join(types) or '无'}。先在 project.json 的 report_types 中登记")
    return types[rtype]


def check_sections(doc: dict, where: str) -> None:
    extra = set(doc) - set(SECTIONS)
    if extra:
        raise LayerError(f"{where} 出现未知段落：{'、'.join(sorted(extra))}；"
                         f"只允许 {'、'.join(SECTIONS)}")


def project_layers(project: dict, rtype: str | None, batch_patch: dict | None = None):
    layers = defaults_layers()
    config = project.get("config") or {}
    check_sections(config, f"projects/{project['id']}/project.json config")
    layers.append(("项目覆盖", project["_path"], config))
    if rtype is not None:
        tconf = report_type(project, rtype).get("config") or {}
        check_sections(tconf, f"report_types.{rtype}.config")
        layers.append((f"报告类型覆盖·{rtype}", project["_path"], tconf))
    if batch_patch:
        check_sections(batch_patch, "本批覆盖")
        layers.append(("本批覆盖", None, batch_patch))
    return layers


def merged_doc(layers) -> tuple[dict, dict]:
    doc, origin = {}, {}
    for name, _, patch in layers:
        patch = copy.deepcopy(patch)
        plat = patch.get("platforms")
        if isinstance(plat, dict) and isinstance(doc.get("platforms"), dict):
            if "weights" in plat and "weight_profile" not in plat:
                plat["weight_profile"] = None
            if "weight_profile" in plat and "weights" not in plat:
                plat["weights"] = None
        merge(doc, patch, name, origin)
    return doc, origin


# ───────────────────────── 展开为流水线配置 ─────────────────────────

def _repo_path(value: str) -> Path:
    path = Path(value)
    return (path if path.is_absolute() else REPO / path).resolve()


def _repo_rel(value: str) -> str:
    path = _repo_path(value)
    return str(path.relative_to(REPO)) if path.is_relative_to(REPO) else str(path)


def flatten(doc: dict, origin: dict) -> tuple[dict, dict]:
    """分层文档 → run.py 配置 + 每个配置键的来源层。"""
    flat, prov = {}, {}

    def src(*path):
        # 最近的上级（或自身）给出基础值，更深的下级记录说明哪些层改过其中一部分
        above = [p for p in origin if path[:len(p)] == p]
        hits = [origin[max(above, key=len)]] if above else []
        hits += [layer for p, layer in origin.items()
                 if p[:len(path)] == path and len(p) > len(path) and not layer.endswith("（删除）")]
        return "、".join(dict.fromkeys(hits)) or "默认"

    brand = doc.get("brand") or {}
    if not brand.get("name"):
        raise LayerError("缺少 brand.name（受测主体名称）")
    flat["brand"] = brand["name"]
    flat["aliases"] = list(brand.get("aliases") or [brand["name"]])
    flat["industry"] = brand.get("industry", "")
    for key in ("brand", "aliases", "industry"):
        prov[key] = src("brand", "name" if key == "brand" else key)

    inputs = doc.get("inputs") or {}
    for key in INPUT_KEYS:
        if key in inputs:
            flat[key] = _repo_rel(inputs[key]) if key in PATH_INPUTS else copy.deepcopy(inputs[key])
            prov[key] = src("inputs", key)

    plats = doc.get("platforms") or {}
    chosen = list(plats.get("set") or [])
    if not chosen:
        raise LayerError("platforms.set 为空：至少选择一个平台")
    if len(set(chosen)) != len(chosen):
        raise LayerError("platforms.set 有重复平台")
    cat = catalog()
    unknown = [t for t in chosen if t not in cat]
    if unknown:
        raise LayerError(f"平台不在 defaults/platforms.json 目录中：{'、'.join(unknown)}")
    weighting = None
    if plats.get("weights"):
        weights = dict(plats["weights"])
    elif plats.get("weight_profile"):
        profiles = weight_profiles()
        if plats["weight_profile"] not in profiles:
            raise LayerError(f"未知权重方案：{plats['weight_profile']}")
        profile = profiles[plats["weight_profile"]]
        weights = dict(profile["weights"])
        weighting = copy.deepcopy(profile.get("config_meta"))
    else:
        raise LayerError("未设置平台权重：写 platforms.weight_profile 或 platforms.weights")
    if set(weights) != set(chosen):
        raise LayerError(f"权重与所选平台不一致：权重 {sorted(weights)}，平台 {sorted(chosen)}；"
                         "改了平台集合时必须同时给出对应权重")
    if any(not isinstance(w, (int, float)) or w <= 0 for w in weights.values()):
        raise LayerError("平台权重必须是正数")
    if abs(sum(weights.values()) - 1) > 1e-6:
        raise LayerError(f"平台权重合计须为 1，当前为 {sum(weights.values()):.6f}")
    pipeline = copy.deepcopy(doc.get("pipeline") or {})
    samples = pipeline.get("samples_per_question", 1)
    params = plats.get("params") or {}
    stray = set(params) - set(chosen)
    if stray:
        raise LayerError(f"platforms.params 写了未选择的平台：{'、'.join(sorted(stray))}")
    platforms = []
    for tag in chosen:
        entry = copy.deepcopy(cat[tag])
        entry["weight"] = weights[tag]
        entry["samples"] = samples
        for key, value in (params.get(tag) or {}).items():
            if value is None:
                entry.pop(key, None)
            else:
                entry[key] = copy.deepcopy(value)
        if entry.get("tag") != tag:
            raise LayerError(f"平台 {tag} 的 tag 不能被改写")
        platforms.append(entry)
    flat["platforms"] = platforms
    prov["platforms"] = src("platforms")
    if weighting is not None:
        flat["weighting"] = weighting
        prov["weighting"] = src("platforms", "weight_profile")

    algo = doc.get("algorithm") or {}
    for path, key in ALGO_FLAT.items():
        node = algo
        for part in path:
            node = node.get(part) if isinstance(node, dict) else None
        if node is not None:
            flat[key] = copy.deepcopy(node)
            prov[key] = src("algorithm", *path)

    for path in PER_PLATFORM_MAPS:
        node = pipeline
        for part in path[:-1]:
            node = node.get(part) if isinstance(node, dict) else None
        if isinstance(node, dict) and isinstance(node.get(path[-1]), dict):
            node[path[-1]] = {t: node[path[-1]][t] for t in chosen if t in node[path[-1]]}
    adaptive = pipeline.get("collect_adaptive")
    caps = pipeline.get("collect_workers_by_platform")
    if isinstance(adaptive, dict) and isinstance(caps, dict) and isinstance(
            adaptive.get("initial_workers_by_platform"), dict):
        # 起始并发不超过该平台上限：项目调低上限时，默认起始值随之收敛
        start = adaptive["initial_workers_by_platform"]
        for tag, cap in caps.items():
            if isinstance(start.get(tag), int) and isinstance(cap, int) and start[tag] > cap:
                start[tag] = cap
    if pipeline.get("collect_workers") == "auto":
        caps = pipeline.get("collect_workers_by_platform") or {}
        pipeline["collect_workers"] = sum(caps.values()) or 12
    for key, value in pipeline.items():
        if key == "weighting" and isinstance(flat.get(key), dict) and isinstance(value, dict):
            merge(flat[key], value, "", {})       # 在权重方案说明上补充或改名
        elif key in flat:
            raise LayerError(f"pipeline 段落不能写 {key}；请写在 brand/inputs/algorithm/platforms 段落")
        else:
            flat[key] = value
        prov[key] = src("pipeline", key)

    ordered = {k: flat[k] for k in FLAT_ORDER if k in flat}
    ordered.update({k: v for k, v in flat.items() if k not in ordered})
    return ordered, prov


def engine_constants() -> dict:
    """读取流水线代码中写死的算法常量（只导入纯函数模块，不联网）。"""
    import sys
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from geo import metrics, report_board
    return {
        "recommend_threshold": metrics.RECOMMEND_THRESHOLD,
        "natural_tiers": ["L1", "L2", "L3"],
        "score_weights": {"mention": report_board.W_MIND, "position": report_board.W_RANK,
                          "recommendation": report_board.W_WOM},
        "rank_cutoff": report_board.RANK_FLOOR,
        "low_exposure_threshold": report_board.CONF_FLOOR,
    }


def engine_fixed_mismatches(algorithm: dict) -> list[str]:
    fixed = load_json(DEFAULTS / "algorithm.json").get("engine_fixed") or {}
    actual = engine_constants()
    problems = []
    for key, where in fixed.items():
        want = algorithm.get(key)
        have = actual.get(key)
        if isinstance(want, dict) and isinstance(have, dict):
            same = set(want) == set(have) and all(float(want[k]) == float(have[k]) for k in want)
        elif isinstance(want, (int, float)) and isinstance(have, (int, float)):
            same = float(want) == float(have)
        else:
            same = want == have
        if not same:
            problems.append(f"algorithm.{key} = {json.dumps(want, ensure_ascii=False)}，"
                            f"但流水线固定为 {json.dumps(have, ensure_ascii=False)}（{where}）")
    return problems


def executable_errors(config: dict) -> list[str]:
    """用流水线自己的校验检查采集策略能否执行（纯函数，不联网）。"""
    import sys
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from geo import collection_retry, collection_scheduler
    errors = []
    for name, check in (("重采策略", lambda: collection_retry.policy(config)),
                        ("自适应并发", lambda: collection_scheduler.plans(config, config["platforms"]))):
        try:
            check()
        except (ValueError, TypeError, KeyError) as exc:
            errors.append(f"{name}：{exc}")
    return errors


def resolve(project: dict, rtype: str | None = None, batch_patch: dict | None = None,
            check_engine: bool = True) -> dict:
    """返回 {config, provenance, layers, doc}；config 不含 raw_dir/out_dir。"""
    layers = project_layers(project, rtype, batch_patch)
    doc, origin = merged_doc(layers)
    config, provenance = flatten(doc, origin)
    if check_engine:
        problems = executable_errors(config)
        if problems:
            raise LayerError("解析出的配置无法被流水线执行：\n  · " + "\n  · ".join(problems))
    if check_engine:
        problems = engine_fixed_mismatches(doc.get("algorithm") or {})
        if problems:
            raise LayerError("以下算法参数目前写死在流水线代码中，项目覆盖不会生效，已拒绝：\n  · "
                             + "\n  · ".join(problems))
    return {"config": config, "provenance": provenance, "layers": layers, "doc": doc}


# ───────────────────────── 项目隔离 ─────────────────────────

def data_root(project: dict) -> Path:
    return (ROOT / project["data_root"]).resolve()


def reports_root(project: dict) -> Path:
    return (ROOT / project["reports_root"]).resolve()


def brand_names(project: dict) -> set[str]:
    names = {((project.get("config") or {}).get("brand") or {}).get("name")}
    for spec in (project.get("report_types") or {}).values():
        names.add(((spec.get("config") or {}).get("brand") or {}).get("name"))
    return {n for n in names if n}


def isolation_errors(project: dict, config: dict) -> list[str]:
    """配置引用的题库、调研和运行目录必须都在本项目数据根内。"""
    root, errors = data_root(project), []
    for key in (*PATH_INPUTS, "raw_dir", "out_dir"):
        if key not in config:
            continue
        path = _repo_path(config[key])
        if not path.is_relative_to(root):
            errors.append(f"{key} 不在本项目数据目录 {rel(root)} 内：{rel(path)}")
        elif key in PATH_INPUTS and not path.is_file():
            errors.append(f"{key} 指向的文件不存在：{rel(path)}")
    if config.get("brand") not in brand_names(project):
        errors.append(f"配置主体「{config.get('brand')}」不是项目 {project['id']} 登记的主体")
    quota, total = config.get("tier_quota"), config.get("n_questions")
    if isinstance(quota, dict) and isinstance(total, int) and sum(quota.values()) != total:
        errors.append(f"tier_quota 合计 {sum(quota.values())} 与 n_questions {total} 不一致")
    return errors


def comparable(config: dict) -> dict:
    """用于核对的规范形式：路径解析为绝对路径，去掉批次目录与流水线缺省等价键。"""
    out = copy.deepcopy(config)
    for key in ("raw_dir", "out_dir"):
        out.pop(key, None)
    for key in PATH_INPUTS:
        if key in out:
            out[key] = str(_repo_path(out[key]))
    for key, value in ENGINE_IMPLICIT.items():
        if out.get(key) == value:
            out.pop(key)
    return out


def adopt(project: dict, rtype: str | None, target: dict) -> dict:
    """计算一个本批补丁，使 resolve(project, rtype, 补丁) 与 target 一致（不含批次目录）。"""
    current = resolve(project, rtype, check_engine=False)
    want = comparable(target)
    have = comparable(current["config"])
    patch: dict = {}
    brand = {}
    for key, flat_key in (("name", "brand"), ("aliases", "aliases"), ("industry", "industry")):
        if want.get(flat_key) != have.get(flat_key):
            brand[key] = want.get(flat_key)
    if brand:
        patch["brand"] = brand
    inputs = {}
    for key in INPUT_KEYS:
        if want.get(key) != have.get(key):
            value = target.get(key)
            inputs[key] = _repo_rel(value) if key in PATH_INPUTS and value else value
    if inputs:
        patch["inputs"] = inputs
    algorithm = {}
    for path, key in ALGO_FLAT.items():
        if want.get(key) != have.get(key):
            node = algorithm
            for part in path[:-1]:
                node = node.setdefault(part, {})
            node[path[-1]] = want.get(key)
    if algorithm:
        patch["algorithm"] = algorithm
    plats = {}
    tw = [p["tag"] for p in want.get("platforms", [])]
    th = [p["tag"] for p in have.get("platforms", [])]
    if tw != th:
        plats["set"] = tw
    wweights = {p["tag"]: p["weight"] for p in want.get("platforms", [])}
    if wweights != {p["tag"]: p["weight"] for p in have.get("platforms", [])}:
        match = [pid for pid, prof in weight_profiles().items() if prof["weights"] == wweights]
        if match:
            plats["weight_profile"] = match[0]
        else:
            plats["weights"] = wweights
    cat = catalog()
    params = {}
    samples = want.get("samples_per_question", 1)
    for entry in want.get("platforms", []):
        base = dict(cat.get(entry["tag"], {}), weight=entry["weight"], samples=samples)
        prior = ((current["doc"].get("platforms") or {}).get("params") or {}).get(entry["tag"]) or {}
        for key, value in prior.items():
            if value is None:
                base.pop(key, None)
            else:
                base[key] = value
        delta = diff(base, entry)
        delta.pop("weight", None)
        if delta:
            params[entry["tag"]] = delta
    if params:
        plats["params"] = params
    if plats:
        patch["platforms"] = plats
    # 用 platforms 补丁重新展开后再比较其余键，避免把权重方案带来的 weighting 当差异
    trial = resolve(project, rtype, patch, check_engine=False)["config"]
    have = comparable(trial)
    handled = {"brand", "aliases", "industry", "platforms", *INPUT_KEYS, *ALGO_FLAT.values()}
    pipeline = {}
    for key in set(want) | set(have):
        if key in handled or (key in ANNOTATION_KEYS and key not in want):
            continue
        if key not in want:
            pipeline[key] = None
        elif key not in have:
            pipeline[key] = copy.deepcopy(want[key])
        elif want[key] != have[key]:
            pipeline[key] = diff(have[key], want[key])
    if pipeline:
        patch["pipeline"] = dict(sorted(pipeline.items()))
    return patch


def verify(project: dict, rtype: str | None, target: dict,
           batch_patch: dict | None = None) -> tuple[list[str], list[str]]:
    """返回 (计算口径差异, 注记差异)。前者为空才表示解析结果与原配置等价。"""
    got = comparable(resolve(project, rtype, batch_patch, check_engine=False)["config"])
    want = comparable(target)
    errors, notes = [], []
    for key in sorted(set(got) | set(want)):
        if got.get(key) != want.get(key):
            line = (f"{key}: 解析={json.dumps(got.get(key), ensure_ascii=False)[:160]} "
                    f"原配置={json.dumps(want.get(key), ensure_ascii=False)[:160]}")
            (notes if key in ANNOTATION_KEYS else errors).append(line)
    return errors, notes
