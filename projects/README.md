# 项目配置

`python3 scripts/manage_files.py new-brand --name "品牌名称" --id brand-id` 会为项目建立 `project.json` 和 `CONTEXT.md`，并登记报告入口及运行数据根目录。

`project.json` 保存主体、别名与各报告类型对全局默认值的覆盖。`CONTEXT.md` 记录本项目的监测范围和口径。题库、调研数据、原始回答和结果放在 `geo-scope-pipeline/data/<固定标识>/`。[分层配置](../docs/architecture.md)
