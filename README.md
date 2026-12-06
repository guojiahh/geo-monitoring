# GEO 监测

**测量品牌在 AI 回答中被提到的频率、出现的位次，以及是否获得推荐。** 用同一套题库对比多个模型，按平台、问题和品牌查看结果，从报告回查原答和引用。

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/readme/estee-lauder.jpg" alt="雅诗兰黛 AI 可见度检测报告的实际页面" width="100%"><br>
      <strong>雅诗兰黛</strong><br>
      18 个美妆品类的品牌提及与竞品对照
    </td>
    <td width="50%" valign="top">
      <img src="docs/readme/rio.jpg" alt="RIO 锐澳 GEO 监测报告的实际页面" width="100%"><br>
      <strong>RIO 锐澳</strong><br>
      选购与消费场景中的品牌表现和平台原答
    </td>
  </tr>
</table>

**同一道题，两个平台怎样回答？** 以「养宠家庭选扫地机器人，优先看哪些配置？」为例，下面是报告中的一组虚构样例。

| 平台 | 澄湾清洁在回答中的位置 | 回答引用 |
| --- | --- | --- |
| 演示平台 A | 第 1 个品牌 | 演示品牌说明 |
| 演示平台 B | 第 2 个品牌 | 演示选购资料 |

## 本地试用

需要 Python 3.10+。示例用合成数据生成交互阅读版，无需 API Key。

```bash
git clone https://github.com/guojiahh/geo-monitoring.git
cd geo-monitoring
python3 scripts/demo.py
```

打开终端最后打印的阅读版 HTML，可以切换平台、查看回答全文、检索原题和复核引用。完整离线演示还提供看板、数据报告和 Markdown。[演示构建方法](examples/README.md#本地构建演示站点)

## 开始一次真实监测

1. **准备题库。** 用自然选购问题衡量品牌被主动提及的情况，用点名题观察 AI 对品牌的描述与评价。自然题和品牌点名题在报告中分开呈现。
2. **配置模型。** 复制示例配置，填入账号可用的模型和接口地址，通过环境变量提供密钥。多平台的权重之和须为 1。
3. **运行流水线。** 真实监测会调用配置的模型接口，可能计费。一次运行生成 `results.json`、HTML 看板、数据报告和 Markdown，原始回答按平台保存在配置指定的目录。

```bash
cd geo-scope-pipeline
cp config/example.json config/local.json
# 编辑 config/local.json，并按所选供应商设置 API Key 环境变量
python3 run.py config/local.json
```

默认示例监测扫地机器人品类，输出在 `geo-scope-pipeline/data/robot-vacuum/out/`。自定义品牌、题库格式和模型配置见[采集流水线](geo-scope-pipeline/README.md)。维护多个品牌时，可用分层项目配置分别固定题库、权重和批次。[项目与批次配置](docs/architecture.md)

## 报告与案例

| 报告视图 | 适合查看 |
| --- | --- |
| 交互阅读版 | 品牌表现、典型证据、按题查看各平台的完整回答 |
| 综合看板 | 品牌排行、平台差异、问题分层和引用来源 |
| 数据报告 | 指标明细、样本口径和逐条记录 |
| Markdown | 可编辑、可复用的报告正文 |

- [雅诗兰黛 AI 可见度报告](https://guojiahh.github.io/geo-monitoring/showcase/estee-lauder.html)
- [RIO 锐澳 GEO 监测报告](https://guojiahh.github.io/geo-monitoring/showcase/rio.html)
- [四种报告的在线演示](https://guojiahh.github.io/geo-monitoring/)

统计口径和渲染方式见[算法说明](docs/algorithm.md)、[报告模板](templates/README.md)和[阅读版指南](geo-scope-pipeline/docs/visibility-reader.md)。

## 开发验证

```bash
python3 -m pip install pytest
(cd geo-scope-pipeline && python3 run_tests.py)
python3 -m unittest discover -s tests -p 'test_*.py'
python3 scripts/manage_files.py check
python3 scripts/geo_project.py check
```

GEO-Scope 流水线沿用 [MIT 许可证](geo-scope-pipeline/LICENSE)。
