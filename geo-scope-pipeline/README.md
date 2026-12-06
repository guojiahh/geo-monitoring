# GEO-Scope Pipeline

用同一组问题采样多个 AI 服务的回答，衡量品牌在生成式搜索中的可见度。流水线保存原答和信源，计算品牌提及、提及位次、推荐等指标，并生成结构化数据和报告。真实监测指标可通过回答 ID 追溯到本次采样的原始回答。

## 流水线

```
品牌名 ──① 出题（可选）──► research.json + questions.json
              prep_bank.py：调研竞品/画像/场景 → 超量生成候选题 → 机械闸汰选

config.json ─② 采集──► data/<项目>/raw/<平台>/qNNN-n.json   多平台并发，断点续采
             ③ 评审──► judge-*.json   裁判模型先自建评分标准，再逐条给推荐值并摘录原话
             ④ 聚合──► 分平台 / 加权 / 分层 / 场景 / 画像 多个视图
             ⑤ 渲染──► results.json + report.md + report.html + report_board.html
```

`run.py` 负责 ②–⑤，`prep_bank.py` 负责 ①。也可以跳过 ①，自己按下面的格式写题库。

## 快速开始

在 `geo-scope-pipeline/` 目录执行。运行流水线需要 Python 3.10 或更新版本，完整离线测试还需安装 `pytest`。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install pytest
python run_tests.py
```

测试使用演示题库和本地桩数据。运行真实监测时，先复制示例配置，再按账号可用的模型和搜索能力调整 `config/local.json`。

```bash
cp config/example.json config/local.json

# 按实际启用的平台设置环境变量
export ARK_API_KEY=...          # 火山方舟（豆包，也是默认裁判）
export DEEPSEEK_API_KEY=...
export DASHSCOPE_API_KEY=...    # 阿里云百炼（通义千问）
export QIANFAN_API_KEY=...      # 百度千帆（文心）
export TOKENHUB_API_KEY=...     # 腾讯云 TokenHub（混元模型）

