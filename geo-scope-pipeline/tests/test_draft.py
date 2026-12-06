#!/usr/bin/env python3
"""v3.3 人工确认草稿：research_only / build_draft / apply_ops（唯一写入门）/
generate(draft=…)。全部注入 ask，零网络。

守的三条线：
① 机器闸——source_url 为空的竞品 keep=False（「无影」幻觉堵漏点），但不删条目；
② 唯一写入门——所有改动经 apply_ops，每条留痕，未知 op/字段/对象一律抛错不静默；
③ 确认后出题只吃 keep=true 的竞品（人工划掉的幻觉竞品不得偷偷回到题面/黑名单）。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo import autogen, research as research_mod  # noqa: E402

# ───────────────────────────── 0) 调研提示词硬要求（防回退）
P = autogen._RESEARCH_PROMPT
assert "source_url" in P and "严禁编造" in P and '""' in P, "调研提示词丢了 source_url 硬要求"

# ───────────────────────────── 1) research_only：联网 + 守卫 + 下限闸
RAW = {
    "brand": "某酒", "brand_traits": ["轻醺系列"], "summary": "预调鸡尾酒品类",
    "competitors": [
        # 空 aliases/traits 触发守卫补齐；source_url 真
        {"name": "冰锐饮", "aliases": [], "reason": "", "traits": [],
         "source_url": "https://bingrui.example/"},
        # 前后空格要被 strip
        {"name": "火车头", "aliases": ["火车头苏打酒"], "traits": ["苏打酒"],
         "source_url": "  https://www.dongliforce.example/  "},
        {"name": "海风和乐", "aliases": ["和乐"], "traits": ["日系"]},   # 缺字段
        {"name": "一刻钟", "aliases": ["一刻钟"], "traits": ["糖分低"],
         "source_url": ""},                                                  # 明确留空
        {"name": "无影", "aliases": ["无影酒"], "traits": ["查无此牌"],
         "source_url": ""},                                                  # 幻觉竞品
    ],
    "personas": [
        {"name": "居家轻醺青年", "description": "x", "concerns": []},          # 触发守卫
        {"name": "聚会组织者", "description": "y", "concerns": ["怕太烈", "价格"]},
        {"name": "送礼选购者", "description": "z", "concerns": ["口味不踩雷"]},
        {"name": "健身减脂党", "description": "w", "concerns": ["热量"]},
        {"name": "夜宵搭子", "description": "v", "concerns": ["配餐"]},
    ],
}

seen = {"search": [], "prompts": []}


def fake_research_ask(prompt, want_list=False, use_search=False):
    seen["search"].append(use_search)
    seen["prompts"].append(prompt)
    import copy as _c
    return _c.deepcopy(RAW)


research = autogen.research_only("某酒", industry="预调鸡尾酒", aliases=["KOO"],
                                 competitors_hint="火车头", ask=fake_research_ask,
                                 log=lambda m: None)
assert seen["search"] == [True], "调研必须联网"
assert "KOO" in seen["prompts"][0] and "火车头" in seen["prompts"][0], "别名/竞品提示未进提示词"
assert research["competitors"][0]["aliases"] == ["冰锐饮"], "aliases 守卫失效"
assert research["competitors"][0]["traits"], "traits 守卫失效"
assert research["personas"][0]["concerns"], "concerns 守卫失效"
assert research["competitors"][1]["source_url"] == "https://www.dongliforce.example/", "URL 未 strip"
assert research["competitors"][2]["source_url"] == "", "缺 source_url 应补空串"

# 下限闸：竞品不足直接抛（宁可报错不可硬跑）
try:
    autogen.research_only("小众牌", ask=lambda p, want_list=False, use_search=False: {
        "competitors": [{"name": "A"}], "personas": RAW["personas"]}, log=lambda m: None)
    raise AssertionError("竞品不足应抛 RuntimeError")
except RuntimeError as e:
    assert "≥4" in str(e)

# ───────────────────────────── 2) build_draft：机器闸 + 配比 + 归一化
draft = autogen.build_draft(research, "某酒", industry="预调鸡尾酒",
                            aliases=["KOO", "某酒", " ", "KOO"], n_questions=20,
                            platforms="wildcard")
assert draft["aliases"] == ["KOO"], "别名去重/去品牌本名/去空失效"
# 档位契约（v4.1 后）：autogen 只原样透传，合法性由 server 的 _TIERS 统一裁决。
# 之前 autogen 也复制一份 full/default 清单，新增 stable 档时被它静默吞成 default。
assert draft["platforms"] == "wildcard", "build_draft 应原样透传档位名，不自行归一化"
assert draft["industry"] == "预调鸡尾酒" and draft["edits"] == []
keep_map = {c["name"]: c["keep"] for c in draft["competitors"]}
assert keep_map == {"冰锐饮": True, "火车头": True, "海风和乐": False,
                    "一刻钟": False, "无影": False}, keep_map
assert len(draft["competitors"]) == 5, "无源竞品必须保留在草稿里供一键恢复，不能删"
assert all(c["origin"] == "llm" for c in draft["competitors"])
assert all(set(c) >= {"name", "aliases", "reason", "traits", "source_url", "keep", "origin"}
           for c in draft["competitors"]), "竞品字段不齐"
assert [p["name"] for p in draft["personas"]][:2] == ["居家轻醺青年", "聚会组织者"]

# 配比算术：默认 15/35/30/20，L4 吃余数，总和恒等于题量（8~100 全区间）
assert draft["quota"] == {"L1": 3, "L2": 7, "L3": 6, "L4": 4}, draft["quota"]
# 区间从常量取，别写死——N_QUESTIONS_RANGE 从 100 调到 200 时，写死的断言会谎报
_LO, _HI = autogen.N_QUESTIONS_RANGE
for n in range(_LO, _HI + 1):
    q = autogen.default_quota(n)
    assert sum(q.values()) == n, (n, q)
    assert all(q[t] >= autogen.TIER_FLOORS[t] for t in q), (n, q)
assert autogen.default_quota(_LO - 5) == autogen.default_quota(_LO), "题量下限未夹紧"
assert sum(autogen.default_quota(_HI * 9).values()) == _HI, "题量上限未夹紧"
# 显式覆盖：比例可换、整份 quota 可直接指定
assert autogen.default_quota(20, {"L1": 0.25, "L2": 0.25, "L3": 0.25}) == \
    {"L1": 5, "L2": 5, "L3": 5, "L4": 5}
assert autogen.build_draft(research, "某酒", quota={"L1": 1, "L2": 2, "L3": 2, "L4": 1},
                           platforms="full")["quota"] == {"L1": 1, "L2": 2, "L3": 2, "L4": 1}
assert autogen.build_draft(research, "某酒", platforms="full")["platforms"] == "full"

# ───────────────────────────── 3) apply_ops：八个 op 全覆盖 + 留痕
d1, n = autogen.apply_ops(draft, [
    {"op": "set_competitor_keep", "name": "海风和乐", "keep": True},
    {"op": "set_competitor_keep", "name": "冰锐饮", "keep": False},
    {"op": "edit_competitor", "name": "一刻钟",
     "fields": {"source_url": "https://www.shidianyike.example/", "reason": "低糖气泡酒"}},
    {"op": "edit_competitor", "name": "火车头",
     "fields": {"name": "火车头（台湾）", "aliases": ["火车头", "火头"], "source_url": ""}},
    {"op": "add_competitor", "competitor": {
        "name": "雪狐霜结", "aliases": ["霜结"], "reason": "日系罐装",
        "source_url": "https://www.kirin.example/", "origin": "llm"}},
    {"op": "add_competitor", "competitor": {
        "name": "海风-196", "aliases": ["196"], "reason": "人工补",
        "source_url": "https://www.suntory.example/"}},
    {"op": "set_quota", "quota": {"L1": 2, "L2": 4, "L3": 4, "L4": 2}},
    {"op": "set_aliases", "aliases": ["KOO", "koo某酒", "某酒", ""]},
    {"op": "set_industry", "industry": "预调鸡尾酒/低度酒"},
    {"op": "edit_persona", "name": "居家轻醺青年",
     "fields": {"description": "独居上班族", "concerns": ["怕上头", "价格"]}},
    {"op": "remove_persona", "name": "健身减脂党"},
])
assert n == 11 and len(d1["edits"]) == 11, (n, len(d1["edits"]))
assert all(set(e) == {"ts", "action", "detail"} and e["ts"] > 0 for e in d1["edits"])
assert d1["edits"][0]["action"] == "set_competitor_keep"
assert draft["edits"] == [] and len(draft["competitors"]) == 5, "apply_ops 污染了入参（应深拷贝）"

by = {c["name"]: c for c in d1["competitors"]}
assert by["海风和乐"]["keep"] is True, "一键恢复无源竞品失效"
assert by["冰锐饮"]["keep"] is False
assert by["一刻钟"]["keep"] is True, "人工补源应自动恢复 keep"
assert by["火车头（台湾）"]["keep"] is False, "清空来源必须掉出名单（机器闸联动）"
assert by["火车头（台湾）"]["aliases"] == ["火车头", "火头"]
assert by["雪狐霜结"]["origin"] == "human", "add_competitor 的 origin 必须强制 human（调用方声明 llm 也不认）"
assert by["雪狐霜结"]["keep"] is True and by["雪狐霜结"]["traits"], "人工新增竞品应参与且字段齐"
assert by["无影"]["keep"] is False, "没碰的幻觉竞品不该被顺手改动"
assert d1["quota"] == {"L1": 2, "L2": 4, "L3": 4, "L4": 2}
assert d1["aliases"] == ["KOO", "koo某酒"], d1["aliases"]
assert d1["industry"] == "预调鸡尾酒/低度酒"
assert d1["personas"][0]["concerns"] == ["怕上头", "价格"]
assert [p["name"] for p in d1["personas"]] == ["居家轻醺青年", "聚会组织者", "送礼选购者", "夜宵搭子"]

# 空 ops 合法且不留痕
assert autogen.apply_ops(d1, [])[1] == 0


def must_raise(ops, why, base=None):
    try:
        autogen.apply_ops(base if base is not None else d1, ops)
    except ValueError:
        return
    raise AssertionError(why)


must_raise([{"op": "set_competitor_keeep", "name": "无影", "keep": True}], "未知 op 必须抛错")
must_raise([{"op": "", "name": "x"}], "空 op 必须抛错")
must_raise(["set_quota"], "非对象 op 必须抛错")
must_raise([{"op": "set_competitor_keep", "name": "不存在的牌", "keep": True}], "未知竞品必须抛错")
must_raise([{"op": "set_competitor_keep", "name": "无影"}], "缺 keep 必须抛错")
must_raise([{"op": "edit_competitor", "name": "无影", "fields": {"keep": True}}],
           "edit_competitor 不认识的字段必须抛错（改 keep 得走 set_competitor_keep）")
must_raise([{"op": "edit_competitor", "name": "无影", "fields": {}}], "空 fields 必须抛错")
must_raise([{"op": "edit_competitor", "name": "无影", "fields": {"name": "雪狐霜结"}}],
           "改名撞名必须抛错")
must_raise([{"op": "edit_competitor", "name": "无影", "fields": {"aliases": "字符串"}}],
           "aliases 非数组必须抛错")
must_raise([{"op": "add_competitor", "competitor": {"name": "雪狐霜结"}}], "重名新增必须抛错")
must_raise([{"op": "add_competitor", "competitor": {"name": "  "}}], "空名新增必须抛错")
must_raise([{"op": "add_competitor", "name": "x"}], "缺 competitor 必须抛错")
must_raise([{"op": "set_quota", "quota": {"L5": 3}}], "未知层必须抛错")
must_raise([{"op": "set_quota", "quota": {"L1": "三"}}], "非整数配额必须抛错")
must_raise([{"op": "set_quota", "quota": {"L1": 0, "L2": 0, "L3": 0, "L4": 0}}], "全零配额必须抛错")
must_raise([{"op": "set_quota", "quota": {"L1": 100, "L2": 100, "L3": 100, "L4": 100}}],
           "超上限配额必须抛错")
must_raise([{"op": "set_aliases", "aliases": "KOO"}], "aliases 非数组必须抛错")
must_raise([{"op": "set_industry"}], "缺 industry 必须抛错")
must_raise([{"op": "edit_persona", "name": "没这人", "fields": {"description": "x"}}],
           "未知画像必须抛错")
must_raise([{"op": "edit_persona", "name": "聚会组织者", "fields": {"name": "改名"}}],
           "edit_persona 不认识的字段必须抛错")
must_raise([{"op": "edit_persona", "name": "聚会组织者", "fields": {"concerns": []}}],
           "concerns 清空必须抛错")
must_raise([{"op": "remove_persona", "name": "送礼选购者"}], "画像掉到 4 个以下必须抛错")
must_raise([{"op": "remove_persona", "name": "没这人"}], "删未知画像必须抛错", base=draft)

# 原子性：坏 op 之前的好 op 也不得落地
before = [c["keep"] for c in d1["competitors"]]
try:
    autogen.apply_ops(d1, [{"op": "set_competitor_keep", "name": "无影", "keep": True},
                           {"op": "no_such_op"}])
except ValueError:
    pass
assert [c["keep"] for c in d1["competitors"]] == before, "报错后入参被改了半截"

# ───────────────────────────── 4) generate(draft=…)：只吃 keep=true 的竞品
_TEXTS = {  # 每层 配额+2 道，题面互不近重复（否则查重闸会正当防卫）
    "L1": ["下班回家想放松一下又不想喝醉，有什么轻松的选择", "一个人住周五晚上想小小庆祝下怎么安排",
           "追剧的时候想配点有仪式感的饮品有推荐吗", "夏天晚上阳台乘凉喝点什么舒服"],
    "L2": ["低度果味酒哪个牌子口感好一点", "果味鸡尾酒罐装的有什么值得买", "适合女生喝的酒饮有哪些",
           "便利店能买到的罐装酒哪种好喝", "聚会带什么低度酒不容易出错", "甜度低一点的罐装酒有推荐吗"],
    "L3": ["酒量很差喝一点就脸红，聚会想参与举杯选什么合适", "怕第二天上班头疼，晚上想喝点轻的有什么选",
           "减肥期间想喝酒又怕热量高，有低卡的选择吗", "家里长辈不让喝烈酒，节日餐桌上想喝点带气氛的",
           "第一次买酒送闺蜜，不知道口味怎么选不踩雷", "露营想带酒但不能带玻璃瓶，有什么方便的"],
    "L4": ["某酒的轻醺系列喝起来怎么样，值得回购吗", "某酒和雪狐霜结比哪个更好喝",
           "某酒劲爽是不是真的容易上头", "第一次买某酒选什么口味比较稳"],
}
QUOTA = {"L1": 2, "L2": 4, "L3": 4, "L4": 2}
qcalls = {"n": 0, "search": []}


def fake_ask(prompt, want_list=False, use_search=False):
    qcalls["n"] += 1
    qcalls["search"].append(use_search)
    if not want_list:
        raise AssertionError("给了 draft 就不该再调研")
    tier = next(t for t in ("L1", "L2", "L3", "L4") if f"只生成 {t} 层" in prompt)
    out = []
    for k in range(QUOTA[tier] + 2):
        q = {"id": f"c{k}", "tier": tier, "text": _TEXTS[tier][k],
             "kind": "brand" if tier == "L4" else "category",
             "persona": "聚会组织者", "intent": "品牌口碑求证" if tier == "L4" else "选购推荐"}
        if tier == "L3":
            q["source_concern"] = "怕太烈"
        out.append(q)
    return out


res2, questions, plog = autogen.generate("某酒", draft=d1, ask=fake_ask, log=lambda m: None)

names = [c["name"] for c in res2["competitors"]]
assert set(names) == {"海风和乐", "一刻钟", "雪狐霜结", "海风-196"}, names
assert "无影" not in names and "冰锐饮" not in names and "火车头（台湾）" not in names, \
    "keep=false 的竞品泄漏进了确认后的调研包"
assert res2["confirmed"] is True and res2["summary"] == research["summary"]
assert res2["brand_traits"] == ["轻醺系列"], "brand_traits 未透传（卖点词黑名单会漏）"
assert qcalls["n"] >= 4 and not any(qcalls["search"]), "出题不该联网、且应按层分块生成"

from collections import Counter  # noqa: E402
assert dict(Counter(q["tier"] for q in questions)) == QUOTA, Counter(
    q["tier"] for q in questions)
assert questions[0]["id"] == "q001" and len(plog) > 0
# 确认后的调研包必须仍能过装载器契约（server 会把它落成 research.json 喂管线）
import json, os, tempfile  # noqa: E402
with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
    json.dump(res2, f, ensure_ascii=False)
research_mod.load_research(f.name)
os.unlink(f.name)

# quota 显式参数优先于草稿；不传 draft 时行为不变（调研照跑）
seen["search"].clear()
res3, q3, _ = autogen.generate(
    "某酒", industry="预调鸡尾酒",
    ask=lambda p, want_list=False, use_search=False: (
        fake_ask(p, want_list, use_search) if want_list else fake_research_ask(p)),
    quota=QUOTA, log=lambda m: None)
# 纯自动路径也有出处闸，但「剔完不够 MIN_COMPETITORS 就保留」——本夹具 5 家里 2 家
# 无来源，剔完只剩 3 < 4，故整体保留（并在日志披露）。
assert len(res3["competitors"]) == 5, "剔完不够下限时应保留全部并披露"

# 正例：6 家里 2 家无来源 → 剔完仍有 4 家 → 必须真剔（「无影」幻觉在纯自动路径的堵漏点）
_R6 = {k: v for k, v in RAW.items() if k != "competitors"}
_R6["competitors"] = [
    {"name": f"真竞品{i}", "aliases": [f"真竞品{i}"], "traits": [f"卖点{i}"],
     "source_url": f"https://real{i}.example/"} for i in range(4)
] + [{"name": "无影", "aliases": ["无影"], "traits": ["国潮"], "source_url": ""},
     {"name": "凭空来", "aliases": ["凭空来"], "traits": ["新锐"], "source_url": ""}]
_logs = []
res6, _q6, _p6 = autogen.generate(
    "某酒", industry="预调鸡尾酒", quota=QUOTA, log=_logs.append,
    ask=lambda p, want_list=False, use_search=False: (
        fake_ask(p, want_list, use_search) if want_list else dict(_R6)))
_names = [c["name"] for c in res6["competitors"]]
assert len(_names) == 4 and "无影" not in _names and "凭空来" not in _names, _names
assert any("出处闸" in str(m) and "无影" in str(m) for m in _logs), "剔除未留痕"
assert dict(Counter(q["tier"] for q in q3)) == QUOTA

# 草稿里 keep=true 不足 4 家 → 抛错而不是硬跑
thin, _ = autogen.apply_ops(d1, [{"op": "set_competitor_keep", "name": "雪狐霜结", "keep": False}])
try:
    autogen.generate("某酒", draft=thin, ask=fake_ask, log=lambda m: None)
    raise AssertionError("keep 不足 4 家应抛 RuntimeError")
except RuntimeError as e:
    assert "≥4" in str(e), e

print("draft/apply_ops v3.3 OK")

# ───────────────────────────── 9) 场景轴字段贯通（v3.9/v4.0）
# 这类「白名单式重建 + 新增字段」组合已经漏过两次：先是 competitors[].track 被
# server 的 _normalize_draft 吞掉，再是 tracks[].scene/keyword 与 audience 被吞。
# 契约测试钉死：新增字段必须端到端活着。
_R_SCENE = {
    "brand": "甲", "brand_traits": ["卖点"], "audience": "toC",
    "tracks": [{"name": "场景甲", "keyword": "关键词甲", "scene": "情境全文甲", "desc": "d1"},
               {"name": "场景乙", "keyword": "关键词乙", "scene": "情境全文乙", "desc": "d2"}],
    "competitors": [{"name": f"竞{i}", "aliases": [f"竞{i}"], "traits": ["t"],
                     "source_url": "https://e.example/", "track": "场景甲"} for i in range(4)],
    "personas": [{"name": f"画像{i}", "concerns": ["c"]} for i in range(4)],
}
_ds = autogen.build_draft(_R_SCENE, "甲", n_questions=50)
assert _ds["audience"] == "toC", "audience 没进草稿"
assert [t.get("scene") for t in _ds["tracks"]] == ["情境全文甲", "情境全文乙"], "tracks.scene 丢了"
assert [t.get("keyword") for t in _ds["tracks"]] == ["关键词甲", "关键词乙"], "tracks.keyword 丢了"
assert all(c.get("track") == "场景甲" for c in _ds["competitors"]), "competitors.track 丢了"

# 场景归属可改，且写错场景名必须报错（静默吞掉会让该竞品从所有场景榜消失）
_ds2, _ = autogen.apply_ops(_ds, [{"op": "edit_competitor", "name": "竞0",
                                   "fields": {"track": "场景乙"}}])
assert {c["name"]: c["track"] for c in _ds2["competitors"]}["竞0"] == "场景乙"
must_raise([{"op": "edit_competitor", "name": "竞0", "fields": {"track": "查无此场景"}}],
           "未知场景名必须报错", base=_ds)

# 确认后出题拿得到 audience 与场景情境（丢了的话题面会写成通稿口吻）
_rs = autogen.research_from_draft(_ds, "甲")
assert _rs.get("audience") == "toC" and _rs["tracks"][0]["scene"] == "情境全文甲", \
    "research_from_draft 没把场景信息带回去"
_note = autogen._axis_note(None, _ds["track_mix"], _rs, 40)
assert "情境全文甲" in _note and "面向个人消费者" in _note, "出题提示词没吃到情境与客群"

# ── 平台档位不得写死：未知档位要原样透传，不能被吞成 default ──
assert autogen.build_draft(research, "某酒", platforms="stable")["platforms"] == "stable", \
    "build_draft 把未知档位吞成 default 了（stable 档踩过这个坑）"
assert autogen.build_draft(research, "某酒", platforms="")["platforms"] == "default"

# 客户指定关键词时，场景名必须逐字等于关键词——「专有名词→泛化说法」这种
# 润色会改掉用户自己的叫法。改名还要连带重映射竞品的 track 引用。
_polished = {
    "brand": "某酒", "brand_traits": ["a", "b", "c", "d"], "summary": "x",
    "audience": "toB",
    "tracks": [{"name": "智能助理引入", "keyword": "智能助理", "scene": "s1", "desc": "d"},
               {"name": "定制化方案交付", "keyword": "驻场工程师", "scene": "s2", "desc": "d"}],
    "competitors": [{"name": f"竞{i}", "aliases": [f"竞{i}a", f"竞{i}b", f"竞{i}c"],
                     "reason": "r", "traits": ["t1", "t2", "t3"],
                     "source_url": "https://x.com", "track": "定制化方案交付"}
                    for i in range(4)],
    "personas": [{"name": f"p{i}", "description": "d", "concerns": ["c1", "c2", "c3", "c4"]}
                 for i in range(5)],
}
_seen = autogen.research_only(
    "某酒", keywords=["智能助理", "驻场工程师"],
    ask=lambda *a, **k: json.loads(json.dumps(_polished)), log=lambda *a: None)
assert [t["name"] for t in _seen["tracks"]] == ["智能助理", "驻场工程师"], \
    f"场景名没钉死成客户关键词: {[t['name'] for t in _seen['tracks']]}"
assert all(c["track"] == "驻场工程师" for c in _seen["competitors"]), \
    "场景改名后竞品 track 引用没跟着重映射，by_scene 分桶会对不上"
