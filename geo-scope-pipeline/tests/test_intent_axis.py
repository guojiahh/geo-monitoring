#!/usr/bin/env python3
"""v3.4 意图轴：配比预设/目标分配/汰选择优/闸门校验。

背景：分层轴（L1~L4 心智阶段）此前已强制执行，意图轴（问法构成）却只做事后
切片——实跑曾偏科到 选购 52%/价格 6%，而实测证明分意图霸主完全不同。
本测试守住"意图轴纳入配额与闸门"这件事。"""
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo import autogen, intents, qbank  # noqa: E402

# ── 1) 配比归一化 ──
m = intents.normalize_mix("均衡摸底")
assert abs(sum(m.values()) - 1.0) < 1e-9, m
assert set(m) == set(intents.GROUP_NAMES)
m2 = intents.normalize_mix({"口碑与信任验证": 3, "选购与适配筛选": 1})  # 非归一权重
assert abs(m2["口碑与信任验证"] - .75) < 1e-9 and abs(m2["价格与预算决策"]) < 1e-9
assert intents.normalize_mix(None) is None
for bad, why in [("不存在的预设", "未知预设名"), ({"瞎写的组": 1}, "未知组名"),
                 ({"对比与盘点": 0}, "全零")]:
    try:
        intents.normalize_mix(bad)
        raise AssertionError(f"{why} 应抛 ValueError")
    except ValueError:
        pass

# ── 2) 目标分配：最大余数法，和恒等于总数 ──
for n in (7, 13, 30, 78, 100):
    t = intents.mix_targets("均衡摸底", n)
    assert sum(t.values()) == n, (n, t)
assert intents.mix_targets("均衡摸底", 0) == {}

# ── 3) 汰选：意图轴把超标组压回目标 ──
CONCERNS = ["怕太烈", "价格", "热量", "口味不踩雷"]
RESEARCH = {"brand": "某酒", "brand_traits": ["轻醺"],
            "competitors": [{"name": "梅影", "aliases": ["梅影"], "traits": ["青梅"]}],
            "personas": [{"name": f"画像{i}", "description": "x", "concerns": CONCERNS}
                         for i in range(4)]}
# 候选：L2 超生 20 道，其中 16 道"推荐"（选购组）、4 道"口碑"——严重偏科。
# 题面必须真实各异：模板句会被 3-gram 查重闸正当防卫掉（历史夹具事故）。
_BUY = ["低度酒里哪个牌子口感比较柔和", "夏天冰箱囤点什么喝的合适",
        "便利店能买到的罐装饮品有推荐吗", "聚会带上桌不容易出错的选什么",
        "女生喝的话度数多少比较合适", "第一次尝试该从哪种口味入手",
        "送人体面又不贵的有哪些选择", "露营带出门方便携带的怎么挑",
        "追剧配着喝有仪式感的有什么", "不想喝太甜的应该看哪些指标",
        "网购囤货整箱买划不划算", "宵夜配着吃解腻的喝什么好",
        "新手怎么区分不同基酒的差别", "野餐场景适合带哪一类",
        "工作日晚上小酌该选轻一点的吗", "过年家里备一些什么拿得出手"]
_WOM = ["网上说的那些评价到底可不可信", "有没有喝完第二天头疼的情况",
        "配料表干不干净有人查过吗", "买到临期货的概率大不大"]
cands = []
for i, text in enumerate(_BUY + _WOM):
    cands.append({"id": f"c{i:03d}", "tier": "L2", "kind": "category", "text": text,
                  "persona": f"画像{i % 4}", "intent": "推荐" if i < len(_BUY) else "口碑"})
QUOTA = {"L1": 0, "L2": 10, "L3": 0, "L4": 0}

kept_plain, _ = qbank.prune([dict(c) for c in cands], RESEARCH, QUOTA)
plain = Counter(intents.group_of(q) for q in kept_plain)
kept_mix, log_mix = qbank.prune([dict(c) for c in cands], RESEARCH, QUOTA,
                                intent_mix={"选购与适配筛选": .6, "口碑与信任验证": .4})
