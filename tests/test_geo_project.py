"""分层配置与项目工具的离线测试：python3 -m unittest discover -s tests -p 'test_*.py'"""
import contextlib
import copy
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import geo_layers as L  # noqa: E402
import geo_project as G  # noqa: E402
import manage_files as M  # noqa: E402

ENGINE = L.engine_constants()


class Workspace:
    """临时工作区：使用公开默认配置，项目与数据全部为合成数据。"""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        shutil.copytree(ROOT / "defaults", self.root / "defaults")
        (self.root / "projects").mkdir()
        (self.root / "geo-scope-pipeline/data").mkdir(parents=True)
        self.saved = {k: getattr(L, k) for k in ("ROOT", "REPO", "DEFAULTS", "PROJECTS", "TEMPLATES",
                                                "engine_constants")}
        L.ROOT, L.REPO = self.root, self.root / "geo-scope-pipeline"
        L.DEFAULTS, L.PROJECTS, L.TEMPLATES = (self.root / "defaults", self.root / "projects",
                                               self.root / "templates")
        L.engine_constants = lambda: copy.deepcopy(ENGINE)

    def close(self):
        for k, v in self.saved.items():
            setattr(L, k, v)
        self.tmp.cleanup()

    def project(self, pid="demo", name="示例品牌", config=None, report_types=None):
        data = self.root / "geo-scope-pipeline/data" / pid
        bank = data / "bank"
        bank.mkdir(parents=True, exist_ok=True)
        (bank / "research.json").write_text("{}")
        (bank / "questions.json").write_text("[]")
        (self.root / "reports" / name).mkdir(parents=True, exist_ok=True)
        doc = {"schema": 1, "id": pid, "name": name, "work_prefix": pid,
               "data_root": f"geo-scope-pipeline/data/{pid}", "reports_root": f"reports/{name}",
               "config": config if config is not None else {
                   "brand": {"name": name, "aliases": [name]},
                   "inputs": {"competitors_file": f"data/{pid}/bank/research.json",
                              "questions_file": f"data/{pid}/bank/questions.json",
                              "tier_quota": {"L2": 10}, "n_questions": 10}},
               "report_types": report_types or {"GEO监测": {}}}
        (self.root / "projects" / pid).mkdir(exist_ok=True)
        (self.root / "projects" / pid / "project.json").write_text(json.dumps(doc, ensure_ascii=False))
        return L.load_project(pid)


