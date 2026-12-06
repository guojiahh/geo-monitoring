#!/usr/bin/env python3
"""多主体出题（v6.1）的形态闸。零网络，ask 注入。

要守的事实：题库从品牌自身的词往外扩，会天然落在这个品牌的生态位里——
品牌做得越大，这个偏差越大（快修侠在自己词包里 13/14 场景第一就有这一份）。
多主体轮转是为了把「问什么」的话语权从单一品牌手里分出去，
所以断言全部对着「视角真的分散了」和「公平性没被视角带偏」。
"""
import collections
import random
import threading
import time
import zlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from geo import autogen  # noqa: E402

RESEARCH = {
    "summary": "家居安装维修平台", "audience": "toC",
    "competitors": [
        {"name": "墨斗到家", "reason": "全国安装网络", "traits": ["覆盖广"], "source_url": "http://a"},
        {"name": "喜鹊家庭维修", "reason": "家电维修起家", "traits": ["家电强"], "source_url": "http://b"},
        {"name": "巧工007", "reason": "师傅接单", "traits": ["师傅多"], "source_url": "http://c"},
        {"name": "万事小哥", "reason": "同城维修", "traits": ["同城快"], "source_url": "http://d"},
    ],
    "personas": [{"name": "租房用户", "concerns": ["便宜", "快"]},
                 {"name": "新房业主", "concerns": ["安装质量"]},
                 {"name": "小家电用户", "concerns": ["上门费"]},
                 {"name": "商家", "concerns": ["批量"]}],
    "tracks": [{"name": "安装"}, {"name": "维修"}],
}
BRAND = "快修侠"
ALL_NAMES = [BRAND] + [c["name"] for c in RESEARCH["competitors"]]
QUOTA = {"L1": 4, "L2": 8, "L3": 6, "L4": 4}
TOPIC = ["洗衣机进水管漏了", "衣柜门合页松了", "吊灯装不上去", "马桶一直流水", "热水器打不着火",
         "窗帘轨道掉下来", "地板起翘", "燃气灶点火没反应", "智能锁没电了", "跑步机异响",
         "浴霸不转了", "瓷砖空鼓", "净水器滤芯换不动", "下水道返味", "书桌散件不会拼",
         "空调不制冷", "油烟机吸力变小", "晾衣杆升降卡住", "儿童床护栏歪了", "电视挂架要打孔"]
ASK = ["找谁上门比较稳妥", "怎么判断报价合不合理", "有没有靠谱的解决办法", "该找什么样的师傅",
       "自己弄还是请人划算", "要注意哪些坑", "一般多久能搞定", "验收时看什么"]


def _run(n_vantages, seed=7):
    """跑一遍生成，返回 (题库, 每次调用的视角名列表)。"""
    random.seed(seed)
    calls, used = [], set()
    lock = threading.Lock()   # 出题已并发，夹具里的共享状态必须自己加锁

    def ask(prompt, want_list=False, use_search=False, chain=None, log=print):
        m = re.search(r"只生成 (L\d) 层的 (\d+) 道", prompt)
        tier, n = m.group(1), int(m.group(2))
        sm = re.search(r"【出题视角：([^】]+)】", prompt)
        with lock:
            calls.append((tier, sm.group(1) if sm else None))
        out = []
        for _ in range(n):
            if tier == "L4":
                with lock:
                    text = "{}这个平台口碑到底怎么样，{}，有用过的说说吗".format(
                        BRAND, random.choice(ASK))
            else:
                with lock:
                    while True:
                        k = (random.choice(TOPIC), random.choice(ASK))
                        if k not in used:
                            used.add(k)
                            break
                text = "家里{}，{}？想听听真实经验，别只给广告".format(*k)
            out.append({"text": text, "tier": tier,
                        "kind": "brand" if tier == "L4" else "category",
                        "persona": "租房用户",
                        "intent": "品牌口碑求证" if tier == "L4" else "推荐",
                        "track": "安装", "source_concern": "便宜"})
        return out

    kw = {} if n_vantages is None else {"n_vantages": n_vantages}
    _res, qs, _plog = autogen.generate(
        BRAND, research=eval(repr(RESEARCH)), quota=QUOTA, aliases=["wanshifu"],
        ask=ask, log=lambda *a: None, **kw)
    return qs, calls


