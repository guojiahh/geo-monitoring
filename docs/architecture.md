# 从默认配置到报告

```text
defaults/ → projects/<标识>/project.json → 批次 config.json → results.json → 报告
```

## 配置分层

默认配置之上依次合并项目 `config`、报告类型的 `report_types.<类型>.config` 和批次 `--override-file` / `--set`。字典逐键合并，列表和标量整体替换，`null` 移除下层键。每个批次使用独立的 `raw_dir` 和 `out_dir`。

| 段落 | 内容 |
|---|---|
| `brand` | 主体 `name`、`aliases` 和 `industry` |
| `inputs` | `competitors_file`、`questions_file`、固定题库清单、题数和题层配额 |
| `algorithm` | 裁判和自然题层权重等统计设置 |
| `platforms` | 平台集合 `set`、`weight_profile` 或 `weights`、各平台覆盖 `params` |
| `pipeline` | 并发、重采、题库审核和完整性等流水线参数 |

题库及调研路径以 `geo-scope-pipeline/` 为基准，必须位于项目对应的 `data/<标识>/`。权重覆盖必须匹配选定平台，合计为 1。设 `collect_workers: "auto"` 时，整体采集并发取所选平台的并发上限之和。`engine_fixed` 对应当前流水线的固定算法参数，工具会拒绝与代码不一致的配置。[算法与指标](algorithm.md)

## 批次与复现

```bash
python3 scripts/geo_project.py show brand-id --type GEO监测 --provenance
python3 scripts/geo_project.py build-config brand-id --type GEO监测 --version v01 --dry-run
python3 scripts/geo_project.py build-config brand-id --type GEO监测 --version v01
```

`build-config` 保存 `config.json` 和 `config.layers.json`，记录来源与哈希。命令仅生成本地配置。实际采集由 `geo-scope-pipeline/run.py` 执行，API 调用可能产生费用。[采集流水线](../geo-scope-pipeline/README.md)

项目可在 `report_types.<类型>.baseline` 登记历史批次配置。`python3 scripts/geo_project.py verify <标识>` 按键对比基线与当前分层配置，排除显式声明的批次特有键。

## 报告渲染

`render` 会检查项目主体、结果与素材归属、模板适用范围和算法口径。报告路径须位于项目数据根、报告根或项目专属工程目录。同名输出会被拒绝。渲染记录保存结果、素材、输出哈希与生效配置；若输出到 `03-交付/`，记录写入同批 `02-过程/`。[模板索引](../templates/README.md)