class MergeTest(unittest.TestCase):
    def test_null_deletes_and_provenance(self):
        origin = {}
        doc = L.merge({}, {"a": {"x": 1, "y": 2}, "b": [1]}, "默认", origin)
        L.merge(doc, {"a": {"y": None, "z": 3}, "b": [2]}, "项目", origin)
        self.assertEqual(doc, {"a": {"x": 1, "z": 3}, "b": [2]})
        self.assertEqual(origin[("a",)], "默认")          # 整块设定时记在上级路径
        self.assertEqual(origin[("a", "z")], "项目")
        self.assertEqual(origin[("a", "y")], "项目（删除）")

    def test_diff_roundtrip(self):
        base = {"a": {"x": 1, "y": [1, 2]}, "b": 2, "c": {"k": 1}}
        target = {"a": {"x": 1, "y": [3]}, "c": {"k": 1, "n": {"m": 1}}, "d": "new"}
        patch = L.diff(base, target)
        self.assertEqual(L.merge(copy.deepcopy(base), patch, "t", {}), target)


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace()

    def tearDown(self):
        self.ws.close()

    def test_defaults_resolve(self):
        project = self.ws.project()
        config = L.resolve(project, "GEO监测")["config"]
        tags = [p["tag"] for p in config["platforms"]]
        self.assertEqual(tags, ["doubao", "deepseek", "qwen", "ernie", "yuanbao", "kimi"])
        self.assertAlmostEqual(sum(p["weight"] for p in config["platforms"]), 1)
        self.assertEqual(config["collect_workers"], sum(config["collect_workers_by_platform"].values()))
        self.assertEqual(config["judge_chain"], [{"tag": "ark", "provider": "ark"}])
        self.assertEqual(config["weighting"]["version"], "balanced-20261027-v1")

    def test_platform_subset_trims_per_platform_maps(self):
        project = self.ws.project(config={
            "brand": {"name": "示例品牌"},
            "platforms": {"set": ["doubao", "qwen"], "weights": {"doubao": 0.7, "qwen": 0.3},
                          "params": {"qwen": {"max_tokens": 4096, "search_strategy": None}}}})
        config = L.resolve(project)["config"]
        self.assertEqual(set(config["collect_workers_by_platform"]), {"doubao", "qwen"})
        self.assertEqual(set(config["collect_adaptive"]["initial_workers_by_platform"]), {"doubao", "qwen"})
        self.assertEqual(config["collect_workers"], 32)
        qwen = config["platforms"][1]
        self.assertEqual(qwen["max_tokens"], 4096)
        self.assertNotIn("search_strategy", qwen)
        self.assertNotIn("weighting", config)

    def test_low_caps_clamp_adaptive_start(self):
        project = self.ws.project(config={
            "brand": {"name": "示例品牌"},
            "platforms": {"set": ["doubao", "qwen"], "weights": {"doubao": 0.5, "qwen": 0.5}},
            "pipeline": {"collect_workers_by_platform": {"doubao": 3, "qwen": 12}}})
        config = L.resolve(project)["config"]
        self.assertEqual(config["collect_adaptive"]["initial_workers_by_platform"], {"doubao": 3, "qwen": 8})
        with self.assertRaisesRegex(L.LayerError, "无法被流水线执行"):
            L.resolve(project, None, {"pipeline": {"collect_attempts": 3}})

    def test_weight_errors(self):
        project = self.ws.project()
        with self.assertRaisesRegex(L.LayerError, "权重与所选平台不一致"):
            L.resolve(project, None, {"platforms": {"set": ["doubao", "qwen"]}})
        with self.assertRaisesRegex(L.LayerError, "合计须为 1"):
            L.resolve(project, None, {"platforms": {"set": ["doubao", "qwen"],
                                                    "weights": {"doubao": 0.5, "qwen": 0.4}}})
        with self.assertRaisesRegex(L.LayerError, "不在 defaults/platforms.json"):
            L.resolve(project, None, {"platforms": {"set": ["chatgpt"], "weights": {"chatgpt": 1}}})

    def test_engine_fixed_override_refused(self):
        project = self.ws.project()
        with self.assertRaisesRegex(L.LayerError, "写死在流水线"):
            L.resolve(project, None, {"algorithm": {"score_weights": {"mention": 50, "position": 25,
                                                                      "recommendation": 25}}})
        config = L.resolve(project, None, {"algorithm": {"judge": {"model": "other-judge"}}})["config"]
        self.assertEqual(config["judge_model"], "other-judge")

    def test_unknown_section_refused(self):
        project = self.ws.project()
        with self.assertRaisesRegex(L.LayerError, "未知段落"):
            L.resolve(project, None, {"collect_workers": 3})

    def test_isolation(self):
        project = self.ws.project()
        other = self.ws.project("other", "别的品牌")
        config = L.resolve(project, "GEO监测")["config"]
        self.assertEqual(L.isolation_errors(project, config), [])
        config["questions_file"] = "data/other/bank/questions.json"
        self.assertTrue(any("不在本项目数据目录" in e for e in L.isolation_errors(project, config)))
        foreign = L.resolve(other)["config"]
        self.assertTrue(any("不是项目 demo 登记的主体" in e for e in L.isolation_errors(project, foreign)))

    def test_adopt_then_verify(self):
        project = self.ws.project()
        target = copy.deepcopy(L.resolve(project, "GEO监测")["config"])
        target["platforms"] = [p for p in target["platforms"] if p["tag"] != "kimi"]
        weights = {"doubao": 0.485, "deepseek": 0.2, "qwen": 0.12, "ernie": 0.085, "yuanbao": 0.11}
        for p in target["platforms"]:
            p["weight"] = weights[p["tag"]]
        target["platforms"][0]["timeout"] = 33
        del target["platforms"][2]["api_format"]
        for key in ("collect_workers_by_platform",):
            target[key].pop("kimi")
        target["collect_adaptive"]["initial_workers_by_platform"].pop("kimi")
        target["collect_workers"] = 7
        del target["collect_attempts"]
        target["brand_notes"] = ["测试说明"]
        del target["weighting"]
        patch = L.adopt(project, "GEO监测", target)
        self.assertEqual(patch["platforms"]["weight_profile"], "original-report-five")
        self.assertEqual(patch["platforms"]["params"]["doubao"], {"timeout": 33})
        self.assertIsNone(patch["pipeline"]["collect_attempts"])
        errors, notes = L.verify(project, "GEO监测", target, patch)
        self.assertEqual(errors, [])
        self.assertEqual(len(notes), 1)  # weighting 为注记字段，单列提示


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace()

    def tearDown(self):
        self.ws.close()

    def run_cli(self, *argv):
        buf, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            code = G.main(list(argv))
        return code, buf.getvalue(), err.getvalue()

    def test_build_config_writes_frozen_batch_once(self):
        self.ws.project(report_types={"GEO监测": {"config": {"pipeline": {"judge_workers": 3}}},
                                      "日报": {"runner": {"command": "专用命令"}},
                                      "看板": {"collects": False}})
        code, out, err = self.run_cli("build-config", "demo", "--type", "GEO监测", "--version", "v01",
                                      "--date", "2026-11-10", "--set", "pipeline.collect_workers=5")
        self.assertEqual(code, 0, err)
        batch = self.ws.root / "geo-scope-pipeline/data/demo/2026-11-10_GEO监测_v01"
        config = json.loads((batch / "config.json").read_text())
        layers = json.loads((batch / "config.layers.json").read_text())
        self.assertEqual(config["raw_dir"], "data/demo/2026-11-10_GEO监测_v01/raw")
        self.assertEqual((config["judge_workers"], config["collect_workers"]), (3, 5))
        self.assertEqual(layers["provenance"]["collect_workers"], "本批覆盖")
        self.assertEqual(layers["config_sha256"], L.sha256(batch / "config.json"))
        code, _, err = self.run_cli("build-config", "demo", "--type", "GEO监测", "--version", "v01",
                                    "--date", "2026-11-10")
        self.assertEqual(code, 1)
        self.assertIn("不覆盖", err)
        self.assertIn("专用命令", self.run_cli("build-config", "demo", "--type", "日报", "--version", "v01")[2])
        self.assertIn("不单独采集", self.run_cli("build-config", "demo", "--type", "看板", "--version", "v01")[2])