mixed = Counter(intents.group_of(q) for q in kept_mix)
assert len(kept_mix) == 10, len(kept_mix)
# 目标 6/4；候选池只有 4 道口碑，全留；选购从 16 压到 6
assert mixed["口碑与信任验证"] == 4, mixed
assert mixed["选购与适配筛选"] == 6, mixed
assert mixed["口碑与信任验证"] > plain["口碑与信任验证"], (dict(plain), dict(mixed))
assert any("意图组" in str(e.get("reason")) for e in log_mix), "汰选日志未记意图轴理由"

# ── 4) 闸门：偏科题库被拦下，达标题库放行 ──
BL, BW = ["轻醺", "青梅"], ["某酒", "梅影"]
errs_ok = qbank.validate_bank(kept_mix, QUOTA, BL, brand_words=BW,
                              intent_mix={"选购与适配筛选": .6, "口碑与信任验证": .4})
assert not errs_ok, errs_ok
errs_bad = qbank.validate_bank(kept_plain, QUOTA, BL, brand_words=BW,
                               intent_mix={"选购与适配筛选": .3, "口碑与信任验证": .7})
assert any("意图配比偏离" in e for e in errs_bad), errs_bad
# 不给 intent_mix 时行为完全不变（向后兼容：现有调用方一个都不能坏）
assert not qbank.validate_bank(kept_plain, QUOTA, BL, brand_words=BW)

# ── 5) L4 不参与意图轴 ──
c4, n13 = qbank.intent_distribution(
    kept_mix + [{"tier": "L4", "intent": "品牌口碑求证", "text": "某酒怎么样"}])
assert n13 == 10, n13


print("intent axis v3.4 OK")

# ── 7) 补量循环（v3.6）：某层被闸门砍穿时定向补生成，而不是整单报废 ──
import random  # noqa: E402
_P = ["获客","留存","转化","工单","话术","标签","分层","触达","质检","排班","坐席","知识库",
      "外呼","表单","审批","对账","报表","抓取","填报","巡检","打标","分流","归因","协同",
      "私域","公域","社群","裂变","召回","线索","商机","跟进","回访","流失","并发","延迟",
      "扩容","灰度","回滚","权限","审计","合规","脱敏","加密","备份","编排","路由","ansible"]
_RES = {"brand": "甲", "brand_traits": ["卖点甲"],
        "competitors": [{"name": f"竞{i}", "aliases": [f"竞{i}"], "traits": [f"禁词{i}"]}
                        for i in range(6)],
        "personas": [{"name": f"画像{i}", "concerns": ["c1"]} for i in range(4)]}
_calls = {"n": 0}


def _ask_short(prompt, want_list=False, use_search=False):
    """第一批故意只给一半可用（其余撞卖点词闸），逼出补量轮。"""
    if not want_list:
        return dict(_RES)
    import re as _re
    m = _re.search(r"只生成 (L\d) 层的 (\d+) 道", prompt)
    tier, n = m.group(1), int(m.group(2))
    _calls["n"] += 1
    first = _calls["n"] <= 4          # 前四次是首轮四层
    out = []
    for i in range(n):
        rnd = random.Random(f"{tier}-{_calls['n']}-{i}")
        body = "".join(rnd.sample(_P, 5))
        # 首轮一半题掺入竞品卖点词 → 被黑名单闸剔除，制造缺口
        if first and i % 2 == 0:
            body = "禁词{}".format(i % 6) + body
        out.append({"id": f"c{i}", "tier": tier, "kind": "brand" if tier == "L4" else "category",
                    "text": ("甲" + body) if tier == "L4" else body,
                    "persona": f"画像{i % 4}", "intent": ["推荐", "口碑", "价格"][i % 3],
                    **({"source_concern": "c1"} if tier == "L3" else {})})
    return out


_Q = {"L1": 4, "L2": 8, "L3": 6, "L4": 4}
_logs = []
_r, _qs, _pl = autogen.generate("甲", quota=_Q, ask=_ask_short, log=_logs.append,
                                no_source_gate=True)
from collections import Counter as _C  # noqa: E402
assert dict(_C(q["tier"] for q in _qs)) == _Q, dict(_C(q["tier"] for q in _qs))
assert any("补量第" in str(m) for m in _logs), "缺口未触发补量轮"
assert any("超生" in str(m) and "倍" in str(m) for m in _logs), "未记录自适应超生倍数"

