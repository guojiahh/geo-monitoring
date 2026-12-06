# 采集可靠性与题库审核

本文说明当前代码支持的选项。配置根对象控制采集流程，`platforms[]` 控制各平台请求；密钥只通过 `api_key_env` 指向的环境变量读取。

## 批次目录、缓存与完整性

新检测或模型、搜索设置变更时，分别指定新的 `raw_dir` 和 `out_dir`，例如 `data/demo/2026-11-06_v01/raw` 与 `data/demo/2026-11-06_v01/out`。这两个输出路径相对于当前工作目录，建议在仓库根目录运行，或使用绝对路径。

复用缓存需同时匹配题面摘要、模型、题号、样本序号、平台标识与 `collection_signature`，且通过最终答复质量检查。冲突、损坏或不合格的旧文件会保留并记录失败，不会原地覆盖或自动重采该槽位。

旧版本记录没有生成配置签名时默认拒绝复用。只有已核对来源的历史批次，才可在配置根对象设置 `allow_legacy_cache: true`；它仅放宽“缺少签名”，不会放宽已有签名冲突、身份或质量检查。

`require_complete` 默认 `false`。设为 `true` 后，缺失、重复、非预期样本或无效回答会阻止聚合输出；启用评审时还要求每个评审任务有合法推荐值和非空证据原文。原始记录保留，补齐后可以续跑。

质量检查拒绝空回答、可观察的截断、未完成工具调用、协议文本和重复过程规划等异常；它不判断事实准确性，也不以是否提及品牌决定重试。简短但有实质内容的拒答可以有效，来源数量不作为有效回答门槛。

## 并发与整题补采

| 配置根字段 | 默认值 | 行为 |
|---|---|---|
| `collect_workers` | `24` | 未配置独立平台池时的总并发 |
| `collect_workers_by_platform` | 未设置 | 按平台 `tag` 指定独立并发；非自适应模式下未列出的平台按 `1` 执行 |
| `collect_attempts` | `1` | 只接受 `1` 或 `2`，后者允许最多一次整题补采 |
| `collect_retry_backoff_seconds` | `2` | 首轮失败补采前等待，范围 `0–30` 秒 |
| `collect_adaptive.enabled` | `false` | 显式开启独立平台的自适应并发 |

首轮完成后只补可重试的失败样本。传输层原有 HTTP 重试和工具搜索预算仍然存在，`collect_attempts: 2` 会额外增加一次完整问题尝试。认证、权限、余额和未知错误不进入整题自动重试。

以下是两平台配置的根对象片段；两个映射必须恰好覆盖实际 `platforms[].tag`：

```json
{
  "collect_attempts": 2,
  "collect_workers_by_platform": {"platform_a": 8, "platform_b": 4},
  "collect_adaptive": {
    "enabled": true,
    "initial_workers_by_platform": {"platform_a": 4, "platform_b": 2},
    "min_workers": 2,
    "increase_after_successes": 4,
    "increase_step": 2,
    "cooldown_seconds": 2
  }
}
```

`initial_workers_by_platform` 必填；其余示例中的自适应数值也是默认值。各平台必须满足 `min_workers <= initial <= cap`，冷却时间范围为 `0–30` 秒。新采集成功累积达到阈值才增大窗口，可重试失败使窗口减半并冷却；已发出的请求继续完成，致命失败停止该平台后续投递。

每次失败的证据放在 `raw_dir/diagnostics/<tag>/<题号-样本>/`，同名 `.error.json` 指向最新证据。失败输出会脱敏已配置的密钥环境变量；这些诊断仍应作为内部运行数据保存。成功记录使用独占原子落盘，避免并行任务覆盖已选定回答。

## 平台接入

以下字段都放在对应 `platforms[]` 条目中；仍需配置 `tag`、`label`、`model`、`weight` 和 `api_key_env`。

| 路由 | 必要配置与请求行为 |
|---|---|
| Moonshot REST 搜索 | `provider: "moonshot"`、`web_search: true`、`search_strategy: "rest"`、`base_url`。客户端在根地址后追加 `/chat/completions` 与 `/tools/search`，保留工具往返及推理消息 |
| Moonshot SSE | 额外设置 `stream: true`；模型响应走流式解析，搜索保持 JSON，检查完成标记并保留失败证据 |
| DashScope 原生 | `provider: "dashscope"`、`api_format: "native"`、完整 `native_api_url`。联网时请求搜索来源；URL 包含 `/multimodal-generation/` 时使用增量 SSE |
| TokenHub | `provider: "tokenhub"`、`base_url`、`web_search: true`。请求 `web_search_options`，`search_source` 默认 `"lite"`，可设置 `reasoning_effort` |