# 扫地机器人示例含 12 道题和 5 个平台
python run.py config/local.json
# 产物在 data/robot-vacuum/out/
```

从本地配置的 `platforms` 移除未启用的平台，再把剩下平台的 `weight` 调整到合计为 1。平台名称用于标识配置的采样接口，结论适用于该接口、模型和搜索设置对应的样本。例如，示例中的“腾讯元宝”使用腾讯云 TokenHub 的混元模型接口。

**费用提醒**：每次运行都会调用付费接口。费用大致等于“题数 × 平台数 × 每题采样次数”次对话，联网检索按次另计，开评审还要再加一轮裁判调用。正式跑之前先用小题库试一次。

## 用自己的品牌

两种方式：

1. **自动出题**：`python3 prep_bank.py <品牌> --out data/<项目> --aliases "别名1,别名2" --industry "品类" --competitors "竞品1,竞品2"`。默认用智谱 GLM 出题（`ZHIPU_API_KEY`），失败时降级到豆包。生成的题会过一遍机械闸：L1–L3 题面不许出现品牌词和卖点词，重复题、缺画像的题会被剔掉，剔除原因写进 `qbank_prune_log.json`。
2. **手写题库**：照 `examples/robot-vacuum/` 的格式写 `research.json` 和 `questions.json`。

然后修改本地配置中的 `brand`、`aliases`、`competitors_file`、`questions_file`、`n_questions`、`tier_quota`、`raw_dir` 和 `out_dir`，再跑 `python3 run.py <你的配置>`。

## 题库格式

每道题分四层，测的是用户在不同决策阶段会不会想到你：

| 层 | 含义 | 规则 |
|---|---|---|
| L1 | 泛需求：用户还不知道要买什么 | 题面不能出现任何品牌词、卖点词 |
| L2 | 品类选购：用户在挑这一类产品 | 同上 |
| L3 | 带约束的选购：预算、场景、顾虑 | 同上，并且必须写 `source_concern`，对应某个画像的 `concerns` |
| L4 | 点名：直接问这个品牌 | 必须点名品牌 |

L4 点名题天然容易提到品牌，所以排行、综合分、自然露出率只用 L1–L3 计算，L4 单独看口碑。

`questions.json` 每条：`id`、`tier`、`text`、`persona`，可选 `intent`（问法意图）、`track`（场景/业务线）、`source_concern`（L3 必填）。
`research.json`：`brand`、`summary`、`competitors`（至少 4 家，可带 `aliases`）、`personas`（至少 4 类，可带 `concerns`），可选 `brand_traits`、`tracks`。

## 配置说明

| 字段 | 说明 |
|---|---|
| `brand` / `aliases` | 品牌名和别名，判定“提到了没有”就靠它们（会自动扩展全半角、去空格、括号拆分等变体） |
| `platforms[]` | 每个平台一条：`tag`、`label`、`provider`、`model`、`weight`、`web_search`，按需加 `base_url`、`api_key_env`、`samples`（这个平台每题采几次）、`max_tokens`、`timeout`、`thinking`、`search_strategy` |
| `provider` | `ark`（豆包）、`deepseek`、`dashscope`（千问）、`qianfan`（文心）、`hunyuan`（混元）、`tokenhub`、`zhipu`、`moonshot`，其余 OpenAI 兼容接口用 `openai_compat` |
| `judge_model` / `judge_enabled` | 裁判模型（默认豆包，降级链见 `run.py` 的 `JUDGE_CHAIN`）；只看提及和排名时可以设 `judge_enabled: false` 省掉评审费用 |
| `tier_quota` | 各层题数，必须和题库一致 |
| `samples_per_question` | 每题默认采几次；平台条目里的 `samples` 优先 |
| `collect_workers` / `judge_workers` | 并发数 |
| `raw_dir` / `out_dir` | 原始回答和产物的目录（已在 `.gitignore` 里） |
| `issuer` | 报告署名：`name`、`small`、`tagline`、`logo`（data URI）、`product_board`；不填就署名 GEO-Scope |

采集现支持平台独立并发、自适应窗口和最多一次整题补采，并校验最终答复与缓存身份。新批次应使用独立的 `raw_dir` / `out_dir`；旧缓存缺少生成配置签名时默认拒绝复用，原文件保留。

固定题库、人工审核、完整性检查，以及 Moonshot REST/SSE、DashScope 原生接口和 TokenHub 搜索的配置，见 [采集可靠性与题库审核](docs/collection-reliability.md)。检索候选保存在 `search_candidates`，与原有 `citations` 分开，评分口径保持不变。

## 指标

- **露出率**：回答里提到该品牌的比例。加权露出率按平台 `weight` 合成。
- **位次**：在受测品牌里第几个被提到（只在提到的回答里算）。
- **推荐值**：裁判模型按自建的评分标准给 0–1 分，并摘录原话作证据；≥0.6 记为推荐。
- **有效推荐率**：提到且推荐的回答 ÷ 全部自然语境回答，比露出率更难刷。
- **四态结局**：每条回答归入 未露出 / 提及未推荐 / 提及且推荐 / 提及未评 之一。
- **信源**：回答引用的网址按域名归类，看 AI 在读谁。
- **检索行为**：联网平台实际发出的搜索词（AI 往往会改写用户的原话）。

每个数字都能在 `results.json` 里追到 `response_id`，再追到 `raw_dir` 下的原始回答文件。

## 目录

```
run.py          采集 → 评审 → 聚合 → 渲染
prep_bank.py    品牌名 → 调研 + 题库
geo/            流水线模块（llm_client 各平台接口、collect、judge、metrics、blend、report_*）
config/         示例配置
examples/       示例调研与题库
tests/          离线测试（全部用桩函数，不联网）
run_tests.py    逐个文件跑测试
```

## 许可证

MIT，见 [LICENSE](LICENSE)。
