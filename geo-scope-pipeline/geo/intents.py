#!/usr/bin/env python3
"""意图分组：把题库自由文本 intent 机械归并为 5 个决策阶段组。

动机（v2.2）：题库 100 题有 ~89 种自由文本意图，逐意图聚合每格 n=1 无统计意义；
按决策阶段粗分后每组 n 达到两位数，能回答"品牌在哪类意图里缺席"。
规则=有序关键词表，首个命中即归组，机械执行、可复盘（与汰选闸同一风格），
规则原文随 results.json 落盘并印入报告，不做黑箱分类。

L4 点名题不参与意图分组视图（其露出恒真，与自然口径同一理由）。
"""

# 有序规则：(组名, 关键词元组)。对 question["intent"] 做子串匹配，首中即归组。
INTENT_GROUPS = (
    ("口碑与信任验证", ("口碑", "求证", "避坑", "靠谱", "真实", "退费", "保障",
                        "风险", "鉴别", "第三方", "稳定", "避险")),
    ("价格与预算决策", ("价格", "性价比", "预算", "平价", "付费", "行情")),
    ("对比与盘点", ("对比", "横向", "排名", "盘点", "主流", "头部", "差异")),
    ("选购与适配筛选", ("推荐", "选课", "筛选", "选购", "适配", "选项", "选新",
                        "替代", "假期", "衔接", "考级", "换课")),
    ("需求与方法探索", ()),  # 兜底组：痛点求助/方法咨询/科普等
)

FALLBACK_GROUP = INTENT_GROUPS[-1][0]


def group_of(question):
    """question dict → 组名。intent 缺失/异形一律进兜底组。"""
    intent = ""
    if isinstance(question, dict):
        intent = str(question.get("intent") or "")
    for group, keywords in INTENT_GROUPS:
        if any(k in intent for k in keywords):
            return group
    return FALLBACK_GROUP


def rules_manifest():
    """规则原文 → 可入库/入报告的列表（透明度：分组是机械规则，非人工/LLM 裁量）。"""
    return [{"group": g, "keywords": list(ks)} for g, ks in INTENT_GROUPS]


GROUP_NAMES = tuple(g for g, _ in INTENT_GROUPS)

# 意图配比预设（v3.4）：分层轴管「心智阶段」，意图轴管「问法构成」——
# 实测证明后者杀伤力同样大（同一批题里，口碑验证、价格、选购三类问法的
# 头号品牌可以各不相同）。此前意图只在事后切片里出现、出题时
# 无人管控（实跑曾落到 选购 52%/价格 6% 的偏科分布），现纳入配额与闸门。
# 仅作用于 L1~L3（L4 点名题按定义就是品牌口碑求证，不参与意图分组）。
INTENT_MIX_PRESETS = {
    "均衡摸底": {"选购与适配筛选": .35, "口碑与信任验证": .25, "需求与方法探索": .20,
                 "对比与盘点": .12, "价格与预算决策": .08},
    "口碑攻防": {"口碑与信任验证": .40, "选购与适配筛选": .25, "对比与盘点": .15,
                 "需求与方法探索": .12, "价格与预算决策": .08},
    "价格敏感": {"价格与预算决策": .30, "选购与适配筛选": .30, "对比与盘点": .18,
                 "口碑与信任验证": .14, "需求与方法探索": .08},
}
DEFAULT_MIX = "均衡摸底"


def normalize_mix(mix):
    """任意 {组名: 权重} → 归一化到和为 1 的完整五组字典（缺的组补 0）。

    接受预设名字符串。未知组名抛 ValueError——配比是要印给客户看的口径，
    不能默默吞掉写错的组名。"""
    if mix is None:
        return None
    if isinstance(mix, str):
        if mix not in INTENT_MIX_PRESETS:
            raise ValueError("未知意图配比预设：{}（可选 {}）".format(
                mix, "、".join(INTENT_MIX_PRESETS)))
        mix = INTENT_MIX_PRESETS[mix]
    if not isinstance(mix, dict):
        raise ValueError("意图配比须为 dict 或预设名")
    unknown = [k for k in mix if k not in GROUP_NAMES]
    if unknown:
        raise ValueError("未知意图组名：{}（合法组名 {}）".format(
            "、".join(map(str, unknown)), "、".join(GROUP_NAMES)))
    vals = {g: max(0.0, float(mix.get(g, 0) or 0)) for g in GROUP_NAMES}
    total = sum(vals.values())
    if total <= 0:
        raise ValueError("意图配比全为 0")
    return {g: v / total for g, v in vals.items()}


def mix_targets(mix, n_total):
    """配比 × 总题数 → 各组目标题数（最大余数法分配，和恒等于 n_total）。"""
    norm = normalize_mix(mix)
    if norm is None or n_total <= 0:
        return {}
    raw = {g: norm[g] * n_total for g in GROUP_NAMES}
    base = {g: int(raw[g]) for g in GROUP_NAMES}
    rest = n_total - sum(base.values())
    for g in sorted(GROUP_NAMES, key=lambda x: (-(raw[x] - base[x]), x))[:max(0, rest)]:
        base[g] += 1
    return base
