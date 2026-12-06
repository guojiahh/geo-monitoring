"""续跑不许串数据：raw 缓存必须验题面身份，不能只看文件在不在。

真实故障路径（余额不足中断是最常见的一条）：
  跑到一半 402/403 → 补足余额 → 点「重试同参数」→ 题库被重出 →
  新的 q001 是另一道题，但旧 raw/doubao_free/q001-1.json 还在 →
  collect 的 skip(已存在) 把旧答案读进来，当成新题的回答。
指标、判词、报告全建立在错位的问答对上，且全程无任何报错。
"""
import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from geo import collect, response_quality  # noqa: E402

tmp = Path(tempfile.mkdtemp())
PLAT = [{"tag": "t1", "label": "T1", "model": "m-1", "provider": "ark", "web_search": False}]


def digest(text):
    return hashlib.sha256(json.dumps(
        [{"role": "user", "content": text}], ensure_ascii=False).encode()).hexdigest()[:16]


def put_raw(qid, text, model="m-1", answer="旧答案"):
    d = tmp / "raw" / "t1"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{qid}-1.json").write_text(json.dumps({
        "question_id": qid, "sample_no": 1, "platform_tag": "t1", "ts": "x",
        "model": model, "request_digest": digest(text),
        "collection_signature": response_quality.collection_signature(dict(PLAT[0], model=model)),
        "provider_response": {}, "normalized": {"answer_text": answer},
    }, ensure_ascii=False))


calls = []


def fake_chat(model, messages, web_search=True):
    calls.append(messages[0]["content"])
    return {"choices": [{"message": {"content": "新答案"}}]}


def run(questions):
    calls.clear()
    return collect.run({"platforms": PLAT, "samples_per_question": 1}, questions,
                       chat_fn=fake_chat, out_dir=tmp / "raw", log=lambda *a: None)


# ① 题面一致 → 复用缓存，不重复花钱
put_raw("q001", "原来这道题")
run([{"id": "q001", "text": "原来这道题"}])
assert calls == [], f"题面一致却重采了，白花钱：{calls}"

# ② 同一个 q001 换题 → 不复用，更不静默覆盖可能已交付的旧批次
before = (tmp / "raw/t1/q001-1.json").read_bytes()
result = run([{"id": "q001", "text": "换过的另一道题"}])
assert calls == [] and result == {"t1": []}, "题面冲突须明确失败，不能当旧题成功或自动重采"
assert (tmp / "raw/t1/q001-1.json").read_bytes() == before

# ③ 平台换了模型 → 拒绝复用，要求独立批次目录
put_raw("q002", "某道题", model="m-1")
run([{"id": "q002", "text": "某道题"}])
assert calls == [], "模型一致不该重采"
PLAT[0]["model"] = "m-2"
result = run([{"id": "q002", "text": "某道题"}])
assert calls == [] and result == {"t1": []}, "模型冲突不能复用或覆盖历史记录"
PLAT[0]["model"] = "m-1"

# ④ 损坏缓存 → 留存证据、该条不入分，不能覆盖历史文件
(tmp / "raw" / "t1" / "q003-1.json").parent.mkdir(parents=True, exist_ok=True)
(tmp / "raw" / "t1" / "q003-1.json").write_text("{坏掉的 json")
result = run([{"id": "q003", "text": "第三题"}])
assert calls == [] and result == {"t1": []}, "损坏缓存必须作为明确缺失，不可复用"
assert (tmp / "raw/t1/q003-1.json").read_text() == "{坏掉的 json"

print("续跑数据完整性 OK")
