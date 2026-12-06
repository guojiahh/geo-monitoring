#!/usr/bin/env python3
"""管线内自动调研+出题（品牌名进 → 题库出，无人值守）。

调研/出题由两次 LLM 调用在管线内完成，随后仍走 qbank.prune 机械闸——**闸门不信任何生成承诺**。
LLM 通道复用 llm_client（默认智谱 glm-5，可换任意平台条目）。零第三方依赖。
"""
import collections
import copy
import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import intents, llm_client, qbank

# 生成降级链：
# 调研=小输出，旗舰优先；出题=大输出，快枪手 Air 优先且按层分块（巨无霸 JSON 是超时之源）；
# 链内每级只打一发（retries=1）——链本身就是重试，级内再×3 会叠出 45 分钟最坏天梯。
_ZP = "https://open.bigmodel.cn/api/paas/v4"
# max_tokens 显式拉到各模型上限（智谱报错自己给的口径：5.2/5 = 131072、air = 98304，
# 豆包 = 32768）。出题是大输出场景，不传就吃提供方默认值，截断了只表现为"少几道题"，
# 补量轮会把它当成闸门砍穿去补生成——白花钱且查不出原因。上限是封顶不是预留，直连
# 智谱/方舟不预扣费（走 new-api 系网关才会，见 llm_client 里的说明）。
_GLM52 = {"tag": "gen-glm52", "provider": "zhipu", "model": "glm-5.2",
          "base_url": _ZP, "api_key_env": "ZHIPU_API_KEY", "max_tokens": 131072}
_GLM5 = {"tag": "gen-glm5", "provider": "zhipu", "model": "glm-5",
         "base_url": _ZP, "api_key_env": "ZHIPU_API_KEY", "max_tokens": 131072}
_AIR = {"tag": "gen-glmair", "provider": "zhipu", "model": "glm-4.5-air",
        "base_url": _ZP, "api_key_env": "ZHIPU_API_KEY", "max_tokens": 98304}
_DOUBAO = {"tag": "gen-doubao", "provider": "ark", "model": "doubao-seed-2-1-pro-260628",
           "max_tokens": 32768}
# 2026-07-31 实测（真实出题形状、max_tokens 拉满、15 道全合格）：
#   glm-5.2 36.8s / glm-5 63.1s / glm-4.5-air 65.7s / 豆包Pro 127.7s
# 「Air 更快」这个前提实测不成立——它和 glm-5 一样慢，还会读超时，
# 能把一次出题拖到 40 分钟以上（采集才 10 分钟）。两条链首位都用 5.2。
GEN_CHAIN = [_GLM52, _GLM5, _DOUBAO]      # 调研（小输出）
QGEN_CHAIN = [_GLM52, _GLM5, _DOUBAO]     # 出题（大输出，按层分块）
GEN_TIMEOUT = 300
QGEN_TOPUP_ROUNDS = 2   # 某层被闸门砍穿时的定向补量轮数（整单报废 → 补生成重跑）
# 多主体出题的默认视角数（v6.2 起默认开启）。0 = 回到只从品牌自身扩题的老口径。
# 为什么默认开：只从品牌的词往外扩，题会落在这个品牌的生态位里，实测「自视角优势」
# 平均 +2.9pp、个别品牌 +5.4pp——单视角时这份优势全归品牌，多视角才摊得开。
# 注意：改这个值会让新旧两轮不可直接差分，复测必须沿用同一设置。
DEFAULT_VANTAGES = 4
# 出题并发路数。16 次大输出调用串行要 20 分钟，并发后 2~3 分钟。
# 别调太高——出题模型是 GLM/豆包，被限流会触发降级链，反而更慢。
QGEN_WORKERS = 8

_RESEARCH_PROMPT = """你在为 GEO（生成式引擎优化）摸底测试做品牌调研。品牌：{brand}；行业：{industry}。
{comp_hint}
产出 JSON（只回 JSON，不要任何解释）：
{{"brand":"{brand}","brand_traits":[本品牌差异化卖点词4~8个],"summary":"两三句竞争格局",
"audience":"toB|toC|B2B2C（本品牌主要面向谁做决策）",
"tracks":[{{"name":"场景名(4~10字)","keyword":"触发这个场景的关键词","scene":"一句话描述用户处在什么情境、要在什么之间做选择","desc":"这条线覆盖什么"}} 共{n_track}条],
"competitors":[{{"name":"竞品全称","aliases":[全称+常用简称+口语叫法,>=3个真实用法],"reason":"一句话","traits":[卖点词3~6],"source_url":"官网或权威收录页 URL","track":"该竞品主攻的赛道名，取自上面 tracks"}} 共{n_comp}家，必须真实在营，渠道商/平台聚合方不算竞品],
"personas":[{{"name":"画像名","description":"一句话","concerns":[真实焦虑4~6条]}} 共5~6个]}}

【决策场景（tracks）要求】
{kw_rule}
一个关键词对应一个**决策场景**——用户带着某个需求、在若干方案之间做选择的具体情境。
先判 audience，再决定措辞，**这一步错了整套题都会跑偏**：
- toB：场景落成「选型 / 采购 / 供应商评估」，主语是企业或岗位角色
- toC：场景落成「选购 / 求助 / 避坑」，主语是个人，用生活化说法
- **严禁给 toC 品牌写「采购」「选型」「供应商」这类企业词**
正例（toC）：「家里新买的家具到了，自己装不了，要找上门师傅」——不是「采购安装服务」
正例（toC）：「朋友聚会想喝点不上头的，在几个牌子之间挑」——不是「采购预调酒」
正例（toB）：「企业发现重复流程耗人力，评估自动化方案时的选型」
颗粒度：明确但不复杂。不要细到「买AI销售/买AI客服/买AI HR」各算一个——那是优化阶段的事。

**竞品必须覆盖到每一个场景**，不要全堆在最知名的那条上——换个场景对手往往完全是另一批
（实测：某个场景的第一名，换到另一个场景可能连前五都进不去）。每场景至少 1 家竞品。

【source_url 硬要求（本次调研可联网，核实来源就是你的活）】
每家竞品必须给 source_url：**你实际检索到、真实可访问**的页面——首选品牌官网首页，
其次权威收录页（企查查/天眼查工商页、维基百科、行业协会名录、主流媒体报道页）。
严禁编造、猜测、按品牌名拼凑域名（如凑一个 xxx.com / xxx.cn），严禁给搜索结果跳转链。
确实检索不到就填空字符串 ""——留空不扣分，编造即整单作废（下游会把无来源竞品自动置为不参与，
交人工确认）。宁可少给一家，不许多编一家。"""

_QUESTIONS_PROMPT = """基于品牌调研生成 GEO 测试候选题。品牌：{brand}。调研摘要：{summary}
画像（含 concerns）：{personas}
生成 {total} 道候选，各层：L1×{l1}（只有痛点不点名品类）/ L2×{l2}（中性品类词，代入任何竞品都成立）/
L3×{l3}（约束只能来自画像 concerns，source_concern 原样引用）/ L4×{l4}（点名「{brand}」问口碑/价格/对比，1/3 为与真实竞品的对比）。
铁律：L1-L3 题面零品牌词零卖点词；口语真实、30~90字、长短混合；
intent 用词根：推荐/选购/筛选/适配｜对比/盘点/排名/主流｜价格/性价比/预算｜口碑/求证/避坑/靠谱/保障/风险｜求助/咨询/方法/效果，L4 用 品牌口碑求证/品牌对比(竞品名) 式。
{axis_note}
只回 JSON 数组：[{{"id":"q001","text":"...","tier":"L1","kind":"category|brand","persona":"画像名","intent":"...","track":"赛道名","source_concern":"仅L3"}}...]"""

