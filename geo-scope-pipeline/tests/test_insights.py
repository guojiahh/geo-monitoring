#!/usr/bin/env python3
"""v2.3 派生层：行业语境/因果链断点/实体诊断/优化单元/难度/路线图——
判词与依据成对、目标=霸主实测值、口径修正（域名矩阵剔 L4）、缺字段降级不炸。"""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo import insights  # noqa: E402

fx = json.loads((ROOT / "fixtures" / "results.sample.json").read_text(encoding="utf-8"))

# 1) industry_stats：位次/均值/差距自洽（fixture：青禾0.6 白鲸1.0 → 青禾第2）
ist = insights.industry_stats(fx)
assert ist["leader"] == "白鲸英语" and ist["leader_exposure"] == 1.0
assert ist["brand_exposure"] == 0.6 and ist["brand_rank"] == 2
assert abs(ist["gap"] - 0.4) < 1e-9
assert "basis" in ist and ist["basis"], "判词与依据必须成对"

# 2) platform_leaders：每平台冠军锚点
pls = {p["tag"]: p for p in insights.platform_leaders(fx)}
assert pls["doubao_pro"]["leader"] == "白鲸英语" and pls["doubao_pro"]["brand_exposure"] == 0.0

# 3) causal_chain：fixture 检索词双方都有命中 → 无断点；去掉品牌命中 → 断在「搜」
ch = insights.causal_chain(fx)
assert ch and ch["search"]["brand_natural"] == 1 and ch["break_point"] is None
fx2 = copy.deepcopy(fx)
fx2["search_behavior"]["brand_in_queries"]["青禾思维"]["natural"] = 0
ch2 = insights.causal_chain(fx2)
assert ch2["break_point"] == "搜" and "0 条" in ch2["verdict"]
assert insights.causal_chain({}) is None, "无 search_behavior 必须返回 None"

# 4) entity_diagnosis：fixture L4 两条被提及、零「旗下」→ 实体基本独立
ent = insights.entity_diagnosis(fx, confusion_terms=["星火"])
assert ent["l4_mentioned"] == 2 and ent["anchored"] == 0
assert "独立" in ent["verdict"] and ent["confusion"] == {"星火": 0}

# 5) optimization_units：目标=组内霸主实测值；品牌不落后的组不出现
units = insights.optimization_units(fx)
assert len(units) == 1 and units[0]["group"] == "选购与适配筛选"
u = units[0]
assert u["leader"] == "白鲸英语" and abs(u["target"] - 1.0) < 1e-9, "目标必须=霸主实测"
assert abs(u["current"] - 0.6) < 1e-9
assert u["priority"] == "高" and u["examples"], "代表问题（用户原声）不得为空"
assert "实测" in u["basis"], "目标口径必须写明"

# 6) domain_competitor_matrix：自然口径——L4 引用剔除（fixture q002 知乎引用不计青禾共现）
mx = {row["domain"]: row for row in insights.domain_competitor_matrix(fx)}
assert mx["zhihu.com"]["per_brand"].get("青禾思维", 0) == 1, "只计 q001（L2）那次共现，q002（L4）剔除"
assert "L4" in mx["zhihu.com"]["basis"]

# 7) difficulty：维度带判词+依据+整数分；行业词命中规则表；公式印出
diff = insights.difficulty(fx)
names = {d["dimension"]: d for d in diff["dimensions"]}
assert "品牌实体基础" in names and "语料库拥挤度" in names
reg = names.get("行业合规敏感度")
assert reg and reg["score"] == 3 and "教培" in reg["reason"], "少儿英语行业应命中教培规则"
for d in diff["dimensions"]:
    assert d.get("verdict") and d.get("reason"), "判词与依据必须成对: {}".format(d)
assert "均值" in diff["formula"]

# 8) roadmap：三段、每段有动作；复测段写"题库已冻结"（哈希留在方法论声明，不进正文）
rm = insights.roadmap(fx)
assert len(rm) == 3 and all(s["actions"] for s in rm)
assert any("冻结" in a for a in rm[2]["actions"])
assert not any(fx["meta"]["qbank_version"] in a for a in rm[2]["actions"]), "哈希不进路线图正文"

# 9) verdict 四象限：fixture=在场+口碑劣 → 「被想起，但不被推荐」；改推荐值 → 占位良好
v = insights.verdict(fx)
assert v["headline"] == "被想起，但不被推荐", v
fx3 = copy.deepcopy(fx)
fx3["metrics"]["weighted"]["青禾思维"]["avg_recommend"] = 0.9
assert insights.verdict(fx3)["headline"].startswith("占位良好")
assert "basis" in v and "自然露出" in v["basis"]

# 10) 空输入全链路不炸
d0 = insights.derive({})
assert d0["verdict"] is None and d0["units"] == [] and d0["roadmap"]

