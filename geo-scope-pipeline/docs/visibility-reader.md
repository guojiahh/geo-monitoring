# 品牌专属阅读版

将流水线的 `results.json` 渲染为单文件 HTML。内容包括品牌自然提及率、首推率、受测品牌综合排名、逐题对比、原答与引用、信源和同题复测方案。网页的交互和素材可以离线使用，打开引用链接时需要网络。

## 离线演示

在 `geo-scope-pipeline/` 目录运行。示例使用虚构品牌、回答、评分和链接，适合查看页面内容与输入结构。

```bash
python3 -m geo.report_reader examples/reader-brand.example/results.json \
  --content examples/reader-brand.example/content.json \
  --out data/reader-demo/report.html
```

在浏览器打开 `data/reader-demo/report.html`。输出文件已存在时命令会报错，可指定新的输出路径。演示示例的逐题复核绑定了 `results.json` 的 SHA-256，复制时请保留四个文件及其相对位置。

- [results.json](../examples/reader-brand.example/results.json) 包含 5 道题及每题两个平台的示例回答。
- [content.json](../examples/reader-brand.example/content.json) 声明页面内容、品牌标志、配色、结论和典型证据。
- [question-leaders.json](../examples/reader-brand.example/question-leaders.json) 展示可核对的自然题候选和明确推荐。
- [logo.svg](../examples/reader-brand.example/logo.svg) 是为虚构演示品牌制作的标志。

## 渲染自己的报告

1. 使用同一批次的 `results.json` 和证据。品牌标志用官方 SVG 或 PNG，主题色来源填写对应的品牌官网。取色工具会给出主色、强调色和字体建议，写入报告前请对照官网确认。下面的 `brand.example` 是占位域名。

   ```bash
   python3 ../scripts/brand_palette.py --url https://brand.example/ \
     --logo data/my-brand/brand/logo.svg \
     --out data/my-brand/brand/palette.json
   ```

2. 以示例 `content.json` 为起点填写本批内容。`logo.path`、首屏图 `hero.image` 和外部证据 JSON 的路径均相对于内容文件。`theme.source.page` 用于记录配色出处。必备配色或标志缺失时渲染会终止。

3. 按上面的命令替换结果、内容与 HTML 路径。交付前核对每条典型证据和原答是否对应，并确认完整问答中包含的模型回答、来源和可下载附件可以随报告分享。

## 页面内容 schema 2

| 字段 | 如何填写 |
| --- | --- |
| `logo`、`theme` | 品牌标志、`primary` 主色、可选 `accent` 强调色、`source.page` 配色出处 |
| `findings.conclusions[]` | 填写 `scope`、`title`、`text`。按本批实际题型覆盖 `natural` 和 `brand` |
| `findings.evidence[]` | 填写原答 `response_id`、`quote` 逐字引文、`analysis`，可补充 `summary` |
| `answer_review` | `source: "results"` 可直接读取本批结果，`brand_evaluation_ids` 与 `brand_cognition_ids` 分别填写品牌评价题和认知题。两组互斥并合计覆盖所有品牌题 |
| `categories.question_leaders.path` | 可选的自然题对比文件。每一道自然题必须对应各平台的一份原答，候选名称和明确推荐引文须能在原答核对 |
| `categories.competitor_review.path` | 可选的扩展竞品复核。绑定本批结果哈希并覆盖全部自然题原答，页面按扩展后的受测品牌范围重算 |
| `sources.official_domains` | 用品牌的公开官网域名标注来源 |
| `service`、`delivery` | 覆盖服务方案与复测计划，设为 `false` 可关闭对应章节 |

完整问答以每题每平台一份回答为前提，缺少或出现重复记录会报错。若已有独立复核文件，可使用 `answer_review.path` 入口，渲染时会核对原题、原答、引用和品牌顺序。

自然指标使用 L1–L3 题与配置的平台权重。点名题独立展示，评价题保留有评分的推荐值。逐题比较按提及的不同平台数排序，同数时比较明确推荐和首次出现。目标提及率可采用分档标准或项目自定义值，报告将目标与本批实测数据分别展示。
