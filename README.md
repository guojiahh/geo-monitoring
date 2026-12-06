# GEO 监测 · GEO Monitoring

测量品牌在生成式 AI 回答中的可见度。用同一套题库在多个模型接口采样，记录原始回答和引用信源，按平台与题层统计品牌提及、首推和位次，生成可下钻查看回答证据的 HTML 报告。

**[打开在线演示](https://guojiahh.github.io/geo-monitoring/)**　体验四种演示报告，或查看雅诗兰黛与 RIO 锐澳的已公开成品案例。

## 离线试用

需要 Python 3.10 或更新版本。示例使用虚构品牌和合成回答，可以在本地生成报告。

```bash
git clone https://github.com/guojiahh/geo-monitoring.git
cd geo-monitoring
python3 scripts/demo.py
```

用浏览器打开命令最后打印的阅读版 HTML，可查看自然问答、点名问答、品牌对比和引用证据。演示还会生成看板、数据报告和 Markdown，并把配置与渲染记录一并保存在临时工作区。 [演示说明](examples/README.md)

## 执行实际监测

1. 用 `python3 scripts/manage_files.py new-brand --name "品牌名" --id brand-id` 登记项目，准备独立的题库和输出目录。项目设置可以覆盖默认的平台、采样参数和权重。 [配置与批次](docs/architecture.md)
2. 准备模型接口的环境变量，选择可用的模型和联网策略，再运行采集与评审。真实采样会调用所配置的平台接口，可能计费。 [采集与评审](geo-scope-pipeline/README.md)
3. 使用 `python3 scripts/geo_project.py render` 从 `results.json` 渲染报告。自然可见度和综合排行使用 L1–L3 自然题，L4 品牌点名题单独展示。交互阅读版提供原始回答与信源。 [模板目录](templates/README.md) · [阅读版说明](geo-scope-pipeline/docs/visibility-reader.md)

## 目录

| 路径 | 用途 |
| --- | --- |
| `geo-scope-pipeline/` | 题库生成与审核、多平台采集与续跑、评审、聚合和渲染 |
| `defaults/`、`projects/` | 全局默认配置与项目级覆盖 |
| `scripts/` | 批次管理、配置生成和报告渲染 |
| `templates/` | Markdown、数据报告、看板和交互式阅读版 |
| `examples/` | 公开示例与离线演示 |

## 验证

```bash
python3 -m pip install pytest
(cd geo-scope-pipeline && python3 run_tests.py)
python3 -m unittest discover -s tests -p 'test_*.py'
python3 scripts/manage_files.py check
python3 scripts/geo_project.py check
```

GEO-Scope 流水线保留原有的 [MIT 许可证](geo-scope-pipeline/LICENSE)。
