"""人工题库审核：确认绑定内容版本，在任何正式检测调用前校验。"""
import hashlib
import html
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def fingerprint(config, research, questions):
    payload = {"schema": 1, "research": research, "questions": questions,
               "config": {k: config.get(k) for k in
                          ("brand", "aliases", "industry", "n_questions", "tier_quota")}}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode()).hexdigest()


def paths(config, root):
    bank = Path(root) / config["questions_file"]
    return (bank.with_name(bank.stem + ".review.html"),
            bank.with_name(bank.stem + ".approval.json"))


def approval(config, research, questions, root):
    """缺失、损坏或版本不同均为待审；不创建或修复批准记录。"""
    _, path = paths(config, root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (isinstance(data, dict) and data.get("schema") == 1
            and data.get("status") == "approved"
            and data.get("fingerprint") == fingerprint(config, research, questions)
            and data.get("approved_at") and data.get("confirmation")):
        return data
    return None


def require_approval(config, research, questions, root):
    if config.get("question_draft_file"):
        raise ValueError("问法指南的候选题仍在人工审核，尚未定稿。请先确认选题并转换为正式题库；检测未启动。")
    if not config.get("question_review_required", False):
        return None
    record = approval(config, research, questions, root)
    if record is None:
        raise ValueError("题目尚未审核确认，或内容已修改。请先查看题目，并按 docs/collection-reliability.md 中的题库审核步骤确认当前版本。正式检测未启动。")
    return record


def approve(config, research, questions, root, expected_fingerprint, confirmation):
    """仅在外部取得用户明确确认后调用；重新读取的数据必须与展示版本一致。"""
    digest = fingerprint(config, research, questions)
    expected_confirmation = "确认题目 " + expected_fingerprint[:12]
    if digest != expected_fingerprint or confirmation.strip() != expected_confirmation:
        raise ValueError("题目版本已变化或确认文字不匹配，请重新查看并确认。")
    record = {"schema": 1, "status": "approved", "fingerprint": digest,
              "brand": config["brand"], "n_questions": len(questions),
              "approved_at": datetime.now(timezone.utc).isoformat(),
              "confirmation": expected_confirmation}
    _, path = paths(config, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".approval-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(record, out, ensure_ascii=False, indent=2)
            out.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return record


def run_paths(config, research, questions, raw_dir, out_dir):
    """改题后隔离答案及评审缓存，同一已审版本仍可断点续跑。"""
    raw, out = Path(raw_dir), Path(out_dir)
    if config.get("question_review_required", False):
        version = "qbank-" + fingerprint(config, research, questions)[:16]
        raw, out = raw / version, out / version
    return raw, out


def write_review(config, research, questions, root):
    """静态离线页面，无脚本、无远端资源；展示完整题面和调研依据。"""
    esc = lambda v: html.escape(str(v if v is not None else ""))
    digest = fingerprint(config, research, questions)
    state = "本版本已确认" if approval(config, research, questions, root) else "待你审核 · 正式检测未启动"
    tiers = {"L1": "泛需求", "L2": "品类问题", "L3": "场景约束", "L4": "品牌点名（单独分析）"}
    cards = []
    for q in questions:
        details = " · ".join(f"{label}：{esc(q[key])}" for key, label in
                             (("persona", "用户"), ("track", "场景"), ("intent", "意图")) if q.get(key))
        concern = f'<p>场景依据：{esc(q["source_concern"])}</p>' if q.get("source_concern") else ""
        cards.append(f'<article><small>{esc(q.get("id"))} · {esc(q.get("tier"))} '
                     f'{esc(tiers.get(q.get("tier"), ""))}</small>'
                     f'<h3>{esc(q.get("text"))}</h3><p>{details}</p>{concern}</article>')
    names = "、".join(str(c.get("name", "")) if isinstance(c, dict) else str(c)
                      for c in research.get("competitors", []))
    counts = " / ".join(f'{t}：{sum(q.get("tier") == t for q in questions)} 道' for t in tiers)
    body = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{esc(config['brand'])} · 题目审核</title>
<style>body{{font:16px/1.7 system-ui,sans-serif;color:#172b40;background:#f3f6fa;margin:0}}
main{{max-width:960px;margin:auto;padding:32px 20px}}article,header,details{{background:white;padding:20px 24px;margin:16px 0;border-radius:12px}}
h1{{font-size:28px}}h3{{font-size:19px;margin:8px 0}}small{{color:#526881}}pre{{white-space:pre-wrap;overflow-wrap:anywhere}}code{{background:#e8eef5;padding:4px}}p{{overflow-wrap:anywhere}}</style>
<main><header><small>{esc(state)}</small><h1>{esc(config['brand'])} · 题目审核</h1>
<p>版本 <code>{digest[:12]}</code> · 共 {len(questions)} 道 · {counts}</p>
<p>请检查题目是否对应真实客户需求、场景是否合适，以及是否有遗漏或误导。L1–L3 不含被测品牌及竞品名称；L4 点名题单独分析。</p>
<p>需要修改时，在聊天中指出题号和修改意见即可。修改后须重新查看新版并确认。</p>
<p>确认后才调用配置的平台并开始付费检测。请按 docs/collection-reliability.md 中的题库审核步骤输入当前版本的确认文字。直接关闭页面不会批准。</p>
<p>本页是生成时的快照；题目修改后请重新打开审核入口。</p></header>
<article><h2>检测范围</h2><p>{esc(research.get('summary', ''))}</p><p>竞品：{esc(names)}</p></article>
{''.join(cards)}
<details><summary>查看完整调研、客户画像和来源</summary><pre>{esc(json.dumps(research, ensure_ascii=False, indent=2))}</pre></details>
</main></html>'''
    page, _ = paths(config, root)
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(body, encoding="utf-8")
    return page, digest
