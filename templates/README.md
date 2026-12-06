# 报告模板

通过 `python3 scripts/geo_project.py templates` 列出模板，使用 `render` 从已生成的 `results.json` 渲染单文件报告。

| 模板 | 格式 | 用途 |
|---|---|---|
| [geo-board](geo-board/template.json) | HTML | 默认仪表盘，概览综合分、平台和信源 |
| [geo-data-report](geo-data-report/template.json) | HTML | 展开指标、分组和逐条回答，便于审阅证据 |
| [geo-markdown](geo-markdown/template.json) | Markdown | 可继续编辑的文字报告 |
| [geo-visibility-reader](geo-visibility-reader/template.json) | HTML | 品牌专属阅读版，从发现和排名跳到完整回答 |

阅读版使用 schema 2 页面内容，并从内容配置读取品牌标志和配色。离线演示包含虚构品牌的成品示例。[阅读版演示](../examples/README.md)