_VANTAGE_NOTE = """【出题视角：{subject}】
这一批题请**站在「{subject}」这个主体的生态位上**想：它的用户平时在为什么事发愁？
参考它的定位：{vantage}

视角**只决定「用户在操心什么事」，不决定「用什么句式问」**。
反例（实测踩过）：几个竞品都是平台，模型就把整批题写成「哪个平台好」「平台排名」，
结果所有主体的露出一起被抬高——那测的是问法风格，不是品牌心智。
所以：句式、长短、语气必须像真实用户一样杂，求助/吐槽/比价/怕踩坑各种都要有，
一批题里不许超过三分之一是「哪个 X 好 / X 推荐 / X 排名」这种榜单式问法。

题面仍然**零品牌词零卖点词**，代入任何一家同类主体都必须成立。写出品牌名 = 本题作废。"""

_AXIS_NOTE = """【客群：{audience}】题面口吻必须匹配——toC 用个人生活化说法，
toB 用企业/岗位角色说法；**给 toC 品牌写「采购」「选型」「供应商」即为不合格**。

【两条配比轴——下游按目标题数汰选并把实际分布印进客户报告，请照数生成】
意图轴（按 intent 词根归组）：{intent_note}
场景轴（track 逐题必填，取自下列场景名）：{track_note}
不要把题都堆在最好写的那一类上：真实用户在每条赛道、每种问法上都会提问，
分布失真会让报告测出的是"我们挑了什么题"，而不是"品牌在 AI 里的真实位置"。"""


def _extract_json(text, want_list=False):
    """LLM 输出 → JSON（容忍代码围栏/前后杂音/裸换行）。失败抛 ValueError。"""
    t = str(text or "")
    t = re.sub(r"```(?:json)?", "", t)
    opener, closer = ("[", "]") if want_list else ("{", "}")
    i = t.find(opener)
    j = t.rfind(closer)
    if i < 0 or j <= i:
        raise ValueError("LLM 输出中找不到 JSON")
    return json.loads(t[i:j + 1], strict=False)


def _ask(prompt, want_list=False, use_search=False, chain=None, log=print):
    """沿降级链逐模型尝试（每级只打一发，链即重试），任一级拿到可解析 JSON 即返回。"""
    last = None
    for gp in (chain or GEN_CHAIN):
        plat = dict(gp, web_search=use_search)
        try:
            raw = llm_client.chat(plat, [{"role": "user", "content": prompt}],
                                  timeout=GEN_TIMEOUT, retries=1)
            norm = llm_client.normalize(raw, plat)
            return _extract_json(norm["answer_text"], want_list=want_list)
        except Exception as e:
            last = e
            log(f"生成降级：{gp['model']} 失败（{type(e).__name__}: {str(e)[:80]}），换下一级")
    raise RuntimeError(f"生成降级链全失败: {last}")


_PLACEHOLDER = "﹝生成缺省占位﹞"
DEFAULT_QUOTA = {"L1": 15, "L2": 35, "L3": 30, "L4": 20}
# 四层配比（显式字段，可整体或逐层覆盖）：L1 15% / L2 35% / L3 30% / L4 20%。
# L4 不按比例算——它吃余数，保证 sum(quota) == n_questions（与 webapp/server.py 同算法）。
DEFAULT_TIER_SHARES = {"L1": 0.15, "L2": 0.35, "L3": 0.30, "L4": 0.20}
TIER_FLOORS = {"L1": 1, "L2": 2, "L3": 2, "L4": 1}   # 每层下限（题太少时保结构完整）
N_QUESTIONS_RANGE = (8, 200)
MAX_QUESTIONS = N_QUESTIONS_RANGE[1]   # 草稿配额上限＝管线题量上限，两处同源   # 上限对齐 apply_ops 的单任务 200 题；4 场景 × 50 题正好触顶
MIN_COMPETITORS = 4      # load_research 契约
MIN_PERSONAS = 4         # load_research 契约
DEFAULT_COMPETITORS = 6  # 调研默认要几家；跨赛道品牌可加大（同时覆盖三条业务线的品牌可用 12）


def quota_from_scenes(n_scenes, per_scene=50, shares=None):
    """场景数 × 每场景题数 → 四层配额（v3.9 评审：一个场景对应 50 题）。

    与 default_quota 的关系：那个吃总题量，这个吃「每场景多少题」。
    L1~L3 是分场景的（自然口径主战场），L4 点名题不分场景——它测的是被动
    口径，问的是品牌本身，跟用户处在哪个决策情境无关，所以按总量单独给。"""
    n_scenes = max(1, int(n_scenes or 1))
    per = max(4, int(per_scene or 50))
    total_l13 = n_scenes * per
    sh = dict(DEFAULT_TIER_SHARES)
    sh.update(shares or {})
    w = sum(float(sh[t]) for t in ("L1", "L2", "L3")) or 1.0
    q = {t: max(TIER_FLOORS[t], round(total_l13 * float(sh[t]) / w))
         for t in ("L1", "L2", "L3")}
    # L4 按 L1~L3 总量的 DEFAULT 比例给，不随场景数线性膨胀
    q["L4"] = max(TIER_FLOORS["L4"], round(total_l13 * float(sh["L4"]) / w))
    # 自己不能生成会被自己闸门拒掉的配额（4 场景 × 50 题 = 251 > 200 会撞 apply_ops）
    total = sum(q.values())
    if total > MAX_QUESTIONS:
        k = MAX_QUESTIONS / total
        q = {t: max(TIER_FLOORS[t], int(v * k)) for t, v in q.items()}
        # 取整后可能仍差几道，从最大层扣
        while sum(q.values()) > MAX_QUESTIONS:
            big = max(q, key=lambda t: (q[t], t))
            if q[big] <= TIER_FLOORS[big]:
                break
            q[big] -= 1
    return q


def default_quota(n_questions=20, shares=None):
    """题量 → 四层配额。shares 可覆盖 L1~L3 比例；L4 永远吃余数（总和恒等于题量）。"""
    sh = dict(DEFAULT_TIER_SHARES)
    sh.update(shares or {})
    lo, hi = N_QUESTIONS_RANGE
    n = max(lo, min(hi, int(n_questions or 20)))
    q = {t: max(TIER_FLOORS[t], round(n * float(sh[t]))) for t in ("L1", "L2", "L3")}
    q["L4"] = max(TIER_FLOORS["L4"], n - sum(q.values()))
    return q


