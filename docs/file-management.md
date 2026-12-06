# 本地文件管理

用 `new-brand` 登记品牌及数据根，再使用 `new-report` 和 `new-work` 建立独立目录。工具默认使用北京时间日期，并拒绝覆盖已有批次。索引记录在[报告库](../reports/README.md)和[工程任务](../work/README.md)。

| 路径 | 用途 |
|---|---|
| `projects/<标识>/` | `project.json` 和 `CONTEXT.md` |
| `geo-scope-pipeline/data/<标识>/<批次>/` | 批次配置、题库快照、原始回答与结果 |
| `reports/<品牌>/<批次>/01-资料/` | 报告来源和品牌素材 |
| `reports/<品牌>/<批次>/02-过程/` | 审核稿、分析与渲染记录 |
| `reports/<品牌>/<批次>/03-交付/` | 完成的报告、图片或数据表 |
| `work/<日期>_<任务>/` | 临时脚本、试验输出和日志 |

批次目录命名为 `YYYY-MM-DD_<报告类型>_v01`。交付主名用 `YYYY-MM-DD_<品牌>_<报告类型>_v01`，修订按版本递增。报告批次说明记录状态、主文件、资料与证据来源、检测时间、版本和实际运行数据路径。

更新报告总索引后执行 `python3 scripts/manage_files.py refresh-catalog` 刷新品牌首页。`python3 scripts/manage_files.py check` 检查布局、登记关系、链接和交付目录文件类型。采样凭据、原始请求和诊断日志应保存在各自的本地配置或数据目录。