print("intent axis + topup v3.6 OK")

# ── 8) 场景轴（v3.8）：指标按决策场景独立聚合，不是从总榜切片 ──
from geo import blend  # noqa: E402

_QS = [{"id": f"q{i:03d}", "tier": "L2" if i < 6 else ("L4" if i >= 8 else "L3"),
        "track": "场景甲" if i % 2 == 0 else "场景乙", "persona": "p", "intent": "推荐",
        "text": f"第{i}问"} for i in range(10)]
_PLATS = [{"tag": "t1", "label": "T1", "weight": 1.0}]
# 甲场景里 A 强、乙场景里 B 强——总榜会把两者抹平，分场景才看得出
_RS = []
for q in _QS:
    who = "甲家" if q["track"] == "场景甲" else "乙家"
    # responses 是扁平形状（answer_text 直接在顶层），不是 raw 里的 normalized 嵌套
    _RS.append({"id": f"{q['id']}-t1-1", "question_id": q["id"], "platform_tag": "t1",
                "answer_text": f"推荐{who}这家", "brand_order": [who]})
_SUBS = {"本品牌": ["本品牌"], "甲家": ["甲家"], "乙家": ["乙家"]}
_scene = blend.by_bucket(_QS, _RS, {}, _SUBS, _PLATS,
                         lambda q: None if q.get("tier") == "L4" else qbank.track_of(q))
assert set(_scene) == {"场景甲", "场景乙"}, set(_scene)
assert _scene["场景甲"]["甲家"]["exposure_rate"] == 1.0, _scene["场景甲"]["甲家"]
assert _scene["场景甲"]["乙家"]["exposure_rate"] == 0.0
assert _scene["场景乙"]["乙家"]["exposure_rate"] == 1.0
# L4 不进任何场景桶（点名题露出恒真）
assert sum(len(v) and 1 for v in _scene.values()) == 2
_n_l4 = sum(1 for q in _QS if q["tier"] == "L4")
assert _n_l4 == 2, "夹具应含 L4"

# 调研契约：客群判定 + 场景措辞硬要求进了提示词
P = autogen._RESEARCH_PROMPT
assert '"audience"' in P and "toB" in P and "toC" in P, "缺客群判定"
assert "严禁给 toC 品牌写" in P, "缺 toC 措辞守卫——「采购」会把 7/9 的单子带偏"
assert "决策场景" in P and '"scene"' in P, "缺场景字段"
# 守卫：audience 异形归 unknown、tracks 保留 scene/keyword
_g = autogen._guard_research({"audience": "瞎写", "tracks": [
    {"name": "甲", "keyword": "k", "scene": "s", "desc": "d"}, {"name": ""}],
    "competitors": [], "personas": []}, "X")
assert _g["audience"] == "unknown", _g["audience"]
assert _g["tracks"] == [{"name": "甲", "keyword": "k", "scene": "s", "desc": "d"}], _g["tracks"]
for a in ("toB", "toC", "B2B2C"):
    assert autogen._guard_research({"audience": a, "competitors": [], "personas": []},
                                   "X")["audience"] == a

print("scene axis v3.8 OK")