# 11) 强品牌分支（v2.4）：品牌露出第一 → 参照系换第二名，杜绝自比
strong = copy.deepcopy(fx)
for plat in strong["metrics"]["natural"]["by_platform"].values():
    plat["青禾思维"]["exposure_rate"] = 1.0
nw = strong["metrics"]["natural"]["weighted"]
nw["青禾思维"].update({"exposure_rate": 0.8, "avg_rank": 2.2})
nw["白鲸英语"].update({"exposure_rate": 0.6, "avg_rank": 1.5})
strong["metrics"]["weighted"]["青禾思维"]["avg_recommend"] = 0.85
ist2 = insights.industry_stats(strong)
assert ist2["brand_rank"] == 1 and ist2["runner_up"] == "白鲸英语"
v3 = insights.verdict(strong)
assert v3["headline"] == "被想起最多，但不是第一个被说", v3["headline"]
assert "第二名「白鲸英语」" in v3["sub"] and "2.2" in v3["sub"], "位次故事必须带双方实测位次"
ch3 = insights.causal_chain(strong)
assert ch3["say"]["brand_is_leader"] and ch3["say"]["vs_name"] == "白鲸英语", "说环节参照必须换第二名"

# 12) 维持型单元 + 差距分档：品牌在组内领先 → 维持；2pp 噪声差不配高优
hold_fx = copy.deepcopy(fx)
g = hold_fx["metrics"]["by_intent_group"]["选购与适配筛选"]
g["青禾思维"]["exposure_rate"], g["白鲸英语"]["exposure_rate"] = 1.0, 0.6
u_hold = insights.optimization_units(hold_fx)
assert len(u_hold) == 1 and u_hold[0]["priority"] == "维持" and u_hold[0].get("hold")
assert u_hold[0]["target"] == u_hold[0]["current"], "维持型目标=现值（守），不造增长目标"
noise_fx = copy.deepcopy(fx)
g2 = noise_fx["metrics"]["by_intent_group"]["选购与适配筛选"]
g2["青禾思维"]["exposure_rate"], g2["白鲸英语"]["exposure_rate"] = 0.82, 0.84
u_noise = insights.optimization_units(noise_fx)
assert u_noise and u_noise[0]["priority"] == "低", "2pp 差距必须落低优（噪声区）"

print("insights v2.3 OK")

# ── 场景判词：一句话总结按场景排名出，不是全局平均 ──
def _mk_scene(sc):
    return {"meta": {"brand": "本牌", "platforms": [{"tag": "t", "weight": 1.0}]},
            "competitors": ["甲", "乙"], "questions": [], "responses": [],
            "metrics": {"by_scene": sc}}


def _rate(v):
    return {"exposure_rate": v, "avg_rank": None, "avg_recommend": None, "n": 10}


# 2 个第一 + 2 个被反超（快修侠实测形态）
v = insights.verdict(_mk_scene({
    "场景甲": {"本牌": _rate(.69), "甲": _rate(.63)},
    "场景乙": {"本牌": _rate(.61), "甲": _rate(.68)},
    "场景丙": {"本牌": _rate(.54), "甲": _rate(.41)},
    "场景丁": {"本牌": _rate(.34), "乙": _rate(.36)},
}))
assert "4 个场景里 2 个第一、2 个被反超" == v["headline"], v["headline"]
assert "场景甲" in v["sub"] and "场景丙" in v["sub"], "守住的场景没点名"
# 差距最小的（丁差 2pp）应被推为「最该先打」，而不是乙（差 7pp）
assert "「场景丁」离第一" in v["sub"], v["sub"]
assert "非全局平均" in v["basis"]

# 全部第一 → 防守盘
v2 = insights.verdict(_mk_scene({
    "甲": {"本牌": _rate(.5), "甲": _rate(.3)}, "乙": {"本牌": _rate(.4), "甲": _rate(.2)}}))
assert v2["headline"] == "2 个场景全部第一，转入防守", v2["headline"]

# 无一第一 → 报出最近的差距
v3 = insights.verdict(_mk_scene({
    "甲": {"本牌": _rate(.30), "甲": _rate(.35)}, "乙": {"本牌": _rate(.10), "甲": _rate(.50)}}))
assert "无一第一" in v3["headline"] and "只差 5.0 个百分点" in v3["headline"], v3["headline"]

# 零露出场景单独归类为空白位
v4 = insights.verdict(_mk_scene({
    "甲": {"本牌": _rate(.5), "甲": _rate(.3)}, "乙": {"本牌": _rate(0), "甲": _rate(.2)}}))
assert "空白位" in v4["sub"], v4["sub"]

# 单场景/无场景数据时退回原四象限逻辑（向后兼容，老报告不能坏）
assert insights._scene_verdict(_mk_scene({"只有一个": {"本牌": _rate(.5)}})) is None