DashScope 原生响应会合并增量正文、搜索来源和用量；缺少最终 `finish_reason` 的 SSE 不会作为完整回答返回，合法完成流无需 `[DONE]`。`finish_reason: "length"` 仍由质量检查拒绝。未选 `api_format: "native"` 时保留兼容接口路线。

Moonshot 可选字段及当前默认值：

| 字段 | 默认值 / 限制 |
|---|---|
| `search_max_rounds` | `3`，接受 `1–10` |
| `max_search_calls` | `12`，接受 `1–30` |
| `max_search_calls_per_round` | `4`，接受 `1–10` |
| `finalize_retries` | `0`，接受 `0–1` |
| `finalization_mode` | `"tool_history"`，也支持 `"detached_sources"` |
| `finalization_instruction` | 未设置，使用代码内默认收尾提示 |
| `max_inflight` | `1`，限制模型 HTTP 响应读取期间的并发 |
| `min_request_interval` / `min_search_interval` | `0` / `1.1` 秒，分别控制模型与搜索请求启动间隔 |
| `question_timeout` | 未设置；显式设置后约束单题排队、搜索及重试预算 |
| `timeout` / `http_retries` | `120` 秒 / `3`，可按平台覆盖 |

不选 `search_strategy: "rest"` 时保留旧 builtin 工具路线。限速器只在同一进程中按密钥哈希和请求类型共享；多进程或同一账号多个密钥需要调用方统一协调。模型、搜索能力与额度由实际服务端决定。

检索候选保存到 `search_candidates`，不直接改写原有 `citations` 或评分。Moonshot REST 的实际搜索调用还可从 `moonshot_search_trace` 追溯。

## 固定人工题库

在配置中指定 `fixed_question_bank_file`（相对于仓库根目录）和 `n_questions`。清单包含以下结构；`questions` 应保存全部已确认题目，顺序与正式题库一致：

```json
{
  "brand": "你的品牌",
  "source_revision": "人工确认-v01",
  "questions": [
    {"id": "q001", "text": "有哪些客服工具可选？", "track": "客服", "tier": "L2"}
  ]
}
```

这是结构片段，实际题库仍需满足总数、配额、画像、重复题和 L3 依据等原有要求。清单锁定每条的 `id`、`text`、`track`、`tier`，并核对品牌及总数；此模式豁免竞品词和通用卖点词，目标品牌在自然题中仍受禁入规则约束。

## 人工审核题库

设置 `question_review_required: true` 后，正式流水线会在平台探针和采集调用前校验审批。审核指纹绑定完整题库、调研及品牌、别名、行业、总题数、层级配额；修改后旧审批失效。`question_draft_file` 仍有值时始终阻止正式检测，必须先完成候选题定稿。

下面在仓库根目录的 Python 交互会话中执行，先将配置文件名改为自己的文件。它只生成审核页和审批记录，不启动检测：

```python
import json
from pathlib import Path
from geo import question_review

root = Path.cwd()
config_file = root / "config/example.json"

def load_inputs():
    cfg = json.loads(config_file.read_text(encoding="utf-8"))
    res = json.loads((root / cfg["competitors_file"]).read_text(encoding="utf-8"))
    qs = json.loads((root / cfg["questions_file"]).read_text(encoding="utf-8"))
    return cfg, res, qs

cfg, res, qs = load_inputs()
assert cfg.get("question_review_required") is True
assert not cfg.get("question_draft_file")
page, reviewed_digest = question_review.write_review(cfg, res, qs, root)
print("请打开并阅读审核页：", page.as_uri())
confirmation = input("读完后输入 确认题目 " + reviewed_digest[:12] + "；其他输入取消：")
cfg, res, qs = load_inputs()  # 重新读取，拒绝阅读期间发生的内容变更
assert cfg.get("question_review_required") is True
assert not cfg.get("question_draft_file")
question_review.approve(cfg, res, qs, root, reviewed_digest, confirmation)
```

确认文字不匹配或内容指纹变化时抛错，不写入审批。审核页和审批文件分别保存为题库旁的 `*.review.html` 与 `*.approval.json`；打开或关闭页面均不自动批准。批准后再执行 `python3 run.py <你的配置>`。

审核模式会在 `raw_dir` 和 `out_dir` 下追加 `qbank-<指纹前16位>/`，改题后自动隔离缓存，同一已审版本仍可续跑。平台配置变化或独立复测仍需主动创建新批次目录。