# ── 9) 每场景 N 题的配额换算（v3.9）──
# 上限从常量取，别写死数字——N_QUESTIONS_RANGE 改过一次，写死的测试当场变谎报
_LO, _HI = autogen.N_QUESTIONS_RANGE
_q = autogen.quota_for_scenes(25, 4)
assert sum(_q.values()) == 100, _q
assert autogen.quota_for_scenes(50, 2) == _q, "同总量应得同配额"
assert sum(autogen.quota_for_scenes(_HI // 4, 4).values()) == _HI, "刚好到上限应放行"
try:
    autogen.quota_for_scenes(_HI // 4 + 1, 4)      # 越过上限
    raise AssertionError("超上限应抛错")
except ValueError as e:
    assert "超过单任务上限" in str(e), e

print("scene quota v3.9 OK")

# ── 9) 每场景 N 题（v3.9 会议口径）：题量按场景数倒推，不是总量分摊 ──
for _per, _n, _want in [(50, 4, 200), (50, 3, 150), (30, 4, 120)]:
    _q, _tot, _w = autogen.scene_quota(_per, _n)
    assert _tot == _want and _w == _want, (_per, _n, _tot, _w)
    assert sum(_q.values()) == _want
# 触顶必须如实返回真实诉求，不能默默截断
_q5, _tot5, _w5 = autogen.scene_quota(50, 5)
assert _tot5 == autogen.N_QUESTIONS_RANGE[1] and _w5 == 250, (_tot5, _w5)
_RES9 = {"brand": "X", "brand_traits": ["t"], "audience": "toB",
         "tracks": [{"name": f"场景{i}", "scene": f"情境{i}"} for i in range(4)],
         "competitors": [{"name": f"c{i}", "aliases": [f"c{i}"], "traits": ["t"],
                          "source_url": "https://e.com"} for i in range(5)],
         "personas": [{"name": f"p{i}", "concerns": ["c"]} for i in range(4)]}
_d9 = autogen.build_draft(_RES9, "X", per_scene=50)
assert _d9["per_scene"] == 50 and sum(_d9["quota"].values()) == 200, _d9["quota"]
assert _d9["quota_capped"] is None
_d9c = autogen.build_draft(dict(_RES9, tracks=_RES9["tracks"] + [{"name": "场景4"}]),
                           "X", per_scene=50)
assert _d9c["quota_capped"] == {"want": 250, "actual": 200, "limit": 200}, _d9c["quota_capped"]
# 不给 per_scene 时行为一字不变（向后兼容）
assert autogen.build_draft(_RES9, "X", n_questions=20)["per_scene"] is None

print("per-scene quota v3.9 OK")

# ── 9) 客群归一与兜底推断（v3.9）：判错客群 = 整套题面口吻跑偏 ──
for raw, want in [("toB", "toB"), ("TOC", "toC"), ("B2C", "toC"), ("b2b", "toB"),
                  (" B2B2C ", "B2B2C"), ("企业", "toB"), ("消费者", "toC")]:
    assert autogen._norm_audience(raw, []) == want, (raw, autogen._norm_audience(raw, []))
assert autogen._norm_audience("瞎写", []) == "unknown"
# 模型漏了 audience 时，从场景文案反推（实测快修侠真跑漏过这个字段）
_TB = [{"name": "家居电商售后选型", "scene": "家具电商卖家需寻找能覆盖全国的安装服务商进行合作"},
       {"name": "家居物流配送外包", "scene": "家居品牌商需要解决大件商品的干线运输"}]
_TC = [{"name": "家庭家具安装求助", "scene": "网购家具到货，个人用户急需寻找附近师傅上门安装"},
       {"name": "家电维修清洗", "scene": "家里空调洗衣机故障，自己找不到靠谱的人"}]
assert autogen._norm_audience("", _TB) == "toB", autogen._norm_audience("", _TB)
assert autogen._norm_audience("", _TC) == "toC", autogen._norm_audience("", _TC)
assert autogen._norm_audience("", _TB + _TC) == "B2B2C", autogen._norm_audience("", _TB + _TC)
assert autogen._norm_audience("", []) == "unknown"

# ── 10) 场景配额：每场景 N 题，且不得生成会被自己闸门拒掉的配额 ──
for ns in range(1, 9):
    q = autogen.quota_from_scenes(ns, 50)
    assert sum(q.values()) <= autogen.MAX_QUESTIONS, (ns, q, sum(q.values()))
    assert all(q[t] >= autogen.TIER_FLOORS[t] for t in q), (ns, q)
    # 未触顶时每场景题数应准确
    l13 = q["L1"] + q["L2"] + q["L3"]
    if sum(q.values()) < autogen.MAX_QUESTIONS - 5:
        assert abs(l13 / ns - 50) < 2, (ns, l13 / ns)
autogen.apply_ops({"brand": "X", "quota": {}},
                  [{"op": "set_quota", "quota": autogen.quota_from_scenes(4, 50)}])

print("audience + scene quota v3.9 OK")
