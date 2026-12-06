# 全局默认配置

| 文件 | 用途 |
|---|---|
| [pipeline.json](pipeline.json) | 平台集合、默认权重方案、采样和并发策略 |
| [platforms.json](platforms.json) | 平台和模型参数，凭据取自环境变量 |
| [weights.json](weights.json) | 版本化平台权重 |
| [algorithm.json](algorithm.json) | 裁判、推荐阈值、自然统计范围与综合分 |
| [report.json](report.json) | 默认模板和报告设置 |

只在 `projects/<固定标识>/project.json` 写项目差异。用 `python3 scripts/geo_project.py show <标识> --provenance` 查看配置来源。[分层配置](../docs/architecture.md)