def test_zero_vantages_falls_back_to_single():
    """显式传 0 = 回到只从品牌视角扩题的老口径，一次视角调用都不发。"""
    qs, calls = _run(0)
    assert len(qs) == sum(QUOTA.values())
    assert all(v is None for _t, v in calls), "默认路径不该带视角提示"
    assert {q.get("origin_subject") for q in qs} == {BRAND}


def test_multi_vantage_is_the_default():
    """v6.2 起多主体出题是默认口径——不传 n_vantages 也要轮转。

    默认值改动会让新旧两轮不可直接差分，所以这条断言同时是一道提醒：
    改 DEFAULT_VANTAGES 必然导致历史复测口径断裂。
    """
    assert autogen.DEFAULT_VANTAGES >= 2
    qs, calls = _run(None)
    assert any(subj for _t, subj in calls), "默认没有启用多主体出题"
    origins = {q.get("origin_subject") for q in qs}
    assert len(origins) >= 2, "默认口径下题库仍然只有一个视角：{}".format(origins)


def test_vantages_actually_rotate():
    """L1–L3 每一层都要按主体分开调用——分块调用才真的换角度。"""
    qs, calls = _run(3)
    per_tier = collections.defaultdict(set)
    for tier, subj in calls:
        if subj:
            per_tier[tier].add(subj)
    for tier in ("L1", "L2", "L3"):
        assert len(per_tier[tier]) >= 4, "{} 层只用了 {} 个视角".format(tier, len(per_tier[tier]))
    origins = collections.Counter(q.get("origin_subject") for q in qs)
    assert len(origins) >= 3, "入选题只来自 {} 个视角".format(len(origins))


def test_l4_never_rotates():
    """L4 是点名层，只能从品牌视角出——让竞品视角写点名题就跑题了。"""
    _qs, calls = _run(3)
    assert all(subj is None for tier, subj in calls if tier == "L4")


def test_no_single_vantage_dominates():
    """视角配额闸：任何一个视角不许淹掉其余的，否则多主体只是换个人单视角。"""
    qs, _calls = _run(4)
    l13 = [q for q in qs if q.get("tier") != "L4"]
    origins = collections.Counter(q.get("origin_subject") for q in l13)
    assert origins, "L1–L3 一道题都没有"
    top_share = max(origins.values()) / len(l13)
    assert top_share <= 0.65, "单一视角占了 {:.0%} 的自然语境题".format(top_share)


def test_fairness_gate_still_holds_under_vantages():
    """公平性不因视角而松：L1–L3 题面仍然零品牌词（含竞品名）。

    这条最要紧——竞品视角最容易诱导模型把竞品名写进题面，
    那样出来的题等于给对手送分，比原来的偏差更糟。
    """
    qs, _calls = _run(4)
    for q in qs:
        if q.get("tier") == "L4":
            continue
        for name in ALL_NAMES:
            assert name not in q["text"], "{} 层题面出现品牌词 {}：{}".format(
                q["tier"], name, q["text"])


def test_quota_and_ids_intact():
    """视角不影响分层配额与 id 规范。"""
    qs, _calls = _run(4)
    assert collections.Counter(q["tier"] for q in qs) == collections.Counter(QUOTA)
    assert [q["id"] for q in qs] == ["q{:03d}".format(i) for i in range(1, len(qs) + 1)]


def _gen_with(ask, **kw):
    """用给定的 ask 跑一遍 generate，返回题库。"""
    return autogen.generate(BRAND, research=eval(repr(RESEARCH)), quota=QUOTA,
                            aliases=["wanshifu"], ask=ask, log=lambda *a: None, **kw)[1]