class ManageFilesTest(unittest.TestCase):
    def test_new_brand_creates_project_scaffold(self):
        ws = Workspace()
        try:
            root = ws.root
            (root / "reports").mkdir(exist_ok=True)
            (root / "reports/README.md").write_text(
                "# 报告库\n\n## 品牌导航\n\n| 品牌 | 固定标识 | 工程任务前缀 | 运行数据 |\n|---|---|---|---|\n\n"
                "## 报告索引\n\n| 品牌或项目 | 日期（北京时间） | 报告类型 | 版本 | 状态 | 入口 |\n"
                "|---|---|---|---|---|---|\n", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(M.main(["new-brand", "--name", "新品牌", "--id", "new-brand"], root), 0)
            project = L.load_project("new-brand")
            self.assertEqual((project["name"], project["work_prefix"]), ("新品牌", "new-brand"))
            self.assertTrue((root / "projects/new-brand/CONTEXT.md").is_file())
            config = L.resolve(project)["config"]
            self.assertEqual(config["brand"], "新品牌")
            errors = [e for e in M.check(root) if "projects" in e]
            self.assertEqual(errors, [])
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(M.main(["new-brand", "--name", "新品牌", "--id", "new-brand"], root), 1)
        finally:
            ws.close()


class PublicWorkspaceTest(unittest.TestCase):
    def test_check_passes(self):
        with contextlib.redirect_stdout(io.StringIO()):
            errors, _ = G.check_all()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
