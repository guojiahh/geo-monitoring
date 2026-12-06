# 离线演示

也可以直接在浏览器里查看同一组公开样例。[在线演示](https://guojiahh.github.io/geo-monitoring/)

在仓库根目录运行：

```bash
python3 scripts/demo.py
```

命令创建一个临时工作区，用虚构的品牌、回答和引用生成仪表盘、阅读版、长报告和 Markdown。打开日志最后一行的 HTML 路径即可查看交互报告。输出保存在演示工作区的 `reports/`，相应的分层配置、样例输入及渲染记录一起保留。演示无需 API Key。

使用 `python3 scripts/demo.py --output-dir /tmp/my-geo-demo` 可指定一个新目录。为保留已有内容，同名目录会被拒绝。样例使用独立的合成数据。[阅读版样例源文件](../geo-scope-pipeline/examples/reader-brand.example/)

## 本地构建演示站点

```bash
python3 scripts/build_pages.py --output-dir /tmp/geo-monitoring-pages
python3 -m http.server 8000 --directory /tmp/geo-monitoring-pages
```

访问 `http://localhost:8000/` 查看首页和各报告。在线演示由同一构建命令生成，再发布到 GitHub Pages。
