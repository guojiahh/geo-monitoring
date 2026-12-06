#!/usr/bin/env python3
"""v3.6 对话改草稿：自然语言 → 封闭动作集提议。零网络（注入 ask）。

守的线：助手只提议不落盘；输出空间是封闭 op 集合，编不出的 op 会被 apply_ops
挡回（这正是「给 AI 的写权限做成有限动作集」这条原则的落点）。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo import autogen, intents  # noqa: E402

RES = {"brand": "示例科技", "brand_traits": ["企微机器人"],
       "tracks": [{"name": "私域SCRM", "desc": "企微运营"},
                  {"name": "RPA自动化", "desc": "流程机器人"}],
       "competitors": [
           {"name": "飞刀RPA", "aliases": ["飞刀"], "traits": ["低代码"],
            "source_url": "https://feidao.example/", "track": "RPA自动化"},
           {"name": "某助手", "aliases": ["某伴"], "traits": ["标签"],
            "source_url": "https://zhushou.example/", "track": "私域SCRM"},
           {"name": "凭空捏造科技", "aliases": ["凭空"], "traits": ["查无此牌"],
            "source_url": "", "track": "私域SCRM"},
           {"name": "微尘SCRM", "aliases": ["微尘"], "traits": ["会话存档"],
            "source_url": "https://www.chenfeng.example/", "track": "私域SCRM"},
           {"name": "来去科技", "aliases": ["来去"], "traits": ["IPA"],
            "source_url": "https://laiqu.example/", "track": "RPA自动化"}],
       "personas": [{"name": f"画像{i}", "description": "d", "concerns": ["c1"]}
                    for i in range(4)]}
draft = autogen.build_draft(RES, "示例科技", industry="AI营销", n_questions=50)

seen = {}


def make_ask(payload):
    def _ask(prompt, want_list=False, use_search=False):
        seen["prompt"] = prompt
        seen["search"] = use_search
        return payload
    return _ask


# 1) 提示词必须把可判断的事实喂给助手：出处、参与与否、合法组名
reply, ops, unsure = autogen.chat_to_ops(
    draft, "凭空捏造科技这家我没听说过，去掉",
    ask=make_ask({"reply": "已剔除无出处的「凭空捏造科技」", "unsure": "",
                  "ops": [{"op": "set_competitor_keep", "name": "凭空捏造科技",
                           "keep": False}]}))
P = seen["prompt"]
assert "⚠无（可能是幻觉）" in P, "无出处竞品未被标注，助手无从判断真假"
assert "飞刀RPA" in P and "私域SCRM" in P, "竞品/赛道未进提示词"
assert "、".join(intents.GROUP_NAMES) in P, "合法意图组名未给出，助手会瞎编组名"
assert seen["search"] is False, "改草稿不该联网（要核实真伪是另一个动作）"
assert ops and ops[0]["op"] == "set_competitor_keep"

# 2) 提议不落盘：原草稿一字未动
assert all(c["keep"] for c in draft["competitors"] if c["source_url"]), "原草稿被污染"
before = [c["keep"] for c in draft["competitors"]]
autogen.chat_to_ops(draft, "随便改点什么",
                    ask=make_ask({"reply": "x", "ops": [
                        {"op": "set_competitor_keep", "name": "飞刀RPA", "keep": False}]}))
assert [c["keep"] for c in draft["competitors"]] == before, "chat_to_ops 不得落盘"

# 3) 提议经 apply_ops 才生效，且留痕
d2, n = autogen.apply_ops(draft, ops)
assert n == 1 and {c["name"]: c["keep"] for c in d2["competitors"]}["凭空捏造科技"] is False
assert d2["edits"][-1]["action"] == "set_competitor_keep"

# 4) 封闭动作集：助手编出来的 op / 不存在的对象名，一律被门挡回（整批回滚）
for bad, why in [
        ([{"op": "delete_everything"}], "编造的 op"),
        ([{"op": "set_competitor_keep", "name": "不存在的公司", "keep": False}], "不存在的竞品"),
        ([{"op": "set_track_mix", "mix": {"不存在的赛道": 1}}], "不存在的赛道"),
        ([{"op": "set_intent_mix", "mix": {"瞎编的组": 1}}], "不存在的意图组")]:
    try:
        autogen.apply_ops(draft, bad)
        raise AssertionError(f"{why} 应被挡回")
    except ValueError:
        pass

# 5) 助手拿不准时留空 ops——宁可不改不许瞎改
r2, o2, u2 = autogen.chat_to_ops(
    draft, "微尘是不是假的",
    ask=make_ask({"reply": "微尘SCRM 有官网出处，应属真实厂商，请确认是否仍要剔除",
                  "ops": [], "unsure": "该品牌有出处，剔除需人工拍板"}))
assert o2 == [] and u2, "拿不准时应留空 ops 并说明"

# 6) 异形返回不崩：ops 不是数组 / 顶层不是对象
assert autogen.chat_to_ops(draft, "x", ask=make_ask({"reply": "r", "ops": "nope"}))[1] == []
try:
    autogen.chat_to_ops(draft, "x", ask=make_ask(["不是对象"]))
    raise AssertionError("非对象返回应抛错")
except RuntimeError:
    pass

print("chat→ops v3.6 OK")
