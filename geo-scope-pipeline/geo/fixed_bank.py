"""固定人工题库的题面锁定与完整性检查；只读，不调用模型或改写产物。"""
import json
import math
from collections import Counter
from pathlib import Path

from . import collect, qbank, response_quality

ROOT = Path(__file__).resolve().parents[1]
LOCKED_FIELDS = ("id", "text", "track", "tier")


def validate(questions, config, research, all_brands):
    """返回错误列表；只豁免人工题面中的竞品词及通用卖点词。"""
    errors = []
    manifest_name = config.get("fixed_question_bank_file")
    if not isinstance(manifest_name, str) or not manifest_name.strip():
        return ["缺少固定题库清单 fixed_question_bank_file"]
    try:
        manifest = json.loads((ROOT / manifest_name).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"固定题库清单无法读取：{type(exc).__name__}"]
    if not isinstance(manifest, dict):
        return ["固定题库清单必须是对象"]
    brand = config.get("brand")
    if manifest.get("brand") != brand or research.get("brand") != brand:
        errors.append("固定题库、调研与配置的品牌不一致")
    if not isinstance(manifest.get("source_revision"), str) or not manifest["source_revision"].strip():
        errors.append("固定题库清单缺少 source_revision")
    fixed = manifest.get("questions")
    if not isinstance(fixed, list) or not fixed:
        return errors + ["固定题库清单 questions 必须是非空数组"]
    if not isinstance(questions, list):
        return errors + ["题库必须是数组"]
    if len(questions) != len(fixed) or len(questions) != config.get("n_questions"):
        errors.append(f"固定题库总数不一致：清单 {len(fixed)}、当前 {len(questions)}、配置 {config.get('n_questions')}")
    for label, rows in (("固定清单", fixed), ("当前题库", questions)):
        ids = []
        for i, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                errors.append(f"{label}第 {i} 条不是对象")
                continue
            for field in LOCKED_FIELDS:
                if not isinstance(row.get(field), str) or not row[field].strip():
                    errors.append(f"{label}第 {i} 条缺少有效 {field}")
            if isinstance(row.get("id"), str):
                ids.append(row["id"])
        if len(ids) != len(set(ids)):
            errors.append(f"{label}存在重复题号")
    for i, (actual, expected) in enumerate(zip(questions, fixed), 1):
        if not isinstance(actual, dict) or not isinstance(expected, dict):
            continue
        for field in LOCKED_FIELDS:
            if actual.get(field) != expected.get(field):
                errors.append(f"第 {i} 条的 {field} 与已确认原题清单不一致")
    target_words = [brand] + list(config.get("aliases") or []) + list((all_brands or {}).get(brand) or [])
    target_words = list(dict.fromkeys(w for w in target_words if isinstance(w, str) and w.strip()))
    # 仍执行原项目结构、重复题面、配额和 L3 依据校验；仅目标品牌词受禁入规则约束。
    errors.extend(qbank.validate_bank(questions, config.get("tier_quota") or {},
                                      blacklist=(), brand_words=target_words))
    return errors


def require_collection_complete(config, questions, records_by_tag):
    """逐平台要求完整的 (题号, 样本序号) 集合和非空回答；不接受缺数报告。"""
    errors = []
    qids = [q["id"] for q in questions]
    if not qids or len(qids) != len(set(qids)):
        raise RuntimeError("采集完整性检查失败：题库为空或存在重复题号")
    if not isinstance(records_by_tag, dict):
        raise RuntimeError("采集完整性检查失败：平台记录必须是对象")
    tags = [p["tag"] for p in config["platforms"]]
    if not tags or len(tags) != len(set(tags)):
        raise RuntimeError("采集完整性检查失败：平台为空或存在重复 tag")
    for tag in set(records_by_tag) - set(tags):
        if records_by_tag[tag]:
            errors.append(f"未配置平台 {tag} 存在采集记录")
    for platform in config["platforms"]:
        tag = platform["tag"]
        expected = {(qid, sample) for qid in qids
                    for sample in range(1, collect.samples_for(config, platform) + 1)}
        records = records_by_tag.get(tag, [])
        if not isinstance(records, list):
            errors.append(f"{tag} 记录不是数组")
            continue
        seen = Counter()
        for i, rec in enumerate(records, 1):
            if not isinstance(rec, dict):
                errors.append(f"{tag} 第 {i} 条记录不是对象")
                continue
            qid, sample = rec.get("question_id"), rec.get("sample_no")
            if not isinstance(qid, str) or type(sample) is not int:
                errors.append(f"{tag} 第 {i} 条题号或样本序号无效")
                continue
            seen[(qid, sample)] += 1
            if rec.get("platform_tag") not in (None, tag):
                errors.append(f"{tag}/{qid}/{sample} 的平台标识不一致")
            issues = response_quality.validate_record(rec, platform)
            if issues:
                errors.append(f"{tag}/{qid}/{sample} 最终答复质量不合格：" + ", ".join(issues))
        missing, extra = expected - set(seen), set(seen) - expected
        if missing:
            errors.append(f"{tag} 缺少 {len(missing)} 份回答：" + ", ".join(f"{q}/{s}" for q, s in sorted(missing)))
        if extra:
            errors.append(f"{tag} 有非预期回答：" + ", ".join(f"{q}/{s}" for q, s in sorted(extra)))
        duplicates = [f"{q}/{s}" for (q, s), n in seen.items() if n > 1]
        if duplicates:
            errors.append(f"{tag} 有重复回答：" + ", ".join(duplicates))
    if errors:
        raise RuntimeError("采集完整性检查失败；保留原始记录，补齐后重试：\n" + "\n".join(errors))


def require_judging_complete(tasks):
    """只校验已有评审契约，不修改评分规则，也不验证引文事实。"""
    errors = []
    for subject, response, judge_file in tasks:
        label = f"{subject}/{response.get('id', '?')}"
        try:
            data = json.loads(Path(judge_file).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            errors.append(f"{label} 评审文件无法读取：{type(exc).__name__}")
            continue
        score = data.get("score") if isinstance(data, dict) else None
        if not isinstance(score, dict):
            errors.append(f"{label} 缺少 score 对象")
            continue
        value = score.get("recommend_value")
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or not 0 <= value <= 1):
            errors.append(f"{label} 推荐值不是有效的 0–1 数值")
        quote = score.get("evidence_quote")
        if not isinstance(quote, str) or not quote.strip():
            errors.append(f"{label} 缺少原文证据")
    if errors:
        raise RuntimeError("评审完整性检查失败；补齐评审后重试：\n" + "\n".join(errors))