def quota_for_scenes(n_per_scene, n_scenes, shares=None):
    """「每个场景 N 题」→ 四层配额（v3.9 会议要求：一个场景对应 50 题）。

    与 default_quota 的差别只在入口口径：客户和履伟谈的是「每场景多少题」，
    而管线吃的是「总题量 + 四层配额」。这里做一次换算并夹住上限，
    避免 4 场景 × 50 题 = 200 题这种量级悄悄溜过去（200 题 ×10 平台 = 2000 次调用）。"""
    n_scenes = max(1, int(n_scenes or 1))
    per = max(1, int(n_per_scene or 25))
    total = per * n_scenes
    lo, hi = N_QUESTIONS_RANGE
    if total > hi:
        raise ValueError(
            "每场景 {} 题 × {} 个场景 = {} 题，超过单任务上限 {} 题——"
            "要么减场景，要么降每场景题量（{} 题/场景以内）".format(
                per, n_scenes, total, hi, hi // n_scenes))
    return default_quota(max(lo, total), shares)


def scene_quota(per_scene, n_scenes, shares=None):
    """每场景题数 × 场景数 → 四层配额（v3.9 会议要求「一个场景 50 题」）。

    会上定的口径是「一个场景对应 50 个问题」，而不是「总共 100 题分摊到几个场景」——
    场景多的品牌就该出更多题，否则每个场景的样本量不够，分场景榜的名次会靠噪声决定。
    返回 (quota, total)；total 受 N_QUESTIONS_RANGE 上限夹紧，夹紧时如实返回真实值。"""
    per = max(1, int(per_scene or 0))
    n_sc = max(1, int(n_scenes or 1))
    want = per * n_sc
    lo, hi = N_QUESTIONS_RANGE
    total = max(lo, min(hi, want))
    return default_quota(total, shares), total, want


def _norm_quota(quota):
    """任意来源（人手改过的草稿/HTTP body）的 quota → 四键非负整数。"""
    q = {}
    for t in ("L1", "L2", "L3", "L4"):
        try:
            q[t] = max(0, int((quota or {}).get(t, 0)))
        except (TypeError, ValueError):
            raise ValueError(f"quota.{t} 必须是整数，收到 {(quota or {}).get(t)!r}")
    if sum(q.values()) <= 0:
        raise ValueError("quota 总量为 0，无题可出")
    return q


_AUD_ALIAS = {
    "tob": "toB", "b2b": "toB", "2b": "toB", "企业": "toB", "toB": "toB",
    "toc": "toC", "b2c": "toC", "2c": "toC", "个人": "toC", "消费者": "toC", "toC": "toC",
    "b2b2c": "B2B2C", "both": "B2B2C", "两端": "B2B2C", "b2bc": "B2B2C",
}
_TOB_WORDS = ("企业", "商家", "品牌商", "服务商", "采购", "选型", "供应商", "客户方",
              "运营方", "机构", "公司", "团队", "岗位", "甲方", "经销商", "门店")
_TOC_WORDS = ("个人", "家里", "自己", "用户", "消费者", "家庭", "买家", "网购",
              "朋友", "孩子", "老人", "宝妈", "上班族", "学生")


def _norm_audience(raw, tracks=()):
    """客群归一（v3.9）。模型常漏这个字段或换种写法——漏了就从场景文案里反推。

    这一步不能糊：客群判错，整套题面的口吻就会跑偏（toC 品牌被写成「采购」）。
    宁可从证据推断，也不要留 unknown 让下游按默认走。"""
    k = str(raw or "").strip()
    if k in ("toB", "toC", "B2B2C"):
        return k
    hit = _AUD_ALIAS.get(k.lower().replace(" ", "").replace("-", ""))
    if hit:
        return hit
    # 兜底：数场景文案里的企业词与个人词
    blob = " ".join(
        "{} {} {}".format(t.get("name", ""), t.get("scene", ""), t.get("desc", ""))
        for t in (tracks or []) if isinstance(t, dict))
    if not blob.strip():
        return "unknown"
    nb = sum(blob.count(w) for w in _TOB_WORDS)
    nc = sum(blob.count(w) for w in _TOC_WORDS)
    if nb and nc and min(nb, nc) / max(nb, nc) >= 0.4:
        return "B2B2C"
    if nb > nc:
        return "toB"
    if nc > nb:
        return "toC"
    return "unknown"


def _guard_research(research, brand):
    """装载器契约守卫（load_research 要求各 traits/concerns 非空数组）。就地补齐并返回。"""
    if not isinstance(research, dict):
        raise RuntimeError("调研产出不是 JSON 对象")
    research.setdefault("brand", brand)
    for k in ("brand_traits", "competitors", "personas"):
        research.setdefault(k, [])
    if not research["brand_traits"]:
        research["brand_traits"] = [_PLACEHOLDER]
    research.setdefault("summary", f"{brand} GEO 摸底自动调研")
    # 赛道守卫（v3.5）：tracks 缺失/异形不致命——退化为单赛道，赛道轴自动休眠
    tracks, seen_t = [], set()
    for t in research.get("tracks") or []:
        nm = str((t or {}).get("name") if isinstance(t, dict) else t or "").strip()
        if nm and nm not in seen_t:
            seen_t.add(nm)
            tracks.append({
                "name": nm,
                "keyword": str((t or {}).get("keyword") or "").strip() if isinstance(t, dict) else "",
                "scene": str((t or {}).get("scene") or "").strip() if isinstance(t, dict) else "",
                "desc": str((t or {}).get("desc") or "").strip() if isinstance(t, dict) else ""})
    research["tracks"] = tracks
    research["audience"] = _norm_audience(research.get("audience"), tracks)
    for c in research["competitors"]:
        if isinstance(c, dict):
            c["aliases"] = [str(a) for a in (c.get("aliases") or []) if str(a).strip()] or [str(c.get("name") or "")]
            c["traits"] = [str(t) for t in (c.get("traits") or []) if str(t).strip()] or [_PLACEHOLDER]
            c.setdefault("reason", "")
            c["source_url"] = str(c.get("source_url") or "").strip()
            tr = str(c.get("track") or "").strip()
            c["track"] = tr if tr in seen_t else (tr or "")
    for p_ in research["personas"]:
        if isinstance(p_, dict):
            p_["concerns"] = [str(x) for x in (p_.get("concerns") or []) if str(x).strip()] or ["通用选择顾虑"]
    return research


def _require_enough(research, hint=""):
    """竞品/画像下限闸（load_research 与题库结构都吃这条）。"""
    n_c, n_p = len(research["competitors"]), len(research["personas"])
    if n_c < MIN_COMPETITORS or n_p < MIN_PERSONAS:
        raise RuntimeError(
            "调研产出不足（竞品 {} 家 / 画像 {} 个，各需 ≥{}）{}".format(
                n_c, n_p, MIN_COMPETITORS,
                hint or "——小众品牌建议在「竞品提示」里手工补几家再试"))


def _ask_fn(chain, ask, log):
    return ask or (lambda prompt, want_list=False, use_search=False:
                   _ask(prompt, want_list=want_list, use_search=use_search,
                        chain=chain or (QGEN_CHAIN if want_list else GEN_CHAIN),
                        log=log))


def research_only(brand, industry="", competitors_hint="", aliases=None,
                  chain=None, ask=None, log=print, n_competitors=None, n_tracks=None,
                  keywords=None):
    """只跑调研段 → research dict（含 competitors[].source_url）。

    generate() 的调研段与 /api/draft 建草稿共用此函数，不留第二份拷贝。
    ask 可注入（签名同 _ask，测试零网络）。"""
    aliases = [str(a).strip() for a in (aliases or []) if str(a).strip() and a != brand]
    ask_fn = _ask_fn(chain, ask, log)
    log("stage:research 品牌调研中（LLM 联网核实）…")
    hints = []
    if aliases:
        hints.append("品牌别名/曾用名（同一家，别当竞品）：" + "、".join(aliases))
    if competitors_hint:
        hints.append(f"竞品候选提示（须核实取舍）：{competitors_hint}")
    n_comp = max(MIN_COMPETITORS, int(n_competitors or DEFAULT_COMPETITORS))
    kws = [str(k).strip() for k in (keywords or []) if str(k).strip()]
    if kws:
        # 关键词是**客户给的**，模型只负责把每个词展开成情境，不许自己另起炉灶。
        # 漏了这个入口时实测踩过：用户填的关键词被模型当耳边风，
        # 模型自己拍了几个场景，整单测的是另一回事。
        n_track = len(kws)
        # 「name 可以润色」这个口子已封：客户给的词就是客户要在报告里看到的词。
        # 实测踩过——专有名词被润色成泛化说法后，报告里就对不上用户自己的叫法。
        kw_rule = ("**本次场景由客户指定，共 {} 个关键词，必须一词一场景、不多不少、"
                   "不许替换或合并**：{}。\n每个场景的 keyword 和 name 字段都原样填该关键词"
                   "（一个字都不许改），scene 写这个关键词对应的真实决策情境。\n"
                   "如果某个关键词你不熟悉，就按字面意思展开，并在 desc 里说明理解，"
                   "**不要换成你熟悉的词**。").format(len(kws), "、".join(kws))
    else:
        n_track = max(1, int(n_tracks or (3 if n_comp <= 7 else 4)))
        kw_rule = "客户未指定关键词，由你自行拆分本品牌横跨的几条业务线/产品方向。"
    research = ask_fn(_RESEARCH_PROMPT.format(
        brand=brand, industry=industry or "（自行判断）", comp_hint="\n".join(hints),
        n_comp="{}~{}".format(n_comp, n_comp + 1),
        n_track=(str(n_track) if kws else "{}~{}".format(n_track, n_track + 2)),
        kw_rule=kw_rule),
        use_search=True)
    research = _guard_research(research, brand)
    _require_enough(research)
    if kws:
        got = [str(t.get("keyword") or "").strip() for t in research.get("tracks") or []]
        miss = [k for k in kws if k not in got]
        if miss:
            log("⚠️ 场景关键词未被采纳：{}（模型自己换了词，场景可能跑偏）".format("、".join(miss)))
        # 机械强制：场景名 = 客户关键词，逐字。提示词只是第一道，模型润色过一次
        # （FDE→定制化方案交付）就不能再指望它；名字改了要连带重映射竞品的 track
        # 引用，否则 by_scene 分桶和 track_mix 校验全对不上号。
        rename = {}
        for i, t in enumerate(research.get("tracks") or []):
            if i < len(kws) and isinstance(t, dict):
                kw = kws[i]
                old = str(t.get("name") or "").strip()
                if old and old != kw:
                    rename[old] = kw
                t["name"] = kw
                t["keyword"] = t.get("keyword") or kw
        if rename:
            for c in research.get("competitors") or []:
                if isinstance(c, dict) and c.get("track") in rename:
                    c["track"] = rename[c["track"]]
            log("场景名已按客户关键词钉死：{}".format(
                "、".join(f"{o}→{n}" for o, n in rename.items())))
    n_src = sum(1 for c in research["competitors"]
                if isinstance(c, dict) and c.get("source_url"))
    log("stage:research done 竞品{}家（带来源{}家）画像{}个 赛道{}条".format(
        len(research["competitors"]), n_src, len(research["personas"]),
        len(research.get("tracks") or [])))
    return research


def build_draft(research, brand, industry="", aliases=None, n_questions=20,
                platforms="default", quota=None, shares=None,
                intent_mix=None, track_mix=None, per_scene=None):
    """research → 待人工确认的草稿 dict（契约见 webapp/server.py 的 /api/draft）。

    机器闸：source_url 为空的竞品 keep=False（堵住模型编造竞品的口子）——条目仍留在
    草稿里，人工一键即可恢复。quota 是显式字段：不传按 DEFAULT_TIER_SHARES 算，
    传了就用传的（shares 可只改比例）。"""
    research = _guard_research(dict(research or {}), brand)
    alias_list = []
    for a in (aliases or []):
        a = str(a).strip()
        if a and a != brand and a not in alias_list:
            alias_list.append(a)
    comps = []
    for c in research["competitors"]:
        if not isinstance(c, dict) or not str(c.get("name") or "").strip():
            continue
        src = str(c.get("source_url") or "").strip()
        comps.append({
            "name": str(c["name"]).strip(),
            "aliases": [str(a) for a in (c.get("aliases") or []) if str(a).strip()]
                       or [str(c["name"]).strip()],
            "reason": str(c.get("reason") or ""),
            "traits": [str(t) for t in (c.get("traits") or []) if str(t).strip()] or [_PLACEHOLDER],
            "source_url": src,
            "track": str(c.get("track") or "").strip(),
            "keep": bool(src),          # ← 机器闸：无来源 = 不参与，等人工确认
            "origin": "llm",
        })
    tracks = [dict(t) for t in (research.get("tracks") or []) if isinstance(t, dict)]
    # 会上口径：题量按「每场景 N 题 × 场景数」倒推，而不是总题数分摊到几个场景——
    # 场景多就该出更多题，否则每场景样本不够，分场景名次会被噪声左右。
    _per, _capped = None, None
    if quota:
        _q = _norm_quota(quota)
    elif per_scene and tracks:
        _per = max(1, int(per_scene))
        _q, _tot, _want = scene_quota(_per, len(tracks), shares)
        if _tot != _want:
            _capped = {"want": _want, "actual": _tot, "limit": N_QUESTIONS_RANGE[1]}
    else:
        _q = default_quota(n_questions, shares)
    personas = [{"name": str(p.get("name") or "").strip(),
                 "description": str(p.get("description") or ""),
                 "concerns": [str(x) for x in (p.get("concerns") or []) if str(x).strip()]
                             or ["通用选择顾虑"]}
                for p in research["personas"] if isinstance(p, dict) and str(p.get("name") or "").strip()]
    return {
        "brand": brand,
        "industry": industry or research.get("industry") or "",
        "aliases": alias_list,
        "competitors": comps,
        "personas": personas,
        "quota": _q,
        "per_scene": _per,          # 每场景题数（会上口径）；None=按总题数走
        "quota_capped": _capped,    # 触顶如实告知，不默默截断
        # 双轴配比（v3.4/3.5）：意图轴组名固定五组；赛道轴逐品牌动态，默认按调研
        # 赛道均分——客户看得见、可当场调，这是「数字争议前置成配比商量」的抓手
        "intent_mix": intents.normalize_mix(intent_mix or intents.DEFAULT_MIX),
        "audience": str(research.get("audience") or "unknown"),
        "tracks": tracks,
        "track_mix": (track_mix if track_mix else
                      ({t["name"]: 1.0 / len(tracks) for t in tracks} if tracks else {})),
        # 档位名原样透传：这里曾写死 "full"/"default" 二选一，导致新增的 stable 档
        # 被静默降级成 default，整单跑成豆包双模型（实测白跑一单）。
        # 合法性校验由 server 的 _TIERS 负责，autogen 不该复制一份档位清单。
        "platforms": str(platforms or "default").strip() or "default",
        # 契约外的两个透传字段（出题与卖点词黑名单要用，人工不编辑）：
        "summary": str(research.get("summary") or ""),
        "brand_traits": list(research.get("brand_traits") or [_PLACEHOLDER]),
        "edits": [],
    }


# ---------------------------------------------------------------- PATCH ops
# 唯一写入门：手动编辑与将来的「对话改草稿」LLM 都只能经 apply_ops。
# 铁律：未知 op / 未知字段 / 找不到对象 一律抛 ValueError，绝不静默忽略；
# 每个 op 恰好留一条 edits 痕迹（报告里要披露「经人工确认」）。

def _comp_index(draft, name):
    key = str(name or "").strip().casefold()
    if not key:
        raise ValueError("缺 name")
    comps = draft.get("competitors") or []
    for i, c in enumerate(comps):
        if str(c.get("name") or "").strip().casefold() == key:
            return i
    for i, c in enumerate(comps):     # 退一步按别名找（前端可能回传口语名）
        if any(str(a).strip().casefold() == key for a in (c.get("aliases") or [])):
            return i
    raise ValueError("找不到竞品「{}」（现有：{}）".format(
        name, "、".join(str(c.get("name")) for c in comps) or "空"))


def _persona_index(draft, name):
    key = str(name or "").strip().casefold()
    if not key:
        raise ValueError("缺 name")
    for i, p in enumerate(draft.get("personas") or []):
        if str(p.get("name") or "").strip().casefold() == key:
            return i
    raise ValueError("找不到画像「{}」（现有：{}）".format(
        name, "、".join(str(p.get("name")) for p in (draft.get("personas") or [])) or "空"))


def _clean_list(val, what):
    if not isinstance(val, list):
        raise ValueError(f"{what} 必须是数组，收到 {type(val).__name__}")
    return [str(x).strip() for x in val if str(x).strip()]


def _op_set_competitor_keep(d, op):
    if "keep" not in op:
        raise ValueError("set_competitor_keep 缺 keep")
    c = d["competitors"][_comp_index(d, op.get("name"))]
    c["keep"] = bool(op["keep"])
    tail = "" if c.get("source_url") else "（无来源，人工确认担保）"
    return "{} keep={}{}".format(c["name"], "true" if c["keep"] else "false", tail)


_COMP_FIELDS = ("name", "aliases", "reason", "source_url", "traits", "track")


def _op_edit_competitor(d, op):
    fields = op.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise ValueError("edit_competitor 缺 fields")
    bad = [k for k in fields if k not in _COMP_FIELDS]
    if bad:
        raise ValueError("edit_competitor 不认识的字段 {}（可改：{}）".format(
            bad, "/".join(_COMP_FIELDS)))
    i = _comp_index(d, op.get("name"))
    c = d["competitors"][i]
    old_name, old_src, notes = c["name"], c.get("source_url", ""), []
    if "name" in fields:
        new = str(fields["name"] or "").strip()
        if not new:
            raise ValueError("竞品 name 不能改成空")
        for j, other in enumerate(d["competitors"]):
            if j != i and str(other.get("name") or "").strip().casefold() == new.casefold():
                raise ValueError(f"竞品「{new}」已存在，不能重名")
        c["name"] = new
        notes.append(f"name「{old_name}」→「{new}」")
    if "aliases" in fields:
        c["aliases"] = _clean_list(fields["aliases"], "aliases") or [c["name"]]
        notes.append("aliases=" + "、".join(c["aliases"]))
    if "traits" in fields:
        c["traits"] = _clean_list(fields["traits"], "traits") or [_PLACEHOLDER]
        notes.append("traits=" + "、".join(c["traits"]))
    if "reason" in fields:
        c["reason"] = str(fields["reason"] or "")
        notes.append("reason 已改")
    if "track" in fields:
        # 场景归属：只认草稿里已有的场景名（空串=未分场景）。写错场景名会让该竞品
        # 从所有场景榜里消失，静默吞掉比报错坏得多。
        tr = str(fields["track"] or "").strip()
        known = {str(t.get("name") or "").strip()
                 for t in (d.get("tracks") or []) if isinstance(t, dict)}
        if tr and known and tr not in known:
            raise ValueError("不认识的场景「{}」（本单场景：{}）".format(
                tr, "、".join(sorted(known)) or "无"))
        c["track"] = tr
        notes.append("场景归属→" + (tr or "未分场景"))
    if "source_url" in fields:
        src = str(fields["source_url"] or "").strip()
        c["source_url"] = src
        notes.append(f"source_url「{old_src or '空'}」→「{src or '空'}」")
        # 机器闸随源联动：清空来源必须掉出名单；人工补上来源即视为已核实，自动恢复。
        if not src and c.get("keep"):
            c["keep"] = False
            notes.append("来源被清空 → keep 自动置 false")
        elif src and not old_src and not c.get("keep"):
            c["keep"] = True
            notes.append("人工补源 → keep 自动恢复 true")
    return "{}：{}".format(old_name, "；".join(notes))


def _op_add_competitor(d, op):
    comp = op.get("competitor")
    if not isinstance(comp, dict):
        raise ValueError("add_competitor 缺 competitor 对象")
    name = str(comp.get("name") or "").strip()
    if not name:
        raise ValueError("add_competitor 的 competitor.name 不能为空")
    for c in d["competitors"]:
        if str(c.get("name") or "").strip().casefold() == name.casefold():
            raise ValueError(f"竞品「{name}」已存在")
    src = str(comp.get("source_url") or "").strip()
    d["competitors"].append({
        "name": name,
        "aliases": _clean_list(comp.get("aliases") or [], "aliases") or [name],
        "reason": str(comp.get("reason") or ""),
        "traits": _clean_list(comp.get("traits") or [], "traits") or [_PLACEHOLDER],
        "source_url": src,
        # 人工手加的竞品默认参与——机器闸防的是 LLM 幻觉，不是人的判断
        "keep": bool(comp.get("keep", True)),
        "origin": "human",              # 契约强制，不接受调用方声明
    })
    return "新增竞品「{}」（来源：{}）".format(name, src or "人工担保，无 URL")


def _op_set_quota(d, op):
    q = op.get("quota")
    if not isinstance(q, dict) or not q:
        raise ValueError("set_quota 缺 quota")
    bad = [k for k in q if k not in ("L1", "L2", "L3", "L4")]
    if bad:
        raise ValueError(f"set_quota 不认识的层 {bad}（只有 L1~L4）")
    merged = dict(d.get("quota") or {})
    merged.update(q)
    merged = _norm_quota(merged)
    total = sum(merged.values())
    # 上限随场景轴放宽（v3.9）：4 场景 × 50 题 = 200 道 L1~L3 再加 L4，250 起步。
    # 400 题 × 10 平台 = 4000 次调用，约 140 元/单——够用且不至于误操作烧穿。
    if total > MAX_QUESTIONS:
        raise ValueError("配额总量 {} 超上限 {}（{} 题 × 10 平台 ≈ {} 次调用）".format(
            total, MAX_QUESTIONS, MAX_QUESTIONS, MAX_QUESTIONS * 10))
    d["quota"] = merged
    return "配额 " + " ".join(f"{t}×{merged[t]}" for t in ("L1", "L2", "L3", "L4")) + f"（共{total}）"


def _op_set_intent_mix(d, op):
    """意图配比（v3.4）。接受预设名或 {组名: 权重}；组名固定五组，写错即报错。"""
    if "mix" not in op:
        raise ValueError("set_intent_mix 缺 mix")
    norm = intents.normalize_mix(op["mix"])   # 未知组名/全零在此抛
    d["intent_mix"] = norm
    top = sorted(norm.items(), key=lambda kv: -kv[1])[:2]
    return "意图配比=" + "、".join("{} {:.0%}".format(g, v) for g, v in top) + " 等"


def _op_set_track_mix(d, op):
    """赛道配比（v3.5）。组名是逐品牌动态的，只认草稿 tracks 里已有的赛道名。"""
    if "mix" not in op:
        raise ValueError("set_track_mix 缺 mix")
    mix = op["mix"]
    if not isinstance(mix, dict) or not mix:
        raise ValueError("set_track_mix 的 mix 须为非空对象")
    known = {str(t.get("name")) for t in (d.get("tracks") or []) if isinstance(t, dict)}
    bad = [k for k in mix if str(k) not in known]
    if bad:
        raise ValueError("set_track_mix 不认识的赛道 {}（本单赛道：{}）".format(
            bad, "、".join(sorted(known)) or "无"))
    vals = {}
    for k, v in mix.items():
        try:
            vals[str(k)] = max(0.0, float(v))
        except (TypeError, ValueError):
            raise ValueError(f"赛道「{k}」的权重不是数字：{v!r}")
    total = sum(vals.values())
    if total <= 0:
        raise ValueError("赛道配比全为 0")
    d["track_mix"] = {k: v / total for k, v in vals.items()}
    return "赛道配比=" + "、".join("{} {:.0%}".format(k, v / total)
                                  for k, v in sorted(vals.items()))


def _op_set_aliases(d, op):
    if "aliases" not in op:
        raise ValueError("set_aliases 缺 aliases")
    out = []
    for a in _clean_list(op["aliases"], "aliases"):
        if a != d.get("brand") and a not in out:
            out.append(a)
    d["aliases"] = out
    return "品牌别名=" + ("、".join(out) or "（空）")


def _op_set_industry(d, op):
    if "industry" not in op:
        raise ValueError("set_industry 缺 industry")
    d["industry"] = str(op["industry"] or "").strip()
    return "行业=" + (d["industry"] or "（空）")


def _op_edit_persona(d, op):
    fields = op.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise ValueError("edit_persona 缺 fields")
    bad = [k for k in fields if k not in ("description", "concerns")]
    if bad:
        raise ValueError(f"edit_persona 不认识的字段 {bad}（可改：description/concerns）")
    p = d["personas"][_persona_index(d, op.get("name"))]
    notes = []
    if "description" in fields:
        p["description"] = str(fields["description"] or "")
        notes.append("description 已改")
    if "concerns" in fields:
        cs = _clean_list(fields["concerns"], "concerns")
        if not cs:
            raise ValueError("concerns 不能清空（L3 题的约束全靠它）")
        p["concerns"] = cs
        notes.append(f"concerns×{len(cs)}")
    return "{}：{}".format(p["name"], "；".join(notes))


def _op_remove_persona(d, op):
    i = _persona_index(d, op.get("name"))
    if len(d["personas"]) - 1 < MIN_PERSONAS:
        raise ValueError(
            f"画像不能少于 {MIN_PERSONAS} 个（装载器契约），现有 {len(d['personas'])} 个")
    return "删除画像「{}」".format(d["personas"].pop(i).get("name"))


_OPS = {
    "set_competitor_keep": _op_set_competitor_keep,
    "edit_competitor": _op_edit_competitor,
    "add_competitor": _op_add_competitor,
    "set_quota": _op_set_quota,
    "set_intent_mix": _op_set_intent_mix,
    "set_track_mix": _op_set_track_mix,
    "set_aliases": _op_set_aliases,
    "set_industry": _op_set_industry,
    "edit_persona": _op_edit_persona,
    "remove_persona": _op_remove_persona,
}


def apply_ops(draft, ops):
    """草稿唯一写入门：draft + ops → (新 draft, 应用条数)。

    - 原子：先深拷贝，任一 op 抛错则调用方手里的 draft 一字未动（半截修改比报错更坏）。
    - 留痕：每应用一个 op 追加一条 edits {ts, action, detail}。
    - 未知 op / 未知字段 / 找不到对象 → ValueError（静默忽略 = 用户以为改了其实没改）。"""
    if not isinstance(draft, dict):
        raise ValueError("draft 必须是对象")
    if not isinstance(ops, list):
        raise ValueError("ops 必须是数组")
    d = copy.deepcopy(draft)
    d.setdefault("competitors", [])
    d.setdefault("personas", [])
    d.setdefault("edits", [])
    n = 0
    for i, op in enumerate(ops, 1):
        if not isinstance(op, dict):
            raise ValueError(f"第 {i} 条 op 不是对象：{op!r}")
        name = str(op.get("op") or "").strip()
        fn = _OPS.get(name)
        if fn is None:
            raise ValueError("第 {} 条：未知 op「{}」（支持：{}）".format(
                i, name or "(空)", "、".join(sorted(_OPS))))
        try:
            detail = fn(d, op)
        except ValueError as e:
            raise ValueError(f"第 {i} 条 {name}：{e}") from None
        d["edits"].append({"ts": round(time.time(), 3), "action": name,
                           "detail": str(detail)})
        n += 1
    return d, n


_CHAT_PROMPT = """你是 GEO 摸底任务的参数助手。用户会用自然语言指出草稿里的问题，
你把它翻译成一组**结构化操作**交给系统执行——你没有直接改数据的权限，只能提操作。

当前草稿（只列你能改的部分）：
品牌：{brand}｜行业：{industry}｜别名：{aliases}
赛道：{tracks}
竞品（用=是否参与本次测量）：
{comps}
画像：{personas}
题库配额：{quota}（L1 泛需求/L2 品类词/L3 画像场景/L4 点名品牌）
赛道配比：{track_mix}
意图配比：{intent_mix}（合法组名只有：{groups}）

用户说：{msg}

只回一个 JSON 对象，不要解释：
{{"reply":"一两句话说明你打算做什么、依据是什么（面向用户，说人话）",
  "ops":[操作数组，见下],
  "unsure":"拿不准的地方（没有就空字符串）"}}

可用操作（只有这些，不得发明）：
{{"op":"set_competitor_keep","name":"竞品名","keep":true|false}}
{{"op":"edit_competitor","name":"竞品名","fields":{{"name":..,"aliases":[..],"reason":..,"source_url":..}}}}
{{"op":"add_competitor","competitor":{{"name":..,"aliases":[..],"reason":..,"source_url":..}}}}
{{"op":"set_quota","quota":{{"L1":int,"L2":int,"L3":int,"L4":int}}}}
{{"op":"set_track_mix","mix":{{"赛道名":权重,...}}}}
{{"op":"set_intent_mix","mix":{{"意图组名":权重,...}}}}
{{"op":"set_aliases","aliases":[..]}}  {{"op":"set_industry","industry":".."}}
{{"op":"edit_persona","name":"画像名","fields":{{"description":..,"concerns":[..]}}}}
{{"op":"remove_persona","name":"画像名"}}

铁律：
1. 竞品名/画像名/赛道名/意图组名必须与上面列出的**逐字一致**，否则系统会报错拒绝整批。
2. 用户让你判断某品牌真假时，**先看它有没有出处**：没有出处的多半是模型幻觉，可以剔除；
   有官网出处却被要求剔除时，在 reply 里说明该品牌确实存在、请用户确认，ops 留空。
3. 拿不准就把 ops 留空、在 unsure 里说清楚——**宁可不改，不许瞎改**。
4. 配比类操作给的是权重（相对值即可，系统会归一化）。"""


def chat_to_ops(draft, message, chain=None, ask=None, log=print):
    """自然语言 → (reply, ops, unsure)。**只产出操作提议，不落盘**。

    落盘仍走 apply_ops 那扇唯一写入门：LLM 的输出空间被压成封闭动作集，
    它编不出不存在的 op（会被 ValueError 挡回），比让它自由改 JSON 安全一个量级。
    调用方拿到 ops 后应展示给人确认再 apply。"""
    d = dict(draft or {})
    comps = "\n".join(
        "  - {}｜用={}｜别名：{}｜赛道：{}｜出处：{}".format(
            c.get("name"), "是" if c.get("keep") else "否",
            "、".join(c.get("aliases") or []) or "无",
            c.get("track") or "未分", c.get("source_url") or "⚠无（可能是幻觉）")
        for c in (d.get("competitors") or []) if isinstance(c, dict)) or "  （空）"
    ask_fn = _ask_fn(chain, ask, log)
    out = ask_fn(_CHAT_PROMPT.format(
        brand=d.get("brand") or "", industry=d.get("industry") or "（未填）",
        aliases="、".join(d.get("aliases") or []) or "无",
        tracks="、".join(t.get("name", "") for t in (d.get("tracks") or [])) or "未拆分赛道",
        comps=comps,
        personas="、".join(p.get("name", "") for p in (d.get("personas") or [])) or "无",
        quota=json.dumps(d.get("quota") or {}, ensure_ascii=False),
        track_mix=json.dumps({k: round(v, 2) for k, v in (d.get("track_mix") or {}).items()},
                             ensure_ascii=False) or "未设",
        intent_mix=json.dumps({k: round(v, 2) for k, v in (d.get("intent_mix") or {}).items()},
                              ensure_ascii=False),
        groups="、".join(intents.GROUP_NAMES),
        msg=str(message or "").strip()[:1000]), use_search=False)
    if not isinstance(out, dict):
        raise RuntimeError("参数助手没有返回 JSON 对象")
    ops = out.get("ops")
    ops = [o for o in ops if isinstance(o, dict)] if isinstance(ops, list) else []
    return str(out.get("reply") or ""), ops, str(out.get("unsure") or "")


def research_from_draft(draft, brand=None):
    """已确认草稿 → research dict（**只含 keep=true 的竞品**），供出题与落 research.json。"""
    if not isinstance(draft, dict):
        raise ValueError("draft 必须是对象")
    brand = brand or draft.get("brand") or ""
    research = {
        "brand": draft.get("brand") or brand,
        "summary": draft.get("summary") or f"{brand} GEO 摸底自动调研",
        "brand_traits": list(draft.get("brand_traits") or []),
        "industry": draft.get("industry") or "",
        "competitors": [copy.deepcopy(c) for c in (draft.get("competitors") or [])
                        if isinstance(c, dict) and c.get("keep")],
        "personas": [copy.deepcopy(p) for p in (draft.get("personas") or [])
                     if isinstance(p, dict)],
        "audience": draft.get("audience") or "unknown",
        "tracks": [copy.deepcopy(t) for t in (draft.get("tracks") or [])
                   if isinstance(t, dict)],
        "confirmed": True,      # 报告可据此披露「竞品名单经人工确认」
    }
    return _guard_research(research, brand)


def _axis_note(intent_mix, track_mix, research, n_l13):
    """两条配比轴 → 塞进出题提示词的目标题数说明（只作用于 L1~L3）。

    给的是**题数**不是百分比：模型对"口碑组 12 道"的执行力远好于"口碑组 25%"。"""
    if n_l13 <= 0 or (not intent_mix and not track_mix):
        return ""
    parts = []
    if intent_mix:
        tgt = qbank.mix_targets_for(intent_mix, n_l13)
        parts.append(("intent_note", "、".join(
            "{} {} 道".format(g, n) for g, n in tgt.items() if n) or "不限"))
    else:
        parts.append(("intent_note", "不限"))
    if track_mix:
        tgt = qbank.mix_targets_for(track_mix, n_l13)
        # 给出场景全文而不只是名字——模型照着情境写题，才不会写成通稿口吻
        desc = {str(t.get("name")): (str(t.get("scene") or "").strip()
                                     or str(t.get("desc") or "").strip())
                for t in (research.get("tracks") or []) if isinstance(t, dict)}
        parts.append(("track_note", "；".join(
            "{}{} {} 道".format(g, "（情境：{}）".format(desc[g]) if desc.get(g) else "", n)
            for g, n in tgt.items() if n) or "不限"))
    else:
        parts.append(("track_note", "本品牌未拆分赛道，track 一律填「未分类」"))
    aud = {"toB": "面向企业（toB）", "toC": "面向个人消费者（toC）",
           "B2B2C": "两端都有（B2B2C）"}.get(
        str((research or {}).get("audience") or ""), "未判定——按题面语境自行判断，拿不准按 toC 写")
    return "\n" + _AXIS_NOTE.format(audience=aud, **dict(parts))


def generate(brand, industry="", competitors_hint="", quota=None,
             aliases=None, chain=None, ask=None, log=print, draft=None,
             intent_mix=None, track_mix=None, n_competitors=None,
             strict_axes=False, no_source_gate=False,
             research=None, n_vantages=None, qgen_workers=None):
    """品牌名 → (research, questions, prune_log)。全程机械闸复核，不信生成承诺。
    aliases：品牌别名（中英双名必传——否则 L4 用中文名点名时，校验器
    按英文名判未点名，整包报废）。ask 可注入（测试：签名同 _ask，零网络）。
    draft：给了就跳过调研，直接用草稿里 keep=true 的竞品与 quota 出题（人工确认路径）；
    不给则行为与 v3.2 完全一致（run.py / /api/run 纯自动路径）。

    research：直接注入已有调研，跳过联网调研。A/B 对照必须用它——两臂共用同一份
    竞品名单，才能把「出题视角」隔离成唯一变量。
    n_vantages：多主体出题（v6.1）。0＝老行为，只从品牌视角扩题；>0 则把 L1–L3 的
    候选量摊给「品牌 + 前 n 家竞品」轮流出，每个主体站自己的生态位想问法。
    动机：品牌做大之后有自己的生态位，只从它的词往外扩，
    出来的题天然落在它的主场——头部品牌在自己的词包里几乎场场第一，一部分就是这么来的。
    题面公平性仍由原有的品牌词/卖点词黑名单闸把守，视角只影响「问什么」。"""
    if draft is not None:
        if aliases is None:
            aliases = draft.get("aliases")
        if quota is None:
            quota = draft.get("quota")
        if intent_mix is None:
            intent_mix = draft.get("intent_mix")
        if track_mix is None:
            track_mix = draft.get("track_mix")
        industry = industry or draft.get("industry") or ""
    if n_vantages is None:
        n_vantages = (draft or {}).get("n_vantages", DEFAULT_VANTAGES) if draft else DEFAULT_VANTAGES
    n_vantages = max(0, int(n_vantages or 0))
    qgen_workers = max(1, int(qgen_workers or QGEN_WORKERS))
    quota = _norm_quota(quota or DEFAULT_QUOTA)
    aliases = [a for a in (aliases or []) if str(a).strip() and a != brand]
    ask_fn = _ask_fn(chain, ask, log)

    if draft is not None:
        research = research_from_draft(draft, brand)
        _require_enough(research, "——草稿里 keep=true 的竞品/画像太少，"
                                  "回上一步勾选或手工补几家再确认")
        log("stage:research skip 用已确认草稿：竞品{}家（人工确认）画像{}个".format(
            len(research["competitors"]), len(research["personas"])))
    elif research is not None:
        _require_enough(research, "——注入的 research 竞品/画像不够")
        log("stage:research skip 用注入的调研：竞品{}家 画像{}个（A/B 对照共用）".format(
            len(research.get("competitors") or []), len(research.get("personas") or [])))
    else:
        research = research_only(brand, industry=industry,
                                 competitors_hint=competitors_hint, aliases=aliases,
                                 chain=chain, ask=ask, log=log,
                                 n_competitors=n_competitors)
        # 纯自动路径没有人工确认这一关，机器闸必须在此落地：
        # 无出处的竞品直接剔除——否则模型编造的竞品会带着 0% 露出印进报告。
        # 只在还剩够数时剔，避免小众品牌因来源难查而整单失败。
        if not no_source_gate:
            with_src = [c for c in research["competitors"] if c.get("source_url")]
            dropped = [c["name"] for c in research["competitors"] if not c.get("source_url")]
            if dropped and len(with_src) >= MIN_COMPETITORS:
                research["competitors"] = with_src
                log("竞品出处闸：剔除无来源 {} 家（{}）——纯自动路径无人工复核，"
                    "宁可少一家不可多编一家".format(len(dropped), "、".join(dropped[:5])))
            elif dropped:
                log("竞品出处闸：{} 家无来源但剔完不够 {} 家，保留并在报告披露".format(
                    len(dropped), MIN_COMPETITORS))
        if track_mix is None and research.get("tracks"):
            tks = [t["name"] for t in research["tracks"] if t.get("name")]
            track_mix = {n: 1.0 / len(tks) for n in tks} if tks else None

    log("stage:qgen 超生出题中（按层分块）…")
    # 超生倍数随黑名单规模上浮：卖点词黑名单 = 本品牌 traits ∪ 全体竞品 traits，
    # 13 家竞品能堆出几十个禁用词，1.4 倍会被闸门砍穿（实测 L2 只剩 27/35）。
    n_bl = len(qbank.trait_blacklist(research))
    factor = min(2.4, 1.4 + 0.02 * max(0, n_bl - 20))
    over = {t: math.ceil(n * factor) for t, n in quota.items()}
    personas_txt = json.dumps(research["personas"], ensure_ascii=False)[:3000]
    brand_label = brand + ("（别名：" + "、".join(aliases) + "，L1-L3 同样全部禁用；"
                           "L4 点名可用其中任一名）" if aliases else "")
    n_l13 = sum(int(quota.get(t) or 0) for t in ("L1", "L2", "L3"))
    axis_note = _axis_note(intent_mix, track_mix, research, n_l13)
    log("stage:qgen 黑名单 {} 词 → 超生 {:.1f} 倍".format(n_bl, factor))

    # 多主体视角清单（v6.1）。L4 是点名层，永远只从品牌视角出，不轮转。
    vantages = []
    if n_vantages:
        vantages.append((brand, "本品牌自身的定位与主场"))
        for c in (research.get("competitors") or [])[:n_vantages]:
            if not isinstance(c, dict) or not c.get("name"):
                continue
            why = str(c.get("reason") or "").strip()
            tr = "、".join(str(t) for t in (c.get("traits") or [])[:4])
            vantages.append((c["name"], "；".join(x for x in (why, tr) if x)[:220]))
        log("stage:qgen 多主体出题：{} 个视角轮转（{}）".format(
            len(vantages), "、".join(n for n, _ in vantages)))

    def _one_call(tier, n, extra, subject=None, vantage=""):
        quota_one = {t: (n if t == tier else 0) for t in ("L1", "L2", "L3", "L4")}
        note = axis_note if tier != "L4" else ""
        if subject:
            note += "\n" + _VANTAGE_NOTE.format(subject=subject, vantage=vantage or "—")
        chunk = ask_fn(_QUESTIONS_PROMPT.format(
            brand=brand_label, summary=str(research.get("summary", ""))[:400],
            personas=personas_txt, total=n,
            l1=quota_one["L1"], l2=quota_one["L2"], l3=quota_one["L3"],
            l4=quota_one["L4"], axis_note=note) +
            f"\n【本次只生成 {tier} 层的 {n} 道，其他层数量为 0，勿生成】" + extra,
            want_list=True)
        out = [q for q in chunk if isinstance(q, dict)]
        for q in out:
            q["tier"] = q.get("tier") or tier
            q["origin_subject"] = subject or brand
        return out

    def _plan(tier, n, extra=""):
        """把「某层要 n 道」摊成若干次独立调用。

        按层分块：一次 70 题的巨无霸 JSON 是超时天梯之源。
        多主体模式下再按视角分块，候选量在主体间均分（余数给前几个）——
        分块而不是一次要求「按视角各出几道」，实测模型在单次输出里会把视角糊成一锅。
        """
        if not vantages or tier == "L4":
            return [(tier, n, extra, None, "")]
        k = len(vantages)
        base, rem = divmod(n, k)
        out = []
        for i, (subj, vant) in enumerate(vantages):
            share = base + (1 if i < rem else 0)
            if share > 0:
                out.append((tier, share, extra, subj, vant))
        return out

    def _run_calls(tasks):
        """并发执行一批出题调用，**按 tasks 原序**返回结果。

        为什么必须并发：这些调用彼此完全独立（不同层、不同视角），却曾经写成串行
        for 循环——5 视角 × 3 层 + L4 = 16 次，每次大 JSON 输出 40~60 秒，
        整个出题段实测 14~23 分钟，占一轮墙钟的七成，而同期采集和判定早就是
        48 路线程池。这不是并发上限问题，是压根没并发。

        三条约束：
        ① 返回顺序按任务原序，不按完成顺序——题目顺序必须可复现；
        ② 单个任务炸掉只丢它自己（降级链已在 ask_fn 内部兜过一层），
           整批全炸才抛——那是真的服务不可用，不该静默继续；
        ③ 日志在汇总阶段按原序打，不在线程里打——并发交错的日志没法读。
        """
        if not tasks:
            return []
        results = [None] * len(tasks)
        errs = []

        def _work(i):
            tier, n, extra, subj, vant = tasks[i]
            results[i] = _one_call(tier, n, extra, subject=subj, vantage=vant)

        with ThreadPoolExecutor(max_workers=min(qgen_workers, len(tasks))) as ex:
            futs = {ex.submit(_work, i): i for i in range(len(tasks))}
            for f in as_completed(futs):
                i = futs[f]
                try:
                    f.result()
                except Exception as e:  # noqa: BLE001 — 单路失败不该拖垮整批
                    errs.append((tasks[i][0], tasks[i][3], e))
                    results[i] = []
        if errs and len(errs) == len(tasks):
            raise RuntimeError("出题全批失败（{} 路）：{}".format(len(errs), errs[0][2]))
        for tier, subj, e in errs:
            log("stage:qgen 失败 {}/{}：{}——该路留空，交给补量轮".format(
                tier, subj or brand, type(e).__name__))
        out = []
        for (tier, _n, _x, subj, _v), got in zip(tasks, results):
            got = got or []
            out.extend(got)
            if subj:
                log(f"stage:qgen {tier}/{subj} {len(got)} 道")
        return out

    tasks = []
    for tier in ("L1", "L2", "L3", "L4"):
        n = over.get(tier, 0)
        if n:
            tasks.extend(_plan(tier, n))
    log("stage:qgen {} 次调用并发 {} 路…".format(len(tasks), min(qgen_workers, len(tasks))))
    cands = _run_calls(tasks)
    for tier in ("L1", "L2", "L3", "L4"):
        k = sum(1 for q in cands if q.get("tier") == tier)
        if k:
            log(f"stage:qgen {tier} 块 {k} 道")
    log(f"stage:qgen done 候选 {len(cands)} 道")

    log("stage:prune 机械闸汰选中…")
    brand_words = [brand] + aliases
    for c in research["competitors"]:
        if isinstance(c, dict):
            brand_words.append(str(c.get("name") or ""))
            brand_words.extend(str(a) for a in (c.get("aliases") or []))

    def _cap_by_origin(pool):
        """任何单一视角在候选池里不许超过均分的 1.6 倍。

        没有这道闸，多主体就是摆设：某个视角的模型输出更长更全，它的题就会
        淹掉其余视角，等于换了个主体继续单视角出题。按层独立限。
        """
        if not vantages:
            return pool
        k = len(vantages)
        out, seen = [], collections.Counter()
        for tier in ("L1", "L2", "L3", "L4"):
            tq = [q for q in pool if str(q.get("tier") or "") == tier]
            cap = max(2, int(math.ceil(len(tq) / k * 1.6))) if tq else 0
            for q in tq:
                key = (tier, q.get("origin_subject"))
                if seen[key] >= cap:
                    continue
                seen[key] += 1
                out.append(q)
        dropped = len(pool) - len(out)
        if dropped:
            log("stage:qgen 视角配额闸：剔除超额 {} 道（每视角每层上限 1.6×均分）".format(dropped))
        return out

    def _reid_and_prune(pool):
        pool = _cap_by_origin(pool)
        for i, q in enumerate(pool, 1):
            q["id"] = "c{:03d}".format(i)
        return qbank.prune(pool, research, quota, brand_words=brand_words,
                           intent_mix=intent_mix, track_mix=track_mix)

    kept, plog = _reid_and_prune(cands)
    # 补量循环（v3.6）：闸门砍穿某层时定向补生成再整体重跑，而不是整单报废。
    # 规模化的真问题——竞品越多黑名单越大，被砍穿的概率越高。
    for attempt in range(1, QGEN_TOPUP_ROUNDS + 1):
        short = {t: quota[t] - sum(1 for q in kept if q.get("tier") == t)
                 for t in ("L1", "L2", "L3", "L4")}
        short = {t: n for t, n in short.items() if n > 0}
        if not short:
            break
        log("stage:qgen 补量第 {} 轮：{}".format(
            attempt, "、".join(f"{t} 缺 {n}" for t, n in short.items())))
        # 轮与轮之间必须串行——要先跑完汰选才知道哪层被砍穿；但一轮之内的各层可以并发
        more_tasks = []
        for tier, need in short.items():
            more_tasks.extend(_plan(
                tier, max(4, need * 3),
                "\n【补量轮：前一批已被查重/卖点词闸大量剔除，"
                "本批请换全新角度与措辞，避免与常见问法雷同】"))
        more = _run_calls(more_tasks)
        cands.extend(more)
        for tier in short:
            log("stage:qgen 补 {} {} 道".format(
                tier, sum(1 for q in more if q.get("tier") == tier)))
        kept, plog = _reid_and_prune(cands)
    kept.sort(key=lambda q: (str(q.get("tier") or ""),))
    for i, q in enumerate(kept, 1):
        q["id"] = "q{:03d}".format(i)
    # 轴的定位：分层配额是硬闸（候选池必然够，不达标即错）；意图/赛道是**软目标**
    # ——能不能凑齐取决于候选池，硬卡会让整单报废（这不是形式错误，是素材不足）。
    # 因此默认只告警不中断，实际分布如实印进报告披露段；strict_axes=True 才升为硬闸。
    axis_warn = qbank.validate_bank(kept, quota, [], intent_mix=intent_mix,
                                    track_mix=track_mix)
    axis_warn = [e for e in axis_warn if "配比偏离" in e]
    for w in axis_warn:
        log("配比告警：" + w)
    errs = qbank.validate_bank(kept, quota, qbank.trait_blacklist(research),
                               brand_words=brand_words,
                               intent_mix=intent_mix if strict_axes else None,
                               track_mix=track_mix if strict_axes else None)
    log(f"stage:prune done 保留 {len(kept)} 删 {len(plog)}（校验{'通过' if not errs else '异常:' + errs[0]}）")
    if errs:
        raise RuntimeError("题库校验未通过: " + "; ".join(errs[:3]))
    return research, kept, plog