def _stub(delay=0.0, fail_on=None, seen=None):
    """可控的假 ask：每次调用睡 delay 秒；视角名命中 fail_on 就抛。

    题面只由 (层, 视角, 序号) 决定，**不依赖全局计数器**——用计数器的话文本会
    随执行顺序变化，那测出来的是夹具的不确定性，不是管线的。
    """
    lock = threading.Lock()

    def ask(prompt, want_list=False, use_search=False, chain=None, log=print):
        m = re.search(r"只生成 (L\d) 层的 (\d+) 道", prompt)
        tier, n = m.group(1), int(m.group(2))
        sm = re.search(r"【出题视角：([^】]+)】", prompt)
        subj = sm.group(1) if sm else None
        if seen is not None:
            with lock:
                seen.append(subj)
        if fail_on and subj == fail_on:
            raise RuntimeError("模拟这一路挂了")
        if delay:
            time.sleep(delay)
        def _text(i):
            # 题面由 (层, 视角, 序号) 的稳定哈希派生：句子主体三处都在变，
            # 既躲开近重复闸，又与执行顺序无关。用 crc32 不用 hash()——
            # 后者带随机盐，跨进程不稳定，测「确定性」的测试自己就先不确定了。
            # 补量轮必须换一批新题面：不带轮次进哈希的话，补出来的和第一轮一字不差，
            # 全被查重闸砍掉，配额永远补不齐（实测卡在 L3 差 1 道）。
            rnd = "topup" if "补量轮" in prompt else "first"
            k = zlib.crc32("{}|{}|{}|{}".format(rnd, tier, subj, i).encode())
            a, b, c = k % 20, (k // 20) % 8, (k // 160) % 20
            if tier == "L4":   # 点名层必须写出品牌名，否则校验器判整包不合格
                return "{}这个平台{}？我家{}".format(BRAND, ASK[b], TOPIC[a])
            return "家里{}，{}？另外{}也想一起处理，别只给广告".format(
                TOPIC[a], ASK[b], TOPIC[c])

        return [{"text": _text(i), "tier": tier,
                 "kind": "brand" if tier == "L4" else "category",
                 "persona": "租房用户",
                 "intent": "品牌口碑求证" if tier == "L4" else "推荐",
                 "track": "安装", "source_concern": "便宜"} for i in range(n)]
    return ask


def test_generation_actually_runs_in_parallel():
    """出题必须并发。串行 16 次大输出调用实测 14~23 分钟，占一轮墙钟七成。

    每路固定睡 0.25 秒：串行至少 16×0.25=4 秒，并发 8 路应在 1 秒上下。
    """
    t0 = time.time()
    _gen_with(_stub(delay=0.25), n_vantages=4, qgen_workers=8)
    took = time.time() - t0
    assert took < 2.5, "出题没并发：{:.1f}s（串行基线约 4s+）".format(took)


def test_result_order_is_deterministic_under_concurrency():
    """题目顺序必须按任务原序，不能按完成顺序——否则同样的输入出不同的题库。"""
    import random as _r
    outs = []
    for _ in range(3):
        # 每路睡的时间随机，逼出不同的完成顺序
        lock = threading.Lock()
        def ask(prompt, want_list=False, use_search=False, chain=None, log=print,
                _base=_stub()):
            with lock:
                d = _r.uniform(0, 0.05)
            time.sleep(d)
            return _base(prompt, want_list, use_search, chain, log)
        outs.append([q["text"] for q in _gen_with(ask, n_vantages=4, qgen_workers=8)])
    assert outs[0] == outs[1] == outs[2], "并发下题目顺序不稳定"


def test_one_failed_vantage_does_not_kill_the_batch():
    """单路挂掉只丢它自己，其余照常——降级链已在内部兜过一层，这是第二道网。"""
    qs = _gen_with(_stub(fail_on="墨斗到家"), n_vantages=4, qgen_workers=8)
    assert qs, "一路失败就整单报废了"
    assert "墨斗到家" not in {q.get("origin_subject") for q in qs}


def test_total_outage_still_raises():
    """全批失败必须抛——那是服务真的不可用，静默继续会产出半个题库。"""
    def dead(prompt, want_list=False, use_search=False, chain=None, log=print):
        raise RuntimeError("服务不可用")
    try:
        _gen_with(dead, n_vantages=4)
    except RuntimeError:
        return
    raise AssertionError("全批失败却没抛异常")


if __name__ == "__main__":
    ok = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            ok += 1
            print("  ok  {}".format(name))
    print("{} passed".format(ok))
