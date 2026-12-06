#!/usr/bin/env python3
"""仪表盘版报告渲染器：results.json → 仪表盘式单文件 HTML。

存在的理由：长篇拆解报告要从头读到尾，
品牌方点开三十秒内拿不到「我几分、第几名、哪儿差」，判词全被术语和方法论挡在
前面。本文件把同一份 results.json 重排成**看**的东西而不是**读**的东西：
一屏一个问题，一个数字回答，每个数字下面配一句大白话解释它在测什么。

三份合一：原来 概览 / 拆解 / 数据 三份分发，
客户要在三个链接之间跳，且概览版为了「简练」把热力图、优化清单、逐题明细全砍了——
品牌方真正关心的细节反而没了。现在一份报告按金字塔分五层，越往下越细：
  一 先看结论  → 分数、名次、六个核心指标
  二 你在哪儿输 → 排行榜、品牌×平台热力图、平台表、场景榜、场景×品牌热力图
  三 为什么     → 病因链（搜/读/说）、AI 怎么说你、检索词、信源×品牌矩阵
  四 怎么办     → 三张动作卡、逐阵地优化单元、难度、三个月节奏
  五 查证       → 逐题×逐平台全量证据（是否提及/原话高亮）、方法与口径

硬约束沿用全线：**禁 mock**——任何数字可回溯 results.json；**单次快照不造环比**
（对照系一律用「行业第一 / 行业均值」，绝不虚构上期数据）；综合得分必须当场给公式；
零外链单文件；白标走 meta.issuer。
"""

import collections
import re

from . import insights, sources
from .brand_logo import LOGO_DATA_URI
from .report import (_d, _int, _l, _num, _pct, _platforms, _rec, _s,
                     _view_natural, _view_weighted)
from .report_html import _esc, _hl_answer

RECOMMEND_LINE = 0.60

# ── 综合得分（公式在报告里逐项展示，不许暗箱）────────────────────────────
W_MIND, W_RANK, W_WOM = 40.0, 30.0, 30.0
RANK_FLOOR = 5.0  # 平均位次 5 及以后位次分归零
CONF_FLOOR = 0.20  # 露出率低于此值时，位次分与口碑分按比例折算


def _rank_score(avg_rank):
    """平均位次 → 0~1。位次 1 = 1.0，位次 5 及以后 = 0。无位次（从没被提及）= 0。"""
    n = _num(avg_rank)
    if n is None or n <= 0:
        return 0.0
    return max(0.0, min(1.0, (RANK_FLOOR - n) / (RANK_FLOOR - 1.0)))


def _score(mrow, eff=None):
    """单主体 → (总分 0~100, 三个分项)。口径固定走自然语境视图。

    位次分是**条件量**——只有被提及的那些回答才有位次。直接相加会把
    「一百次里露一次、但那一次排第一」的幽灵品牌抬到中游（实测：
    某品牌露出 4.3% 却拿 47.1 分，比露出 7.7% 的另一家还高）。所以露出率低于
    CONF_FLOOR 时按 露出率/CONF_FLOOR 折算：没被想起来的次数越多，那点位次越不算数。

    口碑项用 **有效推荐率**（提及且推荐值≥0.60 ÷ 全部自然回答），不用推荐值。
    v6.2 之前用的是「推荐值×折算」，而推荐值只在**已经被提到**的样本里取平均，
    天然偏高——实测曾出现推荐值 0.73、有效推荐率只有 0.458 的情况，总分因此虚高 8 分。
    头条指标既然换成了有效推荐率，总分的口碑项就必须同源，否则同一份报告两套口径。
    有效推荐率本身已含「被提到」这一层，所以不再乘折算系数，避免重复打折。
    eff 缺席（老数据没有四态分布）时退回 露出率×推荐值 近似，方向一致。
    """
    m = _d(mrow)
    mind = _num(m.get("exposure_rate")) or 0.0
    conf = min(1.0, mind / CONF_FLOOR) if CONF_FLOOR else 1.0
    rk = _rank_score(m.get("avg_rank"))
    if eff is None:
        eff = mind * (_num(m.get("avg_recommend")) or 0.0)
    eff = max(0.0, min(1.0, float(eff)))
    parts = (W_MIND * mind, W_RANK * rk * conf, W_WOM * eff)
    return round(sum(parts), 1), parts


def _grade(v):
    if v >= 60:
        return "强", "#1659E5"
    if v >= 30:
        return "中", "#C2620A"
    return "弱", "#C2620A"


# ── 信源分类（纯域名规则，可逐条复核；命中顺序自上而下）─────────────────
_SRC_RULES = [
    ("电商平台", ("taobao", "tmall", "jd.com", "pinduoduo", "yangkeduo", "suning",
                  "vip.com", "1688", "gome", "dangdang", "kaola")),
    ("短视频/直播", ("douyin", "kuaishou", "ixigua", "bilibili", "youtube", "tiktok",
                    "vimeo")),
    ("内容社区", ("xiaohongshu", "xhslink", "zhihu", "douban", "tieba", "weibo",
                  "jianshu", "csdn", "juejin", "reddit", "quora", "medium.com")),
    # 导购/评测社区：什么值得买这类站在中文电商链路里是独立一类，
    # 归进「其他垂直站」等于把最该去铺内容的地方藏进了兜底桶
    ("导购/评测社区", ("smzdm", "mysmth", "chiphell", "coolapk", "guokr")),
    ("百科/问答", ("baike", "wikipedia", "zhidao", "wenda", "wukong", "so.com")),
    ("新闻资讯", ("sina", "sohu", "163.com", "qq.com", "ifeng", "people.com",
                  "xinhuanet", "toutiao", "thepaper", "huanqiu", "chinanews",
                  "jiemian", "36kr", "cls.cn", "stcn", "yicai", "eastmoney",
                  "cnr.cn", "gmw.cn", "cctv", "bjnews", "nbd.com",
                  "cosmopolitan", "vogue", "elle.com", "harpersbazaar", "allure.com",
                  "nytimes", "guardian", "forbes", "businessinsider")),
    ("本地生活", ("dianping", "meituan", "58.com", "ganji", "anjuke", "lianjia",
                  "beike", "ke.com", "koubei")),
    ("企业信息库", ("aiqicha", "qcc.com", "tianyancha", "qichacha", "qixin")),
    # 「app」当子串会误伤 happy*/apparel* 之类，只认确切的应用市场域名
    ("应用商店", ("apps.apple.com", "itunes.apple", "play.google", "coolapk",
                  "wandoujia", "sj.qq.com", "apkpure", "appstore", "app.mi.com")),
]


def _is_self_domain(domain, self_keys):
    """域名是不是品牌自有域。

    按**标签边界**比对，不做裸子串——品牌别名恰好是别人域名的子串时（别名 abc、
    域名 xabc.co.jp），裸子串会把别人的域名也算成自有域，自有域占比就虚高了。
    """
    labels = [x for x in (domain or "").lower().split(".") if x]
    return any(k and k in labels for k in self_keys)


def _src_type(domain, self_keys):
    d = (domain or "").lower()
    if _is_self_domain(d, self_keys):
        return "品牌自有域"
    for name, keys in _SRC_RULES:
        if any(k in d for k in keys):
            return name
    if d.endswith(".gov.cn") or d.endswith(".edu.cn") or d.endswith(".org.cn"):
        return "政府/机构"
    return "其他垂直站"



# ── 评价维度词典（通用商业服务口径）─────────────────────────────────────
# 第一版这里做的是 n-gram 词云，实测切出「居安装维修」「优先选」这种碎片——
# 无分词的自由词云在中文上必然出断词，客户一眼就看出是机器凑的。改成定长维度：
# 每个维度一组关键词，命中即计一条引文，维度名是人写的完整词，永远不会碎。
# 代价是维度表通用而非行业定制；换行业若要加维度，在这里加一行即可。
_DIMS = [
    (1, "覆盖广 / 规模大", ("覆盖", "全国", "网点", "门店多", "数量多",
                            "规模", "各地", "城市多", "遍布", "用户多")),
    (1, "价格透明 / 便宜", ("价格透明", "明码标价", "比价", "多个报价", "性价比",
                            "便宜", "实惠", "低价", "免费", "无隐形")),
    (1, "响应快 / 交付快", ("响应快", "及时", "快速", "分钟", "当天",
                            "24小时", "随叫随到", "效率高", "发货快")),
    (1, "专业 / 有资质", ("专业", "持证", "认证", "培训", "标准化", "规范",
                          "经验丰富", "资质", "背书")),
    (1, "有保障 / 售后好", ("保障", "售后", "质保", "保修", "赔付", "无忧",
                            "先行赔付", "保险", "返工")),
    (1, "口碑好 / 评分高", ("好评", "评分", "口碑", "评价高", "满意度", "五星")),
    (1, "品类全 / 一站式", ("一站式", "品类全", "全品类", "什么都能", "综合平台",
                            "服务范围广")),
    (-1, "乱收费 / 加价", ("乱收费", "加价", "二次收费", "隐形消费", "不透明",
                           "虚高", "坐地起价", "额外收费")),
    (-1, "品质不稳定 / 参差", ("参差", "良莠", "水平不一", "不稳定", "批次",
                              "忽好忽坏", "翻车")),
    (-1, "投诉 / 纠纷多", ("投诉", "纠纷", "维权", "推诿", "扯皮", "差评",
                           "售后差", "难处理")),
    (-1, "响应慢 / 拖延", ("响应慢", "拖延", "等太久", "迟到", "爽约", "跑单")),
    (-1, "平台抽成 / 私单", ("抽成", "私单", "踢单", "飞单", "绕过平台", "佣金高")),
]


def _dims(quotes):
    """引文集合 → [(极性, 维度名, 命中引文数)]。命中＝该条引文里出现过任一关键词。"""
    out = []
    for pol, name, kws in _DIMS:
        n = sum(1 for q in quotes if any(k in str(q or "") for k in kws))
        out.append((pol, name, n))
    return out


_CSS = """
*{box-sizing:border-box}
body{margin:0;background:#F4F6FA;color:#0E1A33;
 font:15px/1.7 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Segoe UI",sans-serif;
 -webkit-font-smoothing:antialiased}
a{color:#1659E5}
.wrap{display:flex;align-items:flex-start;gap:0;max-width:1440px;margin:0 auto}
/* ── 左侧导航 ── */
.side{position:sticky;top:0;width:222px;flex:0 0 222px;height:100vh;overflow-y:auto;
 background:#fff;border-right:1px solid #E4E9F2;padding:20px 0}
.side .sb{padding:0 18px 16px;border-bottom:1px solid #EEF1F7;margin-bottom:10px}
.side .sb-name{font-size:16px;font-weight:800;letter-spacing:-.01em}
.side .sb-kind{font-size:11.5px;color:#8A94A6;margin-top:3px}
.side .sb-score{margin-top:12px}
.side .sb-score b{font-size:26px;font-weight:900;letter-spacing:-.03em;line-height:1}
.side .sb-score i{font-style:normal;font-size:11.5px;color:#8A94A6;margin-left:4px}
.side .sb-score span{display:block;font-size:11.5px;color:#8A94A6;margin-top:4px}
.side nav a{display:block;padding:8px 18px;font-size:13.5px;color:#5B6779;text-decoration:none;
 border-left:3px solid transparent}
.side nav a:hover{background:#F5F8FF;color:#1659E5;border-left-color:#1659E5}
.side nav .grp{padding:14px 18px 5px;font-size:11px;font-weight:800;color:#A9B2C1;letter-spacing:.1em}
.side .sb-foot{padding:16px 18px;font-size:11px;color:#A9B2C1;line-height:1.6;border-top:1px solid #EEF1F7;margin-top:12px}
/* ── 主区 ── */
.main{flex:1;min-width:0;padding:26px 30px 60px}
.card{background:#fff;border:1px solid #E9EDF5;border-radius:14px;padding:24px 26px;margin-bottom:18px}
.sec{margin-bottom:8px}
.sec h2{font-size:21px;font-weight:800;margin:40px 0 4px;letter-spacing:-.02em;scroll-margin-top:20px}
.sec .ask{font-size:13.5px;color:#8A94A6;margin-bottom:14px;max-width:70ch;line-height:1.7}
.sec:first-child h2{margin-top:0}
/* 品牌头卡 */
.hero{display:grid;grid-template-columns:1fr 230px;gap:26px;align-items:center}
.hero h1{font-size:27px;font-weight:900;margin:0 0 6px;letter-spacing:-.02em}
.hero .h-ind{font-size:13.5px;color:#5B6779;margin-bottom:12px}
.chips{display:flex;flex-wrap:wrap;gap:7px;margin-top:4px}
.chip{font-size:12px;background:#F1F4FA;border:1px solid #E4E9F2;border-radius:999px;padding:3px 11px;color:#3A4657}
.chip.me{background:#EAF1FF;border-color:#C6D8FF;color:#1659E5;font-weight:700}
.gauge{text-align:center}
.gauge .g-cap{font-size:11.5px;color:#8A94A6;margin-top:6px}
.gauge .g-cap b{color:#5B6779}
.facts{display:flex;flex-wrap:wrap;gap:0;border-top:1px solid #EEF1F7;margin-top:20px;padding-top:16px}
.facts div{flex:1;min-width:110px;border-left:1px solid #EEF1F7;padding:0 16px}
.facts div:first-child{border-left:0;padding-left:0}
.facts b{display:block;font-size:17px;font-weight:800;letter-spacing:-.01em}
.facts span{font-size:11.5px;color:#8A94A6}
/* 判词条 */
/* 判词块。初版是一整块深蓝黑底大方砖，太重——
   而且它跟全篇「白底 + 发丝线 + 字号反差」的做法打架：一块纯色重色块会把
   注意力从数字上抢走，还正好是 AI 生成物最常见的那种「重点框」长相。
   改成白底 + 一道琥珀竖线 + 字号反差：对比靠排版做，不靠涂色。*/
.verd{background:#fff;border:1px solid #E9EDF5;border-left:3px solid #FF7A00;
 border-radius:14px;padding:22px 26px;margin-bottom:18px}
.verd .vi{display:block;font-size:11px;font-weight:800;letter-spacing:.16em;
 color:#C2620A;margin-bottom:9px}
.verd .vh{font-size:23px;font-weight:900;letter-spacing:-.025em;line-height:1.35;
 color:#0E1A33;margin-bottom:8px}
.verd .vs{font-size:13.5px;line-height:1.85;color:#5B6779;max-width:78ch}
/* KPI */
.kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
/* KPI 不再是六个圆角框（框多了就是 AI 味）：白底大格 + 发丝分隔线，
   靠字号反差而不是描边来分主次——注意力该被数字本身抓走，不是被边框。*/
.kpis{border:1px solid #E4E9F2;border-radius:14px;overflow:hidden;gap:1px;background:#E9EDF5}
.kpi{background:#fff;padding:18px 20px}
.kpi .k-n{font-size:12.5px;color:#8A94A6;font-weight:600;letter-spacing:.01em}
.kpi .k-v{font-size:34px;font-weight:900;letter-spacing:-.035em;line-height:1.1;margin:6px 0 3px}
.kpi .k-cmp{font-size:12px;font-weight:700}
.kpi .k-cmp.up{color:#1659E5}.kpi .k-cmp.dn{color:#C2620A}.kpi .k-cmp.flat{color:#A9B2C1}
.kpi .k-how{font-size:12px;color:#8A94A6;line-height:1.65;margin-top:10px;padding-top:9px;
 border-top:1px solid #F1F4FA}
.kpi.sub .k-v{font-size:25px}
/* 表 */
table{width:100%;border-collapse:collapse;font-size:13.5px}
th{text-align:left;font-size:11.5px;font-weight:800;color:#8A94A6;letter-spacing:.04em;
 padding:9px 10px;border-bottom:1px solid #E4E9F2;white-space:nowrap}
td{padding:10px;border-bottom:1px solid #F1F4FA;vertical-align:middle}
tbody tr:last-child td{border-bottom:0}
tr.me td{background:#F5F8FF}
tr.me td:first-child{box-shadow:inset 3px 0 0 #1659E5}
.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
/* ── 三色叙事轴（全篇只有这三种语义，别再加第四种颜色）──
   蓝 #1659E5 = 你，AI 里已经属于你的部分
   琥珀 #C2620A/#FF7A00 = 还不属于你、要动手拿回来的部分
   灰 = 对手与环境
   红绿灯被砍掉了：红＝报警＝「你坏了」，那是吓客户；同样一件事用琥珀说，
   读到的是「这儿有机会」。绿色也砍了——绿一多，橙就不再是全场唯一的高对比点，
   注意力就散了。*/
.pill{display:inline-block;font-size:11px;font-weight:800;border-radius:999px;
 padding:2px 9px;white-space:nowrap}
.pill.b{background:#EAF1FF;color:#1659E5}.pill.o{background:#FFF1E2;color:#C2620A}
.pill.n{background:#F1F4FA;color:#5B6779}
.bar{height:8px;border-radius:999px;background:#EEF1F7;overflow:hidden;min-width:70px}
.bar i{display:block;height:100%;background:#1659E5;border-radius:999px}
.bar i.o{background:#CBD5E6}
.bar i.gap{background:#FF9A3D}
.stk{display:flex;height:20px;border-radius:6px;overflow:hidden;background:#F1F4FA;min-width:120px}
.stk span{height:100%;font-size:10px;font-weight:700;color:#fff;display:flex;align-items:center;justify-content:center;overflow:hidden}
.s-miss{background:#DCE2EC;color:#7C8798!important}
.s-norec{background:#FFB765;color:#5A3200!important}
.s-rec{background:#1659E5}
.lgd{display:flex;gap:16px;flex-wrap:wrap;font-size:12px;color:#5B6779;margin-top:10px}
.lgd i{display:inline-block;width:11px;height:11px;border-radius:3px;margin-right:5px;vertical-align:-1px}
/* 两栏 */
/* grid 子项默认 min-width:auto，内容一宽就顶破卡片（手机上信源占比的百分比
   和整段说明文字都被切在视口外）。显式归零才允许收缩。*/
.two>*,.kpis>*,.rx>*{min-width:0}
.two{display:grid;grid-template-columns:1fr 1fr;gap:18px}
.two.wide{grid-template-columns:1.35fr 1fr}
/* 引文 */
.qt{border-left:3px solid #E4E9F2;padding:2px 0 2px 13px;margin:12px 0;font-size:13px;line-height:1.75;color:#3A4657}
.qt.good{border-left-color:#1659E5}.qt.bad{border-left-color:#FF9A3D}
.qt .qm{font-size:11.5px;color:#8A94A6;margin-bottom:3px}
.qt .qm b{color:#5B6779}
.qt p{margin:0;white-space:pre-wrap}
/* 处方卡 */
.rx{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.rx .r{background:#fff;border:1px solid #E4E9F2;border-top:4px solid #1659E5;border-radius:14px;padding:18px 18px}
.rx .r{border-top-color:#FF7A00}
.rx .r-t{font-size:15.5px;font-weight:800;margin:4px 0 8px;letter-spacing:-.01em}
.rx .r-k{font-size:11px;font-weight:800;color:#8A94A6;letter-spacing:.08em}
.rx .r-b{font-size:13px;line-height:1.75;color:#3A4657}
.rx .r-m{font-size:12px;color:#8A94A6;margin-top:10px;border-top:1px dashed #E9EDF5;padding-top:8px}
/* 诚实块 */
/* ── 热力矩阵（7 档 sequential 色阶）── */
.heat{border-collapse:separate;border-spacing:2px;font-size:12.5px;width:100%}
.heat th{padding:6px 8px;font-size:11px;color:#8A94A6;font-weight:800;white-space:nowrap;border:0}
.heat th.rh{text-align:right;font-size:12.5px;color:#3A4657;font-weight:700;padding-right:10px}
.heat th.rh.me{color:#1659E5;font-weight:800}
.heat td{padding:0;border:0}
.heat td i{display:block;font-style:normal;border-radius:5px;padding:8px 6px;text-align:center;
 font-weight:800;font-variant-numeric:tabular-nums;font-size:12px;color:#3A4657}
.heat-lgd{display:flex;align-items:center;gap:6px;font-size:11.5px;color:#8A94A6;margin-top:10px}
.heat-lgd i{display:inline-block;width:26px;height:10px;border-radius:2px}
/* ── 病因链 搜→读→说 ── */
.chain{display:grid;grid-template-columns:1fr 34px 1fr 34px 1fr;align-items:stretch;gap:0}
.cn{background:#fff;border:1px solid #E9EDF5;border-radius:12px;padding:16px 18px}
.cn .cn-s{font-size:11px;font-weight:800;color:#A9B2C1;letter-spacing:.1em}
.cn .cn-t{font-size:15px;font-weight:800;margin:5px 0 3px}
.cn .cn-v{font-size:24px;font-weight:900;letter-spacing:-.03em;color:#1659E5}
.cn .cn-d{font-size:12px;color:#8A94A6;margin-top:6px;line-height:1.65}
.cn.brk{border:1px solid #FFD9AE;background:#FFFAF3}
.cn.brk .cn-v,.cn.brk .cn-s{color:#C2620A}
.cn-a{display:flex;align-items:center;justify-content:center;font-size:17px;font-weight:800;color:#CBD5E6}
/* ── 优化单元 / 难度 / 路线 ── */
.unit{display:grid;grid-template-columns:1fr auto;gap:12px;align-items:start;
 padding:13px 0;border-bottom:1px solid #F1F4FA}
.unit:last-child{border-bottom:0}
.unit .u-t{font-size:14px;font-weight:800}
.unit .u-a{font-size:12.5px;color:#5B6779;line-height:1.7;margin-top:4px}
.unit .u-n{font-size:11.5px;color:#A9B2C1;margin-top:5px}
.tgt{white-space:nowrap;font-size:12.5px;font-weight:800;text-align:right}
.tgt .cur{color:#A9B2C1}.tgt .to{color:#FF7A00}
.dots{letter-spacing:2px;font-size:14px;color:#FF7A00;white-space:nowrap}
.dots small{color:#DCE2EC}
.rmz{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.rmz .z{background:#fff;border:1px solid #E9EDF5;border-left:3px solid #1659E5;border-radius:12px;padding:16px 18px}
.rmz .z:nth-child(2){border-left-color:#FF9A3D}.rmz .z:nth-child(3){border-left-color:#A9B2C1}
.rmz .z-p{font-size:11.5px;font-weight:800;color:#A9B2C1;letter-spacing:.06em}
.rmz .z-t{font-size:14.5px;font-weight:800;margin:5px 0 8px}
.rmz ul{margin:0;padding-left:16px;font-size:12.5px;line-height:1.75;color:#5B6779}
.rmz li{margin-bottom:6px}
/* ── 全量证据折叠 ── */
.fold{border:1px solid #E9EDF5;border-radius:10px;margin-bottom:10px;background:#fff}
.fold>summary{padding:12px 16px;font-size:13.5px;font-weight:700;color:#3A4657}
.fold .fb{padding:4px 16px 14px;border-top:1px solid #F1F4FA}
.qa{border-bottom:1px solid #F1F4FA;padding:2px 0}
.qa:last-child{border-bottom:0}
.qa>summary{padding:9px 0;font-size:13px;color:#3A4657;line-height:1.7}
.qa-body{padding:2px 0 12px 14px;border-left:2px solid #EEF1F7;margin-left:2px}
.qa-tag{display:inline-block;font-size:10.5px;font-weight:700;border-radius:4px;
 padding:1px 6px;margin:0 0 0 5px;white-space:nowrap}
.qa-tag.hit{background:#EAF1FF;color:#1659E5}
.qa-tag.miss{background:#F1F4FA;color:#A9B2C1}
.qa-body p{margin:9px 0 4px;font-size:12.5px;color:#5B6779}
.sq{font-size:11.5px;color:#8A94A6;margin:3px 0}
.sq code{background:#F4F6FA;border-radius:4px;padding:1px 5px;margin-right:4px}
.ans{font-size:12.5px;line-height:1.8;color:#3A4657;background:#FAFBFD;border-radius:8px;
 padding:11px 13px;margin:5px 0 2px;white-space:pre-wrap;max-height:340px;overflow:auto}
.ans mark{background:#FFE9CC;color:#8A4B00;border-radius:3px;padding:0 2px}
.ans mark.other{background:#E6EDFB;color:#1F3D7A}
details{font-size:13.5px;color:#5B6779}
details summary{cursor:pointer;font-weight:700;color:#3A4657;padding:4px 0}
details .dd{padding:8px 0 0;line-height:1.8}
.foot{margin-top:26px;padding-top:18px;border-top:1px solid #E4E9F2;font-size:12px;color:#8A94A6;line-height:1.8}
.foot b{color:#5B6779}
.xlink{display:inline-block;margin:6px 10px 0 0;font-size:13px;font-weight:600;background:#fff;
 border:1px solid #D7E0EF;border-radius:8px;padding:7px 14px;text-decoration:none}
.xlink:hover{border-color:#1659E5}
/* ── 表格横向滚动壳 ──
   手机上七列表塞不进 390px，初版直接被卡片裁掉了半张表（综合分和四态条整列看不见）。
   不砍列——砍列就是砍数据；改成壳内横滑，首列吸边保住阅读锚点，右缘留一道渐变提示还有内容。*/
.tw{overflow-x:auto;-webkit-overflow-scrolling:touch}
.tw-hint{display:none}
@media(max-width:1080px){
 .hero{grid-template-columns:1fr}.two,.two.wide{grid-template-columns:1fr}
 .kpis{grid-template-columns:repeat(2,1fr)}.rx{grid-template-columns:1fr}
}
@media(max-width:820px){
 .wrap{display:block}
 .side{position:static;width:auto;height:auto;border-right:0;border-bottom:1px solid #E4E9F2;
  padding:16px 0 0}
 .side .sb{padding:0 16px 12px}
 /* 导航压成一行横滑，别在首屏吃掉三行高度 */
 .side nav{display:flex;flex-wrap:nowrap;overflow-x:auto;-webkit-overflow-scrolling:touch;
  gap:6px;padding:0 16px 12px;scrollbar-width:none}
 .side nav::-webkit-scrollbar{display:none}
 .side nav a{flex:0 0 auto;border-left:0;padding:6px 13px;font-size:12.5px;
  border:1px solid #E4E9F2;border-radius:999px;white-space:nowrap}
 .side nav .grp{display:none}.side .sb-foot{display:none}
 .main{padding:18px 14px 44px}
 .card{padding:18px 16px;border-radius:12px}
 .sec h2{font-size:19px;margin:30px 0 4px}
 /* 事实条：flex 会排成参差不齐的阶梯，换成两列网格 + 发丝线 */
 .facts{display:grid;grid-template-columns:1fr 1fr;gap:1px;background:#EEF1F7;
  border:1px solid #EEF1F7;border-radius:10px;margin-top:18px;padding:0;overflow:hidden}
 .facts div{border-left:0;background:#fff;padding:11px 13px}
 .facts div:first-child{padding-left:13px}
 /* 奇数个事实时最后一格独占整行，别在右边留一块空白 */
 .facts div:last-child:nth-child(odd){grid-column:1/-1}
 .facts b{font-size:16px}
 /* 表格：壳内横滑，首列吸边 */
 .tw{margin:0 -16px;padding:0 16px}
 .tw.wide table{min-width:580px}
 .tw th:first-child,.tw td:first-child{position:sticky;left:0;z-index:2;background:#fff;
  box-shadow:1px 0 0 #EEF1F7}
 .tw tr.me td:first-child{background:#F5F8FF}
 .tw-hint{display:block;font-size:11.5px;color:#A9B2C1;margin:0 0 8px}
 /* 表内的横条在手机上是冗余的——旁边就是同一个数字。砍掉条不丢任何数据，
    表宽立刻回到一屏（被引域名表本来差 20px 就要横滑）。堆叠条留着，
    那个没有对应数字，砍了就是丢信息。*/
 .tw .bar{display:none}
 /* 排行榜横滑时，光有名次数字当锚点不够——把品牌列也吸住，
    右滑看综合分和四态条时才知道自己在看谁。*/
 .tw.rank th:nth-child(1),.tw.rank td:nth-child(1){width:44px;min-width:44px;
  padding-left:12px;padding-right:4px;box-shadow:none}
 .tw.rank th:nth-child(2),.tw.rank td:nth-child(2){position:sticky;left:44px;z-index:2;
  background:#fff;box-shadow:1px 0 0 #EEF1F7;white-space:nowrap}
 .tw.rank tr.me td:nth-child(2){background:#F5F8FF}
 .qt p{font-size:12.5px}
 .chain{grid-template-columns:1fr;gap:8px}
 .cn-a{transform:rotate(90deg);height:18px}
 .rmz{grid-template-columns:1fr}
 .unit{grid-template-columns:1fr}
 .tgt{text-align:left}
 .heat th.rh{font-size:11.5px;padding-right:6px}
}
@media(max-width:560px){.kpis{grid-template-columns:1fr}}
@media(max-width:480px){
 .hero h1{font-size:23px}
 .kpi .k-v{font-size:29px}.kpi.sub .k-v{font-size:23px}
 .kpi{padding:15px 16px}
 .verd{padding:16px 18px}.verd .vh{font-size:18px}.verd .vs{font-size:12.5px}
 .chip{font-size:11.5px;padding:3px 9px}
 .rx .r{padding:16px}
}
@media print{.side{display:none}.main{padding:0}body{background:#fff}
 .tw{overflow:visible}.tw table{min-width:0}}
"""


# 热力色阶：7 档 sequential（由 #1659E5 推 OKLab），各份报告共用同一套，
# 别再手搓一版——同一张图颜色对不上，读者会以为数据也对不上。
_HEAT = ("#e2edff", "#bdd5ff", "#96bcff", "#6fa2ff", "#4785ff", "#1f62ee", "#0542c0")


def _heat_i(v, vmax):
    """值 → 色阶档位。按全表最大值归一，不是按 100%——否则整张图全是最浅那一格。"""
    if not vmax or v is None or v <= 0:
        return -1
    q = max(0.0, min(1.0, float(v) / float(vmax)))
    return min(len(_HEAT) - 1, int(q * (len(_HEAT) - 1) + 0.5))


def _heat_cell(v, vmax, tip="", pct=True):
    i = _heat_i(v, vmax)
    bg = _HEAT[i] if i >= 0 else "#F4F6FA"
    fg = "#fff" if i >= 4 else ("#3A4657" if i >= 0 else "#C3CAD6")
    if i < 0:
        body = "—"
    else:
        body = "{:.0f}".format(v * 100) if pct else "{:g}".format(v)
    return '<td><i style="background:{};color:{}" title="{}">{}</i></td>'.format(
        bg, fg, _esc(tip), _esc(body))


def _heat_table(rows, cols, get, me=None, unit="%"):
    """rows: [(行名, 行数据)]，cols: [(列 key, 列名)]，get(行数据, 列key) → 数值或 None。

    unit="%" 时格内按百分比渲染（值是 0~1 的比率），否则原样打计数。
    """
    pct = unit == "%"
    vals = [v for _n, rd in rows for v in
            [get(rd, c[0]) for c in cols] if v is not None]
    vmax = max(vals) if vals else 0
    H = ['<div class="tw"><table class="heat"><thead><tr><th></th>']
    for _k, label in cols:
        H.append("<th>{}</th>".format(_esc(label)))
    H.append("</tr></thead><tbody>")
    for name, rd in rows:
        H.append('<tr><th class="rh{}">{}</th>'.format(
            " me" if name == me else "", _esc(name)))
        for k, label in cols:
            v = get(rd, k)
            H.append(_heat_cell(v, vmax, tip="{} × {}".format(name, label), pct=pct))
        H.append("</tr>")
    H.append("</tbody></table></div>")
    H.append('<div class="heat-lgd"><span>低</span>')
    for c in _HEAT:
        H.append('<i style="background:{}"></i>'.format(c))
    H.append("<span>高　·　格子里是{}，颜色深浅按全表最大值归一</span></div>".format(
        "露出率（%）" if pct else unit))
    return "".join(H)


def _gauge(v, color, size=150):
    """综合得分环形表。纯 SVG，无 JS。"""
    r, cx = size / 2 - 13, size / 2
    c = 2 * 3.14159265 * r
    off = c * (1 - max(0.0, min(100.0, v)) / 100.0)
    return (
        '<svg width="{s}" height="{s}" viewBox="0 0 {s} {s}" role="img" aria-label="综合得分 {v}">'
        '<circle cx="{cx}" cy="{cx}" r="{r:.1f}" fill="none" stroke="#EEF1F7" stroke-width="13"/>'
        '<circle cx="{cx}" cy="{cx}" r="{r:.1f}" fill="none" stroke="{c}" stroke-width="13"'
        ' stroke-linecap="round" stroke-dasharray="{da:.1f}" stroke-dashoffset="{off:.1f}"'
        ' transform="rotate(-90 {cx} {cx})"/>'
        '<text x="{cx}" y="{ty:.0f}" text-anchor="middle" font-size="34" font-weight="900"'
        ' fill="#0E1A33" letter-spacing="-1.5">{v}</text>'
        '<text x="{cx}" y="{ty2:.0f}" text-anchor="middle" font-size="12" font-weight="700"'
        ' fill="#8A94A6">/ 100</text></svg>'
    ).format(s=size, cx=cx, r=r, c=color, da=c, off=off, v=v, ty=cx + 5, ty2=cx + 24)


def _kpi(name, val, cmp_html, how, sub=False):
    """一格指标。sub=True 是第二梯队，字号压小——六个数一样大等于没有重点。"""
    return ('<div class="kpi{}"><div class="k-n">{}</div><div class="k-v">{}</div>'
            '<div class="k-cmp {}">{}</div><div class="k-how">{}</div></div>').format(
        " sub" if sub else "", _esc(name), val, cmp_html[0], cmp_html[1], how)


def _delta(mine, other, label, unit="pt", better_high=True):
    """单次快照没有环比——对照系一律是「行业第一/均值」，绝不虚构上期。"""
    if mine is None or other is None:
        return ("flat", "—")
    d = mine - other
    if abs(d) < 1e-9:
        return ("flat", "与{}持平".format(label))
    good = (d > 0) if better_high else (d < 0)
    arrow = "▲" if d > 0 else "▼"
    return ("up" if good else "dn",
            "{} {:.1f}{} vs {}".format(arrow, abs(d), unit, label))


def _sec(anchor, title, ask):
    return '<div class="sec"><h2 id="{}">{}</h2><div class="ask">{}</div></div>'.format(
        anchor, _esc(title), _esc(ask))


def render(results, links=None):
    """results.json（dict）→ 概览版 HTML 字符串。links: [(文字, url)] 底部互链。"""
    r = _d(results)
    meta = _d(r.get("meta"))
    brand = _s(meta.get("brand"), "本品牌")
    aliases = [a for a in _l(meta.get("aliases")) if a] or [brand]
    metrics = _d(r.get("metrics"))
    nat = _d(_view_natural(metrics))
    wtd = _d(_view_weighted(metrics))
    plats = _platforms(meta)
    questions = _l(r.get("questions"))
    responses = _l(r.get("responses"))
    scores = _l(r.get("scores"))
    comps = [c if isinstance(c, str) else _s(_d(c).get("name"), "")
             for c in _l(r.get("competitors"))]
    comps = [c for c in comps if c and c != brand]

    # 出品方署名：issuer 不给则用默认署名 GEO-Scope（不带 logo）
    iss = _d(meta.get("issuer"))
    iss_name = _s(iss.get("name"), "GEO-Scope")
    default_iss = iss_name == "GEO-Scope"
    iss_tag = _s(iss.get("tagline"), "GEO 测评")
    iss_logo = _s(iss.get("logo"), LOGO_DATA_URI if default_iss else "")
    # issuer.product 是拆解版的抬头，仪表盘不继承它（用 product_board），
    # 否则一张仪表盘顶着「拆解报告」的名字。
    iss_prod = _s(iss.get("product_board"), "GEO 品牌洞察")

    try:
        ins = _d(insights.derive(r))
    except Exception:
        ins = {}
    verd = _d(ins.get("verdict"))

    # ── 排行榜（自然语境口径）──
    def er(x):
        return _num(_d(x).get("exposure_rate")) or 0.0

    # 排行榜按综合分排——侧栏显示的名次、仪表盘的分数、表里的名次必须是同一个口径，
    # 否则表格会出现「第 4 名综合分比第 6 名低」这种一看就像 bug 的行。
    # ── 有效推荐率（v6.2）──
    # 头条指标不能太宽容：露出率只回答「有没有被提到」，名单填充也算——实测曾出现
    # 76.6% 的露出里有 30.8 个百分点是「提到了但没推荐」的中性列举。品牌要的是被推荐。
    # 有效推荐率 = 提及且推荐值≥0.60 的回答 ÷ 全部自然语境回答，数据早在 outcomes 里。
    # 必须在排行榜排序之前算好——综合分的口碑项已经改用它。
    outc = _d(_d(metrics.get("outcomes")).get("natural"))

    def _eff(name):
        d = _d(outc.get(name))
        n = _int(d.get("n"), 0)
        return (_int(d.get("提及·推荐"), 0) / n) if n else None

    def _sc(name, row):
        return _score(row, _eff(name))

    board = sorted(nat.items(), key=lambda kv: (-_sc(kv[0], kv[1])[0], -er(kv[1])))
    names = [k for k, _ in board]
    my_pos = names.index(brand) + 1 if brand in names else len(names)
    mine = _d(nat.get(brand))
    my_er = er(mine)
    my_rank = _num(mine.get("avg_rank"))
    my_rec = _num(mine.get("avg_recommend"))
    # 各 KPI 的对照系分别取该指标自己的头名——拿露出率去比一个位次冠军是驴唇不对马嘴
    by_er = sorted(nat.items(), key=lambda kv: -er(kv[1]))
    er_lead = by_er[0][0] if by_er else brand
    ref_name = (by_er[1][0] if er_lead == brand and len(by_er) > 1 else er_lead)
    ref_er = er(_d(nat.get(ref_name)))
    ref_label = ("露出第二「{}」".format(ref_name) if er_lead == brand
                 else "露出第一「{}」".format(ref_name))
    ranked = [(n, _num(_d(v).get("avg_rank"))) for n, v in nat.items()
              if _num(_d(v).get("avg_rank")) and er(v) >= 0.02]
    ranked.sort(key=lambda x: x[1])
    rk_ref = next((x for x in ranked if x[0] != brand), None)
    avg_er = (sum(er(v) for v in nat.values()) / len(nat)) if nat else 0.0

    total, parts = _sc(brand, mine)
    grade, gcolor = _grade(total)
    # 仪表盘旁边的锚点用**综合榜**的头名（我第一时换第二名），跟侧栏名次同源
    peer = next((n for n, _v in board if n != brand), None)
    peer_total = _sc(peer, _d(nat.get(peer)))[0] if peer else None
    peer_label = "第二名「{}」".format(peer) if my_pos == 1 else "第一名「{}」".format(peer)

    # ── 结局四态 ──
    l4o = _d(_d(metrics.get("outcomes")).get("l4"))

    # ── 头名率：被提及的回答里排第一位的比例（逐条数 position）──
    nat_ids = {_s(_d(q).get("id"), "") for q in questions
               if _s(_d(q).get("tier"), "") in ("L1", "L2", "L3")}
    n_men = n_top1 = 0
    for x in responses:
        xd = _d(x)
        if _s(xd.get("question_id"), "") not in nat_ids or not xd.get("mentioned"):
            continue
        n_men += 1
        if _int(xd.get("position"), 0) == 1:
            n_top1 += 1
    top1_rate = (n_top1 / n_men) if n_men else None

    my_eff = _eff(brand)
    eff_rivals = [(n, _eff(n)) for n in nat if n != brand]
    eff_rivals = [(n, v) for n, v in eff_rivals if v is not None]
    eff_rivals.sort(key=lambda kv: -kv[1])
    eff_best = eff_rivals[0] if eff_rivals else None

    # ── L4 点名可见度 ──
    l4_row = _d(_d(_d(metrics.get("by_tier")).get("L4")).get(brand))
    l4_er = _num(l4_row.get("exposure_rate"))

    # ── 被引页面与信源 ──
    # 域名一律走 sources.domain_of（可注册主域 + 公共后缀表），别在这儿手搓前缀剥离。
    # v6.0 初版自己写了个「只剥 www./m./k.」的版本，结果什么值得买被拆成 7 个子域
    # （post.m.smzdm.com 42 + post.smzdm.com 37 + smzdm.com 20 + …= 110），
    # 每一片都小于 youtube.com 的 51，榜首就成了 youtube——而同一份报告里
    # 病因链那节走的是正确聚合，写着 smzdm.com 110。同页两个口径打架，最伤可信度。
    self_keys = [a.lower() for a in aliases if re.fullmatch(r"[a-z0-9.\-]{4,}", str(a).lower())]
    site_name = {}
    full_host = {}   # 主域 → 样本 URL 的完整主机名，只用来判类型
    cites = collections.Counter()
    for cl in _l(_d(r.get("sources")).get("clusters")):
        cd = _d(cl)
        dom = _s(cd.get("domain"), "")
        if not dom or dom == "—":
            continue
        cites[dom] += _int(cd.get("count"), 0)
        site_name[dom] = _s(cd.get("site"), dom)
        # 聚到主域后子域信息就没了，而分类要靠它：apps.apple.com 是应用商店，
        # apple.com 不是。拿样本 URL 的完整主机名去判类型，计数仍按主域。
        for su in _l(cd.get("sample_urls"))[:1]:
            u = _s(su, "")
            if "://" in u:
                full_host[dom] = u.split("/")[2].lower()
    my_pages = set()
    for x in responses:
        xd = _d(x)
        hit = bool(xd.get("mentioned"))
        for c in _l(xd.get("citations")):
            u = _s(_d(c).get("url"), "")
            if "://" not in u:
                continue
            if not cites:  # sources.clusters 缺席时的兜底，仍走同一个归并函数
                d = sources.domain_of(u)
                if d:
                    cites[d] += 1
            if hit:
                my_pages.add(u)

    H = []
    A = H.append
    A('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">')
    A('<meta name="viewport" content="width=device-width,initial-scale=1">')
    A("<title>{} · {}｜{}</title>".format(_esc(brand), _esc(iss_prod), _esc(iss_name)))
    A("<style>{}</style></head><body><div class=wrap>".format(_CSS))

    # ── 左导航 ──
    # 三大模块：
    #   一 数据——只管口径清晰、好找、有先后关系，不放业务话术
    #   二 现状分析——分场景讲清楚我们怎么出的题、对手在做什么，焦虑在这儿制造
    #   三 后续推荐——每条建议挂回上面某一块具体数据
    NAV = [("grp", "一 · 数据"), ("#top", "品牌概览"), ("#kpi", "核心指标"),
           ("#board", "品牌排行榜"), ("#platform", "各平台表现"),
           ("#heat", "品牌 × 平台矩阵"), ("#words", "逐词表现"),
           ("#source", "信源数据"), ("#query", "检索词数据"),
           ("grp", "二 · 现状分析"), ("#qbank", "题是怎么出的"),
           ("#scene", "分场景胜负"), ("#rival", "竞品在做什么"),
           ("#chain", "问题出在哪一环"), ("#voice", "AI 怎么说你"),
           ("grp", "三 · 后续推荐"), ("#next", "优先做这三件"),
           ("#plan", "完整优化清单"),
           ("grp", "附录"), ("#evidence", "全量证据"), ("#method", "方法与口径")]
    A('<aside class=side><div class=sb>')
    A('<div class="sb-name">{}</div>'.format(_esc(brand)))
    A('<div class="sb-kind">{}</div>'.format(_esc(iss_prod)))
    A('<div class="sb-score"><b style="color:{}">{}</b><i>/100 · {}</i>'
      "<span>行业第 {} 名 / 共 {} 家</span></div>".format(
          gcolor, total, grade, my_pos, len(names) or 1))
    A("</div><nav>")
    for href, txt in NAV:
        if href == "grp":
            A('<div class="grp">{}</div>'.format(_esc(txt)))
        else:
            A('<a href="{}">{}</a>'.format(href, _esc(txt)))
    A("</nav>")
    A('<div class="sb-foot">{}<br>实测 {}</div>'.format(
        _esc(iss_name + " · " + iss_tag), _esc(_s(meta.get("collected_end"), ""))[:10]))
    A("</aside><main class=main>")

    # ══ S1 品牌概览 ══
    A(_sec("top", "品牌概览", "你在 AI 里现在是什么水平——一屏看完。"))
    A('<div class="card"><div class="hero"><div>')
    A("<h1>{}</h1>".format(_esc(brand)))
    A('<div class="h-ind">{}</div>'.format(_esc(_s(meta.get("industry"), "—"))))
    A('<div style="font-size:12px;color:#8A94A6;margin-bottom:5px">同场竞技的对手</div>')
    A('<div class="chips"><span class="chip me">{}</span>{}</div>'.format(
        _esc(brand), "".join('<span class="chip">{}</span>'.format(_esc(c)) for c in comps)))
    A('</div><div class="gauge">')
    A(_gauge(total, gcolor))
    A('<div class="g-cap"><b>GEO 综合得分</b>　档位：<b style="color:{}">{}</b></div>'.format(gcolor, grade))
    A('<div class="g-cap">心智 {:.1f} + 位次 {:.1f} + 口碑 {:.1f}</div>'.format(*parts))
    if peer_total is not None:
        A('<div class="g-cap">{}：{}</div>'.format(_esc(peer_label), peer_total))
    A("</div></div>")
    A('<div class="facts">')
    for b, s in [(str(len(plats)), "个 AI 平台"), (str(len(questions)), "道题"),
                 (str(_int(meta.get("n_calls"), len(responses))), "次真实调用"),
                 (str(len(cites)), "个被引域名"),
                 (_s(meta.get("collected_end"), "—")[:10], "实测完成日")]:
        A("<div><b>{}</b><span>{}</span></div>".format(_esc(b), _esc(s)))
    A("</div></div>")

    if verd.get("headline"):
        A('<div class="verd"><div class="vi">结论</div>')
        A('<div class="vh">{}</div>'.format(_esc(_s(verd.get("headline")))))
        A('<div class="vs">{}</div>'.format(_esc(_s(verd.get("sub"), ""))))
        A("</div>")

    # ══ S2 核心指标 ══
    A(_sec("kpi", "核心指标",
           "按用户漏斗排序：先看有没有你（露出），再看是不是你（头名），"
           "最后看推不推荐你（有效推荐）。每格下面是口径——分子、分母、阈值。"))
    A('<div class="kpis">')
    A(_kpi("自然露出率", _pct(my_er),
           _delta(my_er * 100, ref_er * 100, ref_label),
           "分子＝提到你的回答数，分母＝L1–L3 自然语境回答总数（不含点名题）。"
           "提到即计入，不看褒贬。"))
    A(_kpi("平均出场位次", "{:.2f}".format(my_rank) if my_rank else "—",
           _delta(my_rank, rk_ref[1] if rk_ref else None,
                  "位次最好的「{}」".format(rk_ref[0]) if rk_ref else "对手",
                  unit="位", better_high=False),
           "被提到时你在答案里的出场序号，取平均。1.00 = 每次都第一个出现。"
           "只在被提到的样本里算。"))
    A(_kpi("有效推荐率", _pct(my_eff),
           _delta((my_eff or 0) * 100, (eff_best[1] * 100) if eff_best else None,
                  "最强对手「{}」".format(eff_best[0]) if eff_best else "对手"),
           "分子＝提到你<b>且推荐值 ≥0.60</b> 的回答数，分母同露出率。"
           "与露出率的差＝被列出但没被推荐的部分。"))
    rec_state = ("up", "▲ 已过 0.60 推荐线") if (my_rec or 0) >= RECOMMEND_LINE else (
        "dn", "▼ 未过 0.60 推荐线")
    A(_kpi("推荐值", _rec(my_rec), rec_state,
           "0~1，裁判模型逐条读原文打分后取平均，每分带引文。"
           "<b>只在已被提到的样本里算</b>，所以恒高于有效推荐率。",
           sub=True))
    A(_kpi("头名率", _pct(top1_rate),
           ("flat", "{} / {} 条提及里排第一".format(n_top1, n_men)),
           "分子＝你排在首位的回答数，分母＝提到你的回答数（{}/{}）。".format(n_top1, n_men) + "\n           "
           "注意分母不是全部回答。", sub=True))
    A(_kpi("点名可见度", _pct(l4_er),
           ("flat", "用户直接问「{}怎么样」".format(brand)),
           "分子＝L4 点名题里答出内容的回答数，分母＝L4 回答总数。"
           "与上面几项口径独立，不进综合分。", sub=True))
    A("</div>")
    if my_eff is not None and my_er and my_er > my_eff:
        gap = (my_er - my_eff) * 100
        A('<div style="background:#FFF9F2;border:1px solid #FFE2C2;border-radius:12px;'
          'padding:14px 18px;margin-top:14px;font-size:13px;line-height:1.8;color:#7A4A08">'
          "<b>被提到 ≠ 被推荐，中间差了 {:.1f} 个百分点。</b>"
          "AI 在 {} 的自然提问里提到你，但真正给出推荐的只有 {}——"
          "剩下这 {:.1f} 个点里，你是被当成名单里的一项客观列出来的，"
          "用户看完不会因此选你。<b>这段差距才是 GEO 最直接的增量空间</b>："
          "同样的露出，把中性列举变成带理由的推荐，不需要新增一次曝光。</div>".format(
              gap, _pct(my_er), _pct(my_eff), gap))

    # ══ S3 排行榜 ══
    A(_sec("board", "品牌排行榜",
           "同一批题、同一批模型下，你和对手谁被 AI 想起得更多。口径＝自然语境（用户不点名任何品牌）。"))
    A('<div class="card"><div class="tw-hint">← 左右滑动看完整表格</div><div class="tw wide rank"><table><thead><tr>'
      "<th>综合名次</th><th>品牌</th><th>自然露出率</th><th class=num>有效推荐率</th>"
      "<th class=num>平均位次</th><th class=num>推荐值</th><th class=num>综合分</th>"
      "<th>被问到时的三种结局</th>"
      "</tr></thead><tbody>")
    mx = max([er(v) for _, v in board] + [0.01])
    for i, (n, row) in enumerate(board, 1):
        me = n == brand
        e, rk, rc = er(row), _num(_d(row).get("avg_rank")), _num(_d(row).get("avg_recommend"))
        sc = _sc(n, row)[0]
        o = _d(outc.get(n))
        tot = _int(o.get("n"), 0)
        A('<tr class="{}"><td class=num><b>{}</b></td><td><b>{}</b>{}</td>'.format(
            "me" if me else "", i, _esc(n), '　<span class="pill n">你</span>' if me else ""))
        A('<td><div style="display:flex;align-items:center;gap:9px">'
          '<div class=bar style="flex:1"><i class="{}" style="width:{:.1f}%"></i></div>'
          '<b style="font-variant-numeric:tabular-nums">{}</b></div></td>'.format(
              "" if me else "o", e / mx * 100, _pct(e)))
        ev = _eff(n)
        A('<td class=num><b style="color:{}">{}</b></td>'.format(
            "#1659E5" if me else "#3A4657", _pct(ev)))
        A('<td class=num>{}</td><td class=num>{}</td><td class=num><b>{}</b></td>'.format(
            "{:.2f}".format(rk) if rk else "—", _rec(rc), sc))
        if tot:
            miss = _int(o.get("未露出"), 0)
            nor = _int(o.get("提及·未推荐"), 0)
            rec = _int(o.get("提及·推荐"), 0)
            A('<td><div class=stk>')
            for cls, v in (("s-miss", miss), ("s-norec", nor), ("s-rec", rec)):
                if v:
                    A('<span class="{}" style="width:{:.1f}%">{}</span>'.format(
                        cls, v / tot * 100, v if v / tot > 0.09 else ""))
            A("</div></td>")
        else:
            A("<td>—</td>")
        A("</tr>")
    A("</tbody></table></div>")
    A('<div class=lgd><span><i class=s-miss style="background:#DCE2EC"></i>压根没提到</span>'
      '<span><i style="background:#FFB765"></i>提到了但没推荐（&lt;0.60）</span>'
      '<span><i style="background:#1659E5"></i>提到并推荐（≥0.60）</span></div>')
    A('<div style="font-size:12px;color:#8A94A6;margin-top:12px;border-top:1px dashed #E9EDF5;padding-top:9px">'
      "<b>综合分怎么算的：</b>心智 40 分 × 自然露出率 ＋ 位次 30 分 × 位次分"
      "（第 1 位＝满分，第 5 位及以后＝0）＋ 口碑 30 分 × <b>有效推荐率</b>。"
      "口碑项用有效推荐率而不是推荐值——推荐值只在「已经被提到」的样本里取平均，"
      "天然偏高；换成有效推荐率后，名单填充式的露出不再给总分贡献口碑分。"
      "位次只在被提到时才存在，所以<b>露出率不足 {:.0f}% 时位次分按露出率折算</b>"
      "——一百次里只被想起一次、但那一次排第一，不能算强。"
      "三项都是本轮实测值，没有主观加权，换任何一家品牌套同一公式。</div>".format(
          CONF_FLOOR * 100))
    A("</div>")

    # ══ S4 各平台 ══
    A(_sec("platform", "各平台表现",
           "同一道题，不同 AI 给的答案差别很大。这张表告诉你该先攻哪个平台。"))
    natp = _d(_d(metrics.get("natural")).get("by_platform")) or _d(metrics.get("by_platform"))
    plabel = {p["tag"]: p["label"] for p in plats}
    pweb = {p["tag"]: p.get("web_search", True) for p in plats}
    pw = {p["tag"]: p.get("weight") for p in plats}
    # 检索痕迹分三档：能看到检索词 / 只看到引用（搜了但接口不回传检索词）/ 两样都没有。
    # 不能把「没回传检索词」写成「没检索」——GLM、Perplexity 引用上千条却零检索词，
    # 那是接口不吐，不是没搜。报告写错这一格，客户照着它砍投放就是我们的锅。
    pcite = collections.Counter()
    pquery = collections.Counter()
    for x in responses:
        xd = _d(x)
        t = _s(xd.get("platform_tag"), "")
        pcite[t] += len(_l(xd.get("citations")))
        pquery[t] += len(_l(xd.get("search_queries")))
    rows = sorted(natp.items(), key=lambda kv: -er(_d(kv[1]).get(brand)))
    A('<div class="card"><div class="tw-hint">← 左右滑动看完整表格</div><div class="tw wide"><table><thead><tr>'
      "<th>AI 平台</th>"
      "<th>你的自然露出率</th><th class=num>平均位次</th><th class=num>推荐值</th>"
      "<th>这个平台第一名是谁</th><th class=num>样本</th></tr></thead><tbody>")
    unknown = []
    for tag, dd in rows:
        d = _d(dd)
        mrow = _d(d.get(brand))
        e = er(mrow)
        rk = _num(mrow.get("avg_rank"))
        rc = _num(mrow.get("avg_recommend"))
        lb = sorted(d.items(), key=lambda kv: -er(kv[1]))
        top = lb[0][0] if lb else "—"
        web = pweb.get(tag, True)
        # 「答题方式」那一列不展示。联网检索 / 参数记忆 是采集侧的
        # 采集分层，客户看这张表只想知道「哪个平台弱、先攻谁」，多一列徽章只是噪音；
        # 这个区分仍保留在折叠口径区里，作为背景交代。
        if web and not pquery[tag] and not pcite[tag]:
            unknown.append(plabel.get(tag, tag))
        A("<tr><td><b>{}</b>{}</td>".format(
            _esc(plabel.get(tag, tag)),
            '<div style="font-size:11px;color:#A9B2C1">权重 {:.0f}%</div>'.format(
                (pw.get(tag) or 0) * 100) if pw.get(tag) else ""))
        # 强弱不用红绿灯，用同一根蓝条的长短 + 弱项转琥珀：颜色只承担「你 / 该动手」两种语义
        A('<td><div style="display:flex;align-items:center;gap:9px">'
          '<div class=bar style="flex:1"><i class="{}" style="width:{:.1f}%"></i></div>'
          '<b style="font-variant-numeric:tabular-nums;min-width:46px;text-align:right;color:{}">'
          "{}</b></div></td>".format(
              "" if e >= 0.5 else "gap", e * 100,
              "#0E1A33" if e >= 0.5 else "#C2620A", _pct(e)))
        A('<td class=num>{}</td><td class=num>{}</td><td>{}{}</td><td class=num>{}</td></tr>'.format(
            "{:.2f}".format(rk) if rk else "—", _rec(rc),
            _esc(top), "" if top != brand else "　<b style='color:#1659E5'>（你）</b>",
            _int(mrow.get("n"), 0)))
    A("</tbody></table></div>")
    A('<div style="font-size:12px;color:#8A94A6;margin-top:11px;border-top:1px dashed #E9EDF5;padding-top:9px">'
      "权重＝各平台在加权口径里的占比，按国内实际使用量分配；"
      "分平台明细永久保留，任何一行都能单独复算。</div></div>")

    # ══ S3b 热力矩阵：品牌 × 平台 ══
    # 概览版初版把这张图砍了，只留「你最强/你输给谁」两句话——品牌方真正要看的
    # 「我在哪个模型上被谁压着」全没了。密度不是问题，无序才是：矩阵放在排行榜之后、
    # 平台表之前，先给全景色块，再给逐行数字。
    natp0 = _d(_d(metrics.get("natural")).get("by_platform")) or _d(metrics.get("by_platform"))
    plabel0 = {p["tag"]: p["label"] for p in plats}
    if natp0 and len(board) > 1:
        cols = [(t, plabel0.get(t, t)) for t in natp0]
        hrows = [(n, n) for n, _v in board[:8]]
        A(_sec("heat", "品牌 × 平台矩阵",
               "一张表看完全部对手 × 全部平台。颜色越深＝在那个模型里被提得越多；"
               "找你那一行最浅的格子，那就是最该补的缺口。"))
        A('<div class="card">')
        A(_heat_table(hrows, cols,
                      lambda name, tag: (_num(_d(_d(natp0.get(tag)).get(name)).get("exposure_rate"))),
                      me=brand))
        A("</div>")

    # ══ S5c 逐词表现 ══
    # 客户拿到报告的第一个动作就是「那到底哪个词行、哪个词不行」——尤其外包商
    # 拿词包来对数的时候。总榜和场景榜都回答不了这个，只有逐题铺开才行。
    # 排序按露出率升序：最该修的排最前面，不用翻。
    q_by_id = {_s(_d(q).get("id"), ""): _d(q) for q in questions}
    rec_by_rid = {_s(_d(sc).get("response_id"), ""): _d(sc).get("recommend_value")
                  for sc in scores}
    per_q = {}
    for x in responses:
        xd = _d(x)
        qid = _s(xd.get("question_id"), "")
        if qid not in q_by_id:
            continue
        st = per_q.setdefault(qid, {"n": 0, "hit": 0, "eff": 0, "rank": [],
                                    "rec": [], "top": collections.Counter()})
        st["n"] += 1
        if xd.get("mentioned"):
            st["hit"] += 1
            # 有效推荐＝这条回答既提到你、推荐值又过线。逐词也要给这个数：
            # 「怎么找维修师傅」露出 57%、有效推荐 7%——露出高推荐低才是最亏的词，
            # AI 已经想起你了，却没给用户选你的理由。只看露出率完全看不出这一层。
            if (_num(rec_by_rid.get(_s(xd.get("id"), ""))) or -1) >= RECOMMEND_LINE:
                st["eff"] += 1
            pos = _int(xd.get("position"), 0)
            if pos:
                st["rank"].append(pos)
        order = [str(b) for b in _l(xd.get("brand_order")) if b]
        if order:
            st["top"][order[0]] += 1
    rec_by_q = collections.defaultdict(list)
    rid2qid = {_s(_d(x).get("id"), ""): _s(_d(x).get("question_id"), "") for x in responses}
    for sc in scores:
        v = _num(_d(sc).get("recommend_value"))
        qid = rid2qid.get(_s(_d(sc).get("response_id"), ""))
        if qid and v is not None:
            rec_by_q[qid].append(v)

    rows_q = []
    for qid, st in per_q.items():
        q = q_by_id[qid]
        tier = _s(q.get("tier"), "")
        rate = st["hit"] / st["n"] if st["n"] else 0.0
        recs = rec_by_q.get(qid) or []
        rows_q.append({
            "text": _s(q.get("text"), ""), "tier": tier,
            "track": _s(q.get("track"), ""), "origin": _s(q.get("origin_subject"), ""),
            "rate": rate, "hit": st["hit"], "n": st["n"],
            "eff": (st["eff"] / st["n"]) if st["n"] else 0.0, "effn": st["eff"],
            "rank": (sum(st["rank"]) / len(st["rank"])) if st["rank"] else None,
            "rec": (sum(recs) / len(recs)) if recs else None,
            "top": (st["top"].most_common(1)[0][0] if st["top"] else "—"),
        })
    # 排序主键换成有效推荐率——「该先修哪个词」的答案是它，不是露出率
    nat_rows = sorted([r_ for r_ in rows_q if r_["tier"] != "L4"],
                      key=lambda v: (v["eff"], v["rate"], v["text"]))
    if nat_rows:
        zero = [r_ for r_ in nat_rows if r_["hit"] == 0]
        dead = [r_ for r_ in nat_rows if r_["hit"] > 0 and r_["effn"] == 0]
        full = [r_ for r_ in nat_rows if r_["eff"] >= 0.999]
        waste = sorted(nat_rows, key=lambda v: -(v["rate"] - v["eff"]))[:1]
        has_origin = any(r_["origin"] and r_["origin"] != "—" for r_ in nat_rows)
        A(_sec("words", "逐词表现：哪个词行、哪个词不行",
               "总榜和场景榜都回答不了「具体哪个词不行」。这张表按<b>有效推荐率</b>从低到高铺开，"
               "排最前面的就是最该先修的词。"))
        A('<div class="card">')
        A('<div style="font-size:13px;color:#5B6779;line-height:1.85;margin-bottom:14px">'
          "本轮自然语境共 <b>{}</b> 个词。<b style=\"color:#C2620A\">{} 个词一次都没露出</b>；"
          "<b style=\"color:#C2620A\">{} 个词露出了、却一次推荐都没拿到</b>；"
          "<b style=\"color:#1659E5\">{} 个词全平台都拿到推荐</b>。</div>".format(
              len(nat_rows), len(zero), len(dead), len(full)))
        if waste and (waste[0]["rate"] - waste[0]["eff"]) > 0.15:
            w = waste[0]
            A('<div style="background:#FFF9F2;border:1px solid #FFE2C2;border-radius:10px;'
              'padding:12px 15px;font-size:12.5px;line-height:1.8;color:#7A4A08;margin-bottom:14px">'
              "<b>最亏的一个词：「{}」。</b>{} 的回答里 AI 都提到了你，"
              "但只有 {} 真的推荐了你——中间 {:.0f} 个百分点是白露出。"
              "这类词不用再买曝光，缺的是一篇能让 AI 有理由推荐你的内容。</div>".format(
                  _esc(w["text"][:40]), _pct(w["rate"]), _pct(w["eff"]),
                  (w["rate"] - w["eff"]) * 100))
        A('<div class="tw-hint">← 左右滑动看完整表格</div><div class="tw wide">')
        A("<table><thead><tr><th>词 / 问法</th><th>层</th><th>有效推荐率</th><th>露出率</th>"
          "<th class=num>平均位次</th><th class=num>推荐值</th><th>这道题谁被排第一</th>"
          + ("<th>出题视角</th>" if has_origin else "") + "</tr></thead><tbody>")
        for r_ in nat_rows:
            ecls = "o" if r_["eff"] < 0.34 else ("n" if r_["eff"] < 0.67 else "b")
            A('<tr><td style="max-width:400px;white-space:normal;line-height:1.6">{}</td>'
              '<td><span class="pill n">{}</span></td>'
              '<td><span class="pill {}">{}</span>'
              '<span style="color:#A9B2C1;font-size:11.5px;margin-left:6px">{}/{}</span></td>'
              '<td style="color:#8A94A6;font-variant-numeric:tabular-nums">{}</td>'
              '<td class=num>{}</td><td class=num>{}</td><td>{}</td>{}</tr>'.format(
                  _esc(r_["text"]), _esc(r_["tier"]), ecls, _pct(r_["eff"]),
                  r_["effn"], r_["n"], _pct(r_["rate"]),
                  "{:.2f}".format(r_["rank"]) if r_["rank"] else "—",
                  _rec(r_["rec"]),
                  ("<b style='color:#1659E5'>{}</b>".format(_esc(r_["top"]))
                   if r_["top"] == brand else _esc(r_["top"])),
                  "<td style='font-size:12px;color:#8A94A6'>{}</td>".format(_esc(r_["origin"]))
                  if has_origin else ""))
        A("</tbody></table></div>")
        A('<div style="font-size:12px;color:#8A94A6;margin-top:11px;border-top:1px dashed #E9EDF5;'
          'padding-top:9px">有效推荐率＝这道题的 {} 次回答里，有几次既提到你、又真的推荐了你'
          "（分母写在百分比右边）；露出率只算「有没有提到」，所以永远大于等于它。"
          "「谁被排第一」＝该题各平台答案里最常排在首位的主体——它就是这个词当前的持有者。"
          "{}</div>".format(
              (nat_rows[0]["n"] if nat_rows else len(plats)),
              "「出题视角」＝这道题是站在谁的生态位上想出来的，用于核查题库偏向。"
              if has_origin else ""))
        A("</div>")

    # ══ S7 引用来源 ══
    A(_sec("source", "信源数据",
           "AI 这一轮实际读过哪些站、你的自有域占多少。后续推荐里「补哪个信源」直接对着这张表。"))
    by_type = collections.Counter()
    for h, c in cites.items():
        by_type[_src_type(full_host.get(h, h), self_keys)] += c
    tot_c = sum(by_type.values()) or 1
    A('<div class="two wide">')
    A('<div class="card"><div style="font-size:14px;font-weight:800;margin-bottom:10px">'
      "被引最多的域名 TOP 8</div><div class=\"tw\"><table><thead><tr><th>域名</th><th>类型</th>"
      "<th>被引次数</th></tr></thead><tbody>")
    mxc = max([c for _h, c in cites.most_common(8)] + [1])
    for h, c in cites.most_common(8):
        t = _src_type(full_host.get(h, h), self_keys)
        own = t == "品牌自有域"
        label = site_name.get(h, h)
        label = h if label == h else "{}（{}）".format(label, h)
        A('<tr class="{}"><td><b>{}</b></td><td><span class="pill {}">{}</span></td>'
          '<td><div style="display:flex;align-items:center;gap:9px">'
          '<div class=bar style="flex:1"><i class="{}" style="width:{:.1f}%"></i></div>'
          '<b style="font-variant-numeric:tabular-nums;min-width:34px;text-align:right">{}</b>'
          "</div></td></tr>".format(
              "me" if own else "", _esc(label), "b" if own else "n", _esc(t),
              "" if own else "o", c / mxc * 100, c))
    A("</tbody></table></div></div>")
    A('<div class="card"><div style="font-size:14px;font-weight:800;margin-bottom:10px">'
      "信源类型占比</div>")
    for t, c in by_type.most_common(8):
        own = t == "品牌自有域"
        A('<div style="display:flex;align-items:center;gap:10px;margin-bottom:9px">'
          '<div style="flex:0 0 88px;font-size:12.5px;{}">{}</div>'
          '<div class=bar style="flex:1"><i class="{}" style="width:{:.1f}%"></i></div>'
          '<b style="font-size:12.5px;font-variant-numeric:tabular-nums;min-width:44px;text-align:right">{:.1f}%</b>'
          "</div>".format("font-weight:800;color:#1659E5" if own else "",
                          _esc(t), "" if own else "o", c / tot_c * 100, c / tot_c * 100))
    own_share = by_type.get("品牌自有域", 0) / tot_c
    A('<div style="font-size:12.5px;color:#5B6779;line-height:1.75;margin-top:12px;'
      'border-top:1px dashed #E9EDF5;padding-top:9px">'
      "你的<b>自有域名</b>只占被引用总量的 <b>{:.1f}%</b>——"
      "剩下 {:.1f}% 的话语权在别人的站上。GEO 的核心工作就是把这个比例挪回来，"
      "以及在挪不动的第三方站上留下正确的说法。</div>".format(
          own_share * 100, (1 - own_share) * 100))
    A("</div></div>")

    # 信源 × 品牌矩阵已搬到「竞品在做什么」——那儿才是它该待的地方（对手动作），
    # 数据模块只留纯口径的域名表与类型占比。
    dmx = []
    if dmx:
        dbrands = [brand] + [c for c in comps][:4]
        A('<div class="card"><div style="font-size:14px;font-weight:800;margin-bottom:3px">'
          "同一个站，AI 从它那儿读到了谁</div>")
        A('<div style="font-size:12px;color:#8A94A6;margin-bottom:12px">'
          "行＝被引最多的站，列＝各品牌在该站被引页面里同场出现的次数。"
          "<b>你那一列是空格、对手却有数字的行，就是还没上桌的阵地。</b>"
          "口径：自然语境（L1–L3），点名题的引用已剔除。</div>")
        A(_heat_table(
            [("{}（被引 {}）".format(_s(_d(d).get("site") or _d(d).get("domain")),
                                  _int(_d(d).get("citations"), 0)), _d(d))
             for d in dmx[:8]],
            [(n, n) for n in dbrands],
            lambda dd, name: (_d(dd.get("per_brand")).get(name) or None),
            me=None, unit="共现次数"))
        A("</div>")

    # ══ S6b AI 实际拿什么词去搜 ══
    # 这一节回答客户最常问的「我该优化哪些词」。要害是：AI 不会照抄用户的话，
    # 它自己改写。实测一轮 267 条真实检索词里只有 1 条和词包逐字相同——
    # 外包商按词包投放，AI 却按改写后的词去搜，两边数据对不上就是这么来的。
    real_q = []
    for x in responses:
        xd = _d(x)
        if _s(xd.get("question_id"), "") in nat_ids:
            real_q += [str(s) for s in _l(xd.get("search_queries")) if s]
    if real_q:
        qtexts = [_s(_d(q).get("text"), "").strip() for q in questions]
        exact = sum(1 for s in real_q if s.strip() in qtexts)
        yr = sum(1 for s in real_q if re.search(r"20[2-9]\d", s))
        cmpw = ("排行", "排名", "对比", "哪个好", "推荐", "口碑", "测评", "十大", "前十")
        cmpn = sum(1 for s in real_q if any(w in s for w in cmpw))
        terms = [(_s(_d(t).get("term"), ""), _int(_d(t).get("count"), 0))
                 for t in _l(_d(r.get("search_behavior")).get("top_terms"))]
        terms = [t for t in terms if t[0]][:12]
        A(_sec("query", "检索词数据",
               "AI 答题前自己造的检索词。它搜什么，你的内容标题就得长什么样——后续推荐里「按什么词形铺内容」对着这张表。"))
        A('<div class="two wide"><div class="card">')
        A('<div style="font-size:14px;font-weight:800;margin-bottom:10px">AI 高频检索词 TOP {}</div>'.format(
            len(terms)))
        if terms:
            mxt = max(c for _t, c in terms) or 1
            for t, c in terms:
                own = any(a in t for a in aliases)
                A('<div style="display:flex;align-items:center;gap:10px;margin-bottom:7px">'
                  '<div style="flex:0 0 150px;font-size:12.5px;{}">{}</div>'
                  '<div class=bar style="flex:1"><i class="{}" style="width:{:.1f}%"></i></div>'
                  '<b style="font-size:12.5px;font-variant-numeric:tabular-nums;min-width:34px;'
                  'text-align:right">{}</b></div>'.format(
                      "font-weight:800;color:#1659E5" if own else "color:#3A4657",
                      _esc(t), "" if own else "o", c / mxt * 100, c))
        else:
            A('<div style="font-size:13px;color:#8A94A6">本轮各平台均未回传检索词明细。</div>')
        A("</div><div class=card>")
        A('<div style="font-size:14px;font-weight:800;margin-bottom:10px">'
          "AI 改写了多少</div>")
        for lab, v, tot, note in [
            ("和题面逐字相同", exact, len(real_q), "AI 原样照搬用户问法的比例"),
            ("自己加了年份", yr, len(real_q), "「2026」这类时效词——所以旧内容会被跳过"),
            ("自己加了比较词", cmpn, len(real_q), "排行/对比/口碑/十大——它在主动找横评稿")]:
            A('<div style="margin-bottom:13px">'
              '<div style="display:flex;justify-content:space-between;align-items:baseline">'
              '<span style="font-size:12.5px;color:#3A4657">{}</span>'
              '<b style="font-size:15px">{:.0f}%<span style="font-size:11.5px;color:#B4BCC9;'
              'font-weight:600"> {}/{}</span></b></div>'
              '<div class=bar style="margin-top:5px"><i style="width:{:.1f}%"></i></div>'
              '<div style="font-size:11.5px;color:#A9B2C1;margin-top:4px">{}</div></div>'.format(
                  _esc(lab), v / max(tot, 1) * 100, v, tot, v / max(tot, 1) * 100, _esc(note)))
        A('<div style="font-size:12.5px;color:#5B6779;line-height:1.75;border-top:1px dashed '
          '#E9EDF5;padding-top:9px">共采到 <b>{}</b> 条 AI 真实检索词（仅统计会回传检索词的平台）。'
          "只按你自己的词表去铺内容会漏掉大部分真实检索——要按 AI 改写后的词形去铺。</div>".format(
              len(real_q)))
        A("</div></div>")

    # ══ S4b 题是怎么出的（现状分析开篇）══
    # 客户看现状之前必须先信题库。方法原来埋在最底下的折叠区，等于让人先看结论
    # 再补信任——顺序反了。这里给的是本轮的真实结构，不是方法论宣传。
    tiers_n = collections.Counter(_s(_d(q).get("tier"), "?") for q in questions)
    origins_n = collections.Counter(_s(_d(q).get("origin_subject"), "")
                                    for q in questions if _s(_d(q).get("origin_subject"), ""))
    A(_sec("qbank", "题是怎么出的",
           "下面所有结论都建立在这批题上，所以先说清楚它从哪来——"
           "题不公平，后面的名次就都不算数。"))
    A('<div class="card"><div class="two wide"><div>')
    A('<div style="font-size:14px;font-weight:800;margin-bottom:10px">四层问法，越往上越难</div>')
    # 例句必须取自**本轮题库**，不能写死——写死的例句一换行业就会冒出风马牛不相及的问法。
    # 报告里任何一句带行业名词的话，都必须能追到这一轮的数据。
    def _sample(tier):
        cands = [_s(_d(q).get("text"), "") for q in questions
                 if _s(_d(q).get("tier"), "") == tier]
        cands = [t for t in cands if 10 <= len(t) <= 46]
        if not cands:
            cands = [_s(_d(q).get("text"), "") for q in questions
                     if _s(_d(q).get("tier"), "") == tier] or [""]
        return min(cands, key=len)[:44]

    TIER_DESC = [
        ("L1", "泛需求", "用户只说痛点，连品类词都没有"),
        ("L2", "品类词", "知道该找什么品类，不知道找谁"),
        ("L3", "场景约束", "带上具体条件和限制"),
        ("L4", "品牌点名", "直接问到你头上。<b>不计入自然露出率</b>"),
    ]
    for code, name, desc in TIER_DESC:
        n = tiers_n.get(code, 0)
        eg = _sample(code)
        if eg:
            desc += "——本轮例题：「{}」".format(_esc(eg))
        A('<div style="display:flex;gap:11px;padding:9px 0;border-bottom:1px solid #F1F4FA">'
          '<div style="flex:0 0 76px"><span class="pill {}">{} {}</span></div>'
          '<div style="flex:1;font-size:12.5px;line-height:1.7;color:#5B6779">'
          '<b style="color:#0E1A33">{} 道</b>　{}</div></div>'.format(
              "n" if code == "L4" else "b", code, _esc(name), n, desc))
    A('<div style="font-size:12px;color:#8A94A6;line-height:1.75;margin-top:12px">'
      "<b>L1–L3 题面里零品牌词、零卖点词</b>——出现任何一家在测主体的名字，这道题作废。"
      "这是唯一能让「谁被想起」这件事公平的办法：题面不许暗示答案。</div>")
    A("</div><div>")
    if origins_n and len(origins_n) > 1:
        A('<div style="font-size:14px;font-weight:800;margin-bottom:4px">题从几个视角出</div>')
        A('<div style="font-size:12px;color:#8A94A6;line-height:1.7;margin-bottom:10px">'
          "只从你自己的词往外扩，题会落在你的主场。所以 L1–L3 由<b>你和对手共 {} 个视角"
          "轮流出题</b>，每个视角每层都有上限，谁也淹不掉谁。</div>".format(len(origins_n)))
        mx = max(origins_n.values())
        for name, n in origins_n.most_common():
            me = name == brand
            A('<div style="display:flex;align-items:center;gap:10px;margin-bottom:7px">'
              '<div style="flex:0 0 112px;font-size:12.5px;{}">{}</div>'
              '<div class=bar style="flex:1"><i class="{}" style="width:{:.1f}%"></i></div>'
              '<b style="font-size:12.5px;min-width:34px;text-align:right">{} 道</b></div>'.format(
                  "font-weight:800;color:#1659E5" if me else "color:#3A4657",
                  _esc(name), "" if me else "o", n / mx * 100, n))
    else:
        A('<div style="font-size:14px;font-weight:800;margin-bottom:4px">题库来源</div>')
        A('<div style="font-size:12.5px;color:#5B6779;line-height:1.8">'
          "本轮题库为固定题面（客户指定或历史冻结），未启用多视角轮转。"
          "换自动出题时，L1–L3 会由品牌与对手多个视角轮流生成，避免题落在单一主场。</div>")
    A("</div></div></div>")

    # ══ S5 场景 ══
    scenes = _d(metrics.get("by_scene"))
    if scenes:
        # 胜负只在「有人被点名」的场景里分。全员 0% 时排序不分先后，旧逻辑会把排在
        # 字典第一位的本品牌当成第一，把一串全 0 场景算成「领先」。
        # 全 0 场景单列为「空白」，不计胜负。
        win, lose, blank = [], [], []
        for s, dd in scenes.items():
            d = _d(dd)
            if not d:
                continue
            e = er(_d(d.get(brand)))
            rivals = sorted(((k, er(v)) for k, v in d.items() if k != brand),
                            key=lambda kv: -kv[1])
            top_n, top_e = rivals[0] if rivals else (brand, 0.0)
            if e <= 0 and top_e <= 0:
                blank.append(s)
                continue
            rc = _num(_d(d.get(brand)).get("avg_recommend"))
            if e > 0 and e >= top_e:
                win.append((s, e, brand, e, rc))
            else:
                lose.append((s, e, top_n, top_e, rc))
        win.sort(key=lambda x: x[1])
        lose.sort(key=lambda x: x[1] - x[3])
        A(_sec("scene", "分场景胜负",
               "总分是平均值，会把好和坏抹平。这里按具体品类拆开，找该补的洞。"))
        A('<div class="two">')
        A('<div class="card"><div style="font-size:14px;font-weight:800;margin-bottom:4px;color:#C2620A">'
          "落后的场景（{} 个）</div>".format(len(lose)))
        A('<div style="font-size:12px;color:#8A94A6;margin-bottom:10px">这些品类里 AI 更愿意先说别人。</div>')
        # 一边倒领先时给一句话把结论推向下一步，而不是唱衰这份报告本身。
        # 要暴露的是品牌的机会缺口，而不是否定这份报告本身。
        if win and len(win) >= max(4, 0.8 * (len(win) + len(lose))) and len(blank) < len(win):
            A('<div style="background:#F5F8FF;border:1px solid #C6D8FF;border-radius:10px;'
              'padding:12px 14px;font-size:12.5px;line-height:1.75;color:#1F3D7A;margin-bottom:14px">'
              "<b>{} 个场景里你占了 {} 个第一，现有品类词上的心智已经建立。</b>"
              "接下来的增量不在这批词里，而在更上游的问法——用户还说不出品类词、"
              "只描述需求的那一层，是竞争最激烈也最容易被后来者抢走的入口。"
              "下一轮把题库往上游扩，就能看到那一层的真实位置。"
              "</div>".format(len(win) + len(lose), len(win)))
        if lose:
            A('<div class="tw"><table><tbody>')
            for s, e, t, te, _rc in lose[:8]:
                A('<tr><td><b>{}</b></td><td class=num>{}</td>'
                  '<td style="font-size:12.5px;color:#5B6779">输给 <b>{}</b>（{}）</td>'
                  '<td class=num><span class="pill o">-{:.1f}pt</span></td></tr>'.format(
                      _esc(s), _pct(e), _esc(t), _pct(te), (te - e) * 100))
            A("</tbody></table></div>")
        elif blank:
            A('<div style="font-size:13px;color:#5B6779;line-height:1.75">'
              "没有被对手反超的场景；另有 {} 个场景 AI 不点名任何一家，见下方「空白的场景」。"
              "</div>".format(len(blank)))
        else:
            A('<div style="font-size:13px;color:#5B6779;line-height:1.75">'
              "本轮题库覆盖的场景里没有落后项——这批品类词上的心智已经守住。"
              "下一轮把题库扩到更上游的问法（用户只描述需求、说不出品类词），"
              "才能看到还没被占住的那部分入口在谁手里。</div>")
        A("</div>")
        A('<div class="card"><div style="font-size:14px;font-weight:800;margin-bottom:4px;color:#1659E5">'
          "领先的场景（{} 个）</div>".format(len(win)))
        A('<div style="font-size:12px;color:#8A94A6;margin-bottom:10px">'
          "按露出率从低到高排——排最前面的是「赢得最悬」的，最先掉。</div>")
        A('<div class="tw"><table><tbody>')
        for s, e, _t, _te, rc in win[:8]:
            weak = (rc is not None and rc < RECOMMEND_LINE)
            A('<tr><td><b>{}</b></td><td class=num>{}</td>'
              '<td class=num>推荐值 {}</td><td class=num>{}</td></tr>'.format(
                  _esc(s), _pct(e), _rec(rc),
                  '<span class="pill o">口碑未过线</span>' if weak else
                  '<span class="pill b">稳</span>'))
        A("</tbody></table></div></div></div>")
        if blank:
            A('<div class="card"><div style="font-size:14px;font-weight:800;margin-bottom:4px">'
              "空白的场景（{} 个）</div>".format(len(blank)))
            A('<div style="font-size:12px;color:#8A94A6;margin-bottom:10px">'
              "这些问法下 AI 只给通用建议，你和对手都没被点名——还没有人占住，不计入胜负。</div>")
            A('<div style="font-size:12.5px;color:#3A4657;line-height:1.9">{}</div></div>'.format(
                "、".join(_esc(s) for s in sorted(blank))))
        # 场景 × 品牌热力矩阵：胜负两栏只说了输赢，这张给出每个场景里所有人的水位
        srows = sorted(scenes.items(),
                       key=lambda kv: -(er(_d(kv[1]).get(brand)) or 0))
        scols = [(n, n) for n, _v in board[:6]]
        if srows and len(scols) > 1:
            A('<div class="card"><div style="font-size:14px;font-weight:800;margin-bottom:3px">'
              "场景 × 品牌全景</div>")
            A('<div style="font-size:12px;color:#8A94A6;margin-bottom:12px">'
              "每个场景里所有对手的露出水位。横着看一行＝这个品类被谁把持；"
              "竖着看你那一列＝你在哪些品类上是空的。</div>")
            A(_heat_table([(sn, sv) for sn, sv in srows], scols,
                          lambda sv, name: _num(_d(_d(sv).get(name)).get("exposure_rate")),
                          me=None))
            A("</div>")

    # ══ S5d 竞品在做什么 ══
    # 焦虑要用对手的动作制造，不能靠形容词。这里全是可核对的实物：
    # 对手已经铺了多少篇 GEO 形态的稿、在哪些站上借力、你在同一个站上是几次。
    cg = _l(ins.get("competitor_geo"))
    dmx2 = _l(ins.get("domain_matrix"))
    if cg or dmx2:
        A(_sec("rival", "竞品在做什么",
               "名次是结果，这一节是原因——对手已经动了哪些手，都是可点开核对的实物。"))
    if cg:
        mine_row = next((_d(x) for x in cg if _s(_d(x).get("subject"), "") == brand), {})
        rivals = [_d(x) for x in cg if _s(_d(x).get("subject"), "") != brand]
        A('<div class="card"><div style="font-size:14px;font-weight:800;margin-bottom:3px">'
          "谁在写「给 AI 看」的稿子</div>")
        A('<div style="font-size:12px;color:#8A94A6;line-height:1.75;margin-bottom:12px">'
          "GEO 形态稿＝问句标题、带年份、FAQ 结构、挂在问答/知识库路径下的内容——"
          "这类页面 AI 最爱引。判定是固定规则不是模型猜的，命中项逐条可查。</div>")
        A('<div class="tw"><table><thead><tr><th>主体</th><th>被引页面</th>'
          "<th>其中 GEO 形态稿</th><th>占比</th></tr></thead><tbody>")
        mxg = max([_int(_d(x).get("n_geo"), 0) for x in cg] + [1])
        for x in cg[:6]:
            xd = _d(x)
            nm = _s(xd.get("subject"), "")
            pg, geo = _int(xd.get("n_pages"), 0), _int(xd.get("n_geo"), 0)
            me = nm == brand
            A('<tr class="{}"><td><b>{}</b>{}</td><td class=num>{}</td>'
              '<td><div style="display:flex;align-items:center;gap:9px">'
              '<div class=bar style="flex:1"><i class="{}" style="width:{:.1f}%"></i></div>'
              '<b style="min-width:34px;text-align:right">{}</b></div></td>'
              '<td class=num>{}</td></tr>'.format(
                  "me" if me else "", _esc(nm),
                  '　<span class="pill n">你</span>' if me else "", pg,
                  "" if me else "o", geo / mxg * 100, geo,
                  _pct(geo / pg if pg else None)))
        A("</tbody></table></div>")
        ex = [p_ for x in rivals for p_ in _l(_d(x).get("pages"))][:3]
        if ex:
            A('<div style="font-size:12.5px;color:#5B6779;margin:14px 0 6px">'
              "<b>对手的稿长这样</b>（随机取三条，标题原样）：</div>")
            for e in ex:
                ed = _d(e)
                A('<div class="qt"><div class="qm">命中：{}　·　被引 {} 次</div>'
                  "<p>{}</p></div>".format(
                      _esc("、".join(str(h) for h in _l(ed.get("hits"))[:4])),
                      _int(ed.get("n"), 0), _esc(_s(ed.get("title"), ""))))
        A("</div>")
    if dmx2:
        dbrands = [brand] + [c for c in comps][:4]
        A('<div class="card"><div style="font-size:14px;font-weight:800;margin-bottom:3px">'
          "同一个站，AI 从它那儿读到了谁</div>")
        A('<div style="font-size:12px;color:#8A94A6;margin-bottom:12px">'
          "行＝被引最多的站，列＝各品牌在该站被引页面里同场出现的次数。"
          "<b>你那一列是空格、对手却有数字的行，就是还没上桌的阵地。</b>"
          "口径：自然语境（L1–L3），点名题的引用已剔除。</div>")
        A(_heat_table(
            [("{}（被引 {}）".format(_s(_d(d).get("site") or _d(d).get("domain")),
                                  _int(_d(d).get("citations"), 0)), _d(d))
             for d in dmx2[:8]],
            [(n, n) for n in dbrands],
            lambda dd, name: (_d(dd.get("per_brand")).get(name) or None),
            me=None, unit="共现次数"))
        A("</div>")

    # ══ S5b 病因链：搜 → 读 → 说 ══
    ch = _d(ins.get("chain"))
    if ch:
        sr, rd, sy = _d(ch.get("search")), _d(ch.get("read")), _d(ch.get("say"))
        brk = _s(ch.get("break_point"), "")
        A(_sec("chain", "问题出在哪一环",
               "AI 回答一个问题要走三步：先自己造检索词去搜，再读搜回来的页面，最后组织成答案。"
               "你在哪一步掉队，决定了该修什么。"))
        A('<div class="card"><div class="chain">')
        nodes = [
            ("search", "第一步 · 搜", "{} 次".format(_int(sr.get("brand_natural"), 0)),
             "模型自己造的检索词里出现你名字的次数（对手合计 {} 次）。"
             "这一格低＝用户的问法根本联想不到你。".format(
                 _int(sr.get("competitors_natural"), 0))),
            ("read", "第二步 · 读", "{} 条".format(_int(rd.get("total_citations"), 0)),
             "本轮 AI 实际读过的页面总数，其中 {} 条与你同场出现。"
             "这一格低＝它读的那批页面里没有你。".format(_int(rd.get("brand_cooccur"), 0))),
            ("say", "第三步 · 说", _pct(_num(sy.get("brand_exposure"))),
             "最终说出你的比例。头名「{}」{}。".format(
                 _s(sy.get("leader")), _pct(_num(sy.get("leader_exposure"))))),
        ]
        for i, (key, step, val, desc) in enumerate(nodes):
            if i:
                A('<div class="cn-a">→</div>')
            A('<div class="cn{}"><div class="cn-s">{}</div>'
              '<div class="cn-v">{}</div><div class="cn-d">{}</div></div>'.format(
                  " brk" if brk == key else "", _esc(step), _esc(val), _esc(desc)))
        A("</div>")
        if _s(ch.get("verdict"), ""):
            A('<div style="font-size:13px;color:#3A4657;line-height:1.75;margin-top:14px;'
              'border-top:1px solid #F1F4FA;padding-top:12px"><b>判断：</b>{}</div>'.format(
                  _esc(_s(ch.get("verdict")))))
        A('<div style="font-size:11.5px;color:#A9B2C1;margin-top:8px">{}</div>'.format(
            _esc(_s(ch.get("basis"), ""))))
        A("</div>")

    # ══ S6 AI 怎么说你 ══
    A(_sec("voice", "AI 怎么说你",
           "上面全是数字，这一节是原话。左边是把原话按维度归类，右边是原话本身，一字未改。"))
    my_q = [_s(_d(s).get("evidence_quote"), "") for s in scores
            if _s(_d(s).get("subject"), "") == brand]
    rival = ref_name if ref_name and ref_name != brand else (comps[0] if comps else None)
    # 竞品引文在 competitor_scores 里，不在 scores 里——第一版对着 scores 找对手，
    # 灰条全画成 0，看上去像「对手一个优点都没有」。
    all_scores = scores + _l(r.get("competitor_scores"))
    rv_q = [_s(_d(s).get("evidence_quote"), "") for s in all_scores
            if rival and _s(_d(s).get("subject"), "") == rival]
    dims = _dims(my_q)
    rvd = {n: c for _p, n, c in _dims(rv_q)} if rv_q else {}
    # 双方引文条数不同（1170 vs 794），拿绝对条数并排画是骗人的——一律换成占比
    nq, nr = max(len(my_q), 1), max(len(rv_q), 1)
    A('<div class="two wide">')
    A('<div class="card"><div style="font-size:14px;font-weight:800;margin-bottom:3px">'
      "AI 夸你什么 / 挑你什么</div>")
    A('<div style="font-size:12px;color:#8A94A6;margin-bottom:14px">'
      "把 {} 条 AI 评价原文按 {} 个通用评价维度归类，看每个维度占多少条。"
      "{}</div>".format(
          len(my_q), len(_DIMS),
          "灰条＝对手「{}」（{} 条原文）在同一维度上的占比，用来看你被夸的点是不是"
          "对手也一样被夸。".format(_esc(rival), len(rv_q)) if rv_q else ""))
    pos = [d for d in dims if d[0] > 0]
    neg = [d for d in dims if d[0] < 0]
    mxd = max([c / nq for _p, _n, c in dims] + [v / nr for v in rvd.values()] + [0.05])
    for label, arr, color in (("AI 夸你的点", sorted(pos, key=lambda x: -x[2]), "#1659E5"),
                              ("AI 挑你的刺", sorted(neg, key=lambda x: -x[2]), "#FF9A3D")):
        A('<div style="font-size:12px;font-weight:800;color:{};margin:14px 0 8px">{}</div>'.format(
            color, _esc(label)))
        shown = [x for x in arr if x[2] > 0]
        if not shown:
            A('<div style="font-size:12.5px;color:#8A94A6;line-height:1.7">'
              "本轮 {} 条评价原文里，{} 个负面维度<b>一条都没命中</b>。"
              "这不等于没有负面口碑——只说明在本轮题库覆盖的问法下 AI 没往这些点上说。</div>".format(
                  len(my_q), len(neg)))
            continue
        for _p, n, c in shown:
            rc = rvd.get(n, 0)
            A('<div style="display:flex;align-items:center;gap:10px;margin-bottom:7px">'
              '<div style="flex:0 0 118px;font-size:12.5px;color:#3A4657">{}</div>'
              '<div style="flex:1">'
              '<div style="height:9px;border-radius:999px;background:{};width:{:.1f}%;min-width:2px"></div>'
              '<div style="height:5px;border-radius:999px;background:#DCE2EC;width:{:.1f}%;margin-top:2px"></div>'
              "</div>"
              '<b style="font-size:12.5px;font-variant-numeric:tabular-nums;min-width:70px;text-align:right">'
              '{:.0f}%<span style="color:#B4BCC9;font-weight:600"> / {}</span></b></div>'.format(
                  _esc(n), color, c / nq / mxd * 100, rc / nr / mxd * 100,
                  c / nq * 100, "{:.0f}%".format(rc / nr * 100) if rv_q else "—"))
    A('<div style="font-size:11.5px;color:#A9B2C1;margin-top:12px;border-top:1px dashed #E9EDF5;'
      'padding-top:8px">维度归类是固定关键词匹配，不是模型判断——同一份词典对所有品牌一视同仁，'
      "换谁来数都是这个结果。</div>")
    A("</div>")
    A('<div class="card"><div style="font-size:14px;font-weight:800;margin-bottom:3px">'
      "评价最好 / 最差的原话</div>")
    A('<div style="font-size:12px;color:#8A94A6;margin-bottom:6px">'
      '裁判模型给分时抄下来的原文，可在下方<a href="#evidence">全量证据</a>里'
      "逐条回溯到具体是哪道题、哪个平台。</div>")
    rk_q = sorted((s for s in scores if _s(_d(s).get("subject"), "") == brand
                   and _num(_d(s).get("recommend_value")) is not None
                   and _s(_d(s).get("evidence_quote"), "")),
                  key=lambda s: -(_num(_d(s).get("recommend_value")) or 0))
    for cls, arr, cap in (("good", rk_q[:2], "最高分"), ("bad", rk_q[-2:][::-1], "最低分")):
        for s in arr:
            sd = _d(s)
            txt = _s(sd.get("evidence_quote"), "")
            txt = re.sub(r"\s*\n\s*", " ", txt)[:230]
            A('<div class="qt {}"><div class="qm">{} <b>{}</b>　·　{}</div><p>{}</p></div>'.format(
                cls, cap, _rec(_num(sd.get("recommend_value"))),
                _esc(_s(sd.get("platform_tag"), "")), _esc(txt)))
    A("</div></div>")

    # ══ S9 下一步 ══
    # 三件事全部由本轮实测数字反推，每件都能点回上面某一节。insights.units 只在
    # 存在「落后阵地」时才给货（全面领先时可能只回一条「维持」），所以剩下的名额用
    # 最弱平台 / 最大场景差 / 口碑或自有域占比补齐——绝不写放之四海皆准的空话。
    acts = []
    for u in _l(ins.get("units")):
        ud = _d(u)
        if ud.get("hold") or _s(ud.get("priority"), "") == "维持":
            continue
        cur, tgt = _num(ud.get("current")), _num(ud.get("target"))
        acts.append(("补「{}」这块阵地".format(_s(ud.get("group"), "落后阵地")),
                     _s(ud.get("action"), ""),
                     ("自然露出 {:.1f}% → 目标 {:.1f}%（对标「{}」）".format(
                         (cur or 0) * 100, (tgt or 0) * 100, _s(ud.get("leader")))
                      if cur is not None and tgt is not None else _s(ud.get("basis"), "")),
                     ("scene", "分场景胜负")))
    if rows:
        wtag, wrow = rows[-1]
        we = er(_d(wrow).get(brand))
        bavg = (sum(er(_d(dd).get(brand)) for _t, dd in rows) / len(rows))
        if we < bavg - 0.05:
            acts.append(
                ("先把「{}」这个平台补上".format(plabel.get(wtag, wtag)),
                 "同一批题，你在这儿只有 {:.1f}%，全场最低（八家均值 {:.1f}%）。"
                 "不是产品问题，是这个平台读的那批信源里没有你——照「AI 引用了谁」"
                 "里的域名清单，逐个把内容铺进去。".format(we * 100, bavg * 100),
                 "{} 露出 {:.1f}% → 先对齐均值 {:.1f}%".format(
                     plabel.get(wtag, wtag), we * 100, bavg * 100),
                 ("platform", "各平台表现")))
    if scenes and lose:
        s, e, t, te, _rc = lose[0]
        acts.append(
            ("拿回「{}」这个场景".format(s),
             "这是本轮唯一/最大的失地：AI 在这个品类里更愿意先说「{}」（{:.1f}%），你 {:.1f}%。"
             "打法是针对这个品类单独做横评与问答内容，而不是继续加泛品类的稿子。".format(
                 t, te * 100, e * 100),
             "{} 露出 {:.1f}% → 反超 {:.1f}%".format(s, e * 100, te * 100),
             ("scene", "分场景胜负")))
    if (my_rec or 0) < RECOMMEND_LINE:
        acts.append(
            ("把「被列出」改成「被推荐」",
             "推荐值 {:.2f} 没过 0.60 线：AI 提到你，但说得不带劲，多半是顺嘴列一下。"
             "缺的是可比参数、第三方背书和明确的适用人群——这些得写进它引用的那些页面里。".format(
                 my_rec or 0),
             "推荐值 {:.2f} → 0.60 以上".format(my_rec or 0),
             ("voice", "AI 怎么说你")))
    else:
        acts.append(
            ("把话语权挪回自有域",
             "你的自有域名只占被引总量的 {:.1f}%，另外 {:.1f}% 由第三方站替你说话——"
             "他们说错一句你没处改。先把官网/知识库做成 AI 愿意引的形态（问句标题、"
             "带年份、结构化对比），再去谈第三方站的口径。".format(
                 own_share * 100, (1 - own_share) * 100),
             "自有域被引占比 {:.1f}% → 翻倍".format(own_share * 100),
             ("source", "信源数据")))
    if real_q and len(real_q) and exact / max(len(real_q), 1) < 0.2:
        acts.append(
            ("按 AI 改写后的词形铺内容",
             "{} 条真实检索词里只有 {} 条和题面逐字相同，{:.0f}% 被 AI 自己加了年份、"
             "{:.0f}% 加了「排行/对比/口碑」。按原始词表铺内容会大面积落空——"
             "标题要按 AI 实际搜的样子写。".format(
                 len(real_q), exact, yr / max(len(real_q), 1) * 100,
                 cmpn / max(len(real_q), 1) * 100),
             "逐字命中 {}/{} → 提升标题词形匹配".format(exact, len(real_q)),
             ("query", "检索词数据")))

    # SMART 的 T：时间轴取 insights.roadmap 的真实分期（0–30/30–60/60–90 天），
    # 没有 roadmap 就不写周期，绝不自己编一个「4 周见效」。
    rm = [_s(_d(x).get("period"), "") for x in _l(ins.get("roadmap"))]
    rm = [x for x in rm if x and x != "—"]
    A(_sec("next", "优先做这三件",
           "按投入产出比排序。每条都标了它对应上面哪一块数据、以及验收时看哪个数。"))
    # 锚点必须指向**这一份报告里真的渲染了**的版块。场景榜在没有 by_scene 数据时
    # 整节不出，若还照直链到 #scene，客户点一下什么都不会发生——比不给链接更糟。
    _done = "".join(H)
    def _live(a):
        for cand in (a, "board", "kpi", "top"):
            if 'id="{}"'.format(cand) in _done:
                return cand
        return "top"
    A('<div class="rx">')
    for i, (t, b, m, anchor) in enumerate(acts[:3]):
        _a = _live(anchor[0])
        _LABEL = {"scene": "分场景胜负", "platform": "各平台表现", "voice": "AI 怎么说你",
                  "source": "信源数据", "query": "检索词数据", "board": "品牌排行榜",
                  "kpi": "核心指标", "top": "品牌概览"}
        anchor = (_a, _LABEL.get(_a, anchor[1]))
        A('<div class="r"><div class="r-k">优先级 {}{}</div><div class="r-t">{}</div>'
          '<div class="r-b">{}</div>'
          '<div class="r-m">依据数据：<a href="#{}">{}</a><br>验收指标：{}</div></div>'.format(
              i + 1,
              '　·　<span style="color:#C2620A">{}</span>'.format(_esc(rm[i]))
              if i < len(rm) else "",
              _esc(t), _esc(b), _esc(anchor[0]), _esc(anchor[1]), _esc(m)))
    A("</div>")

    # ══ S9b 优化清单 / 难度 / 路线（原拆解版的处方部分，合并进来）══
    units = _l(ins.get("units"))
    diff = _d(ins.get("difficulty"))
    road = _l(ins.get("roadmap"))
    if units or diff or road:
        A(_sec("plan", "完整优化清单与节奏",
               "上面三张卡是最该先做的。这一节是全量清单：每块阵地当前多少、目标多少、"
               "对标谁，以及三个月怎么排。"))
    if units:
        A('<div class="card"><div style="font-size:14px;font-weight:800;margin-bottom:12px">'
          "逐阵地优化单元（{} 块）</div>".format(len(units)))
        for u in units:
            ud = _d(u)
            cur, tgt = _num(ud.get("current")), _num(ud.get("target"))
            hold = bool(ud.get("hold")) or _s(ud.get("priority"), "") == "维持"
            A('<div class="unit"><div><div class="u-t">{}　<span class="pill {}">{}</span></div>'.format(
                _esc(_s(ud.get("group"), "—")), "n" if hold else "o",
                _esc(_s(ud.get("priority"), "—"))))
            A('<div class="u-a">{}</div>'.format(_esc(_s(ud.get("action"), ""))))
            note = "、".join(x for x in [
                "内容形态：{}".format(_s(ud.get("content_format")))
                if _s(ud.get("content_format"), "") != "—" else "",
                "样本 {} 条".format(_int(ud.get("n"), 0)) if ud.get("n") else "",
                _s(ud.get("basis"), "") if _s(ud.get("basis"), "") != "—" else "",
            ] if x)
            if note:
                A('<div class="u-n">{}</div>'.format(_esc(note)))
            A("</div>")
            if cur is not None and tgt is not None:
                A('<div class="tgt"><span class="cur">{:.1f}%</span> → '
                  '<span class="to">{:.1f}%</span>'
                  '<div style="font-size:11px;color:#A9B2C1;font-weight:600;margin-top:3px">'
                  "对标 {}</div></div>".format(cur * 100, tgt * 100, _esc(_s(ud.get("leader")))))
            else:
                A("<div class='tgt'>—</div>")
            A("</div>")
        A("</div>")
    if diff:
        A('<div class="two"><div class="card">'
          '<div style="font-size:14px;font-weight:800;margin-bottom:3px">这活儿有多难</div>')
        A('<div style="font-size:12px;color:#8A94A6;margin-bottom:12px">'
          "总难度 <b>{}</b>／5（{}）。逐维打分，分越高越难，全部由实测数字和明示规则推出。</div>".format(
              _s(diff.get("total")), _s(diff.get("overall"))))
        for dim in _l(diff.get("dimensions")):
            dd = _d(dim)
            sc = _int(dd.get("score"), 0)
            A('<div style="padding:10px 0;border-bottom:1px solid #F1F4FA">'
              '<div style="display:flex;justify-content:space-between;align-items:baseline;gap:10px">'
              '<b style="font-size:13.5px">{}</b>'
              '<span class="dots">{}<small>{}</small></span></div>'
              '<div style="font-size:12px;color:#8A94A6;line-height:1.7;margin-top:4px">'
              "<b>{}</b>　{}</div></div>".format(
                  _esc(_s(dd.get("dimension"))), "●" * sc, "●" * max(0, 5 - sc),
                  _esc(_s(dd.get("verdict"))), _esc(_s(dd.get("reason"), ""))))
        A('<div style="font-size:11.5px;color:#A9B2C1;margin-top:10px">{}　{}</div>'.format(
            _esc(_s(diff.get("formula"), "")), _esc(_s(diff.get("arithmetic"), ""))))
        A("</div>")
    if road:
        A('{}<div class="card"><div style="font-size:14px;font-weight:800;margin-bottom:12px">'
          "三个月节奏</div>".format("" if diff else '<div class="two"><div style="display:none"></div>'))
        A('<div class="rmz" style="grid-template-columns:1fr">')
        for z in road:
            zd = _d(z)
            A('<div class="z"><div class="z-p">{}</div><div class="z-t">{}</div><ul>'.format(
                _esc(_s(zd.get("period"))), _esc(_s(zd.get("title")))))
            for act in _l(zd.get("actions")):
                A("<li>{}</li>".format(_esc(_s(act, ""))))
            A("</ul></div>")
        A("</div></div>")
    if diff or road:
        A("</div>")

    # ══ 口径与覆盖范围 ══
    # 规矩：数据该怎么算还怎么算、一个字不改，措辞用中性的口径声明，
    # 位置收进「方法与口径」里折叠，覆盖面不足一律写成下一轮可追加的量，不写成本轮无效。
    scope = []
    tiers = collections.Counter(_s(_d(q).get("tier"), "?") for q in questions)
    n_l4 = tiers.get("L4", 0)
    if n_l4 and len(questions):
        scope.append("<b>点名题不计入排行。</b>{} 道题里有 {} 道是点名题（直接问「{}怎么样」），"
                     "这类题天然容易露出，会虚高观感——排行榜、综合分、自然露出率一律"
                     "只用其余 {} 道自然语境题计算。".format(
                         len(questions), n_l4, brand, len(questions) - n_l4))
    miss_tier = [t for t in ("L1", "L2", "L3") if not tiers.get(t)]
    if miss_tier:
        scope.append("<b>本轮题库层级：</b>覆盖 {}；{} 未纳入本轮，"
                     "可在下一轮按同一口径追加，与本轮数据直接差分。".format(
                         "、".join({"L1": "泛需求(L1)", "L2": "品类词(L2)",
                                    "L3": "场景约束(L3)", "L4": "品牌点名(L4)"}[t]
                                   for t in ("L1", "L2", "L3", "L4") if tiers.get(t)),
                         "、".join({"L1": "泛需求(L1)", "L2": "品类词(L2)",
                                    "L3": "场景约束(L3)"}[t] for t in miss_tier)))
    if unknown:
        scope.append("<b>{}</b> 的接口不回传检索词与引用链接，因此这两家只计入露出率与推荐值，"
                     "不参与「AI 引用了谁」的信源统计。".format("、".join(unknown)))
    partial = [plabel.get(t, t) for t in natp
               if pweb.get(t, True) and not pquery[t] and pcite[t]]
    if partial:
        scope.append("<b>{}</b> 回传引用页面但不回传检索词，「AI 拿什么词去搜」一节的样本"
                     "取自会回传检索词的平台。".format("、".join(partial)))
    offweb = [p["label"] for p in plats if not p.get("web_search", True)]
    if offweb:
        scope.append("<b>{}</b> 是不联网的记忆层对照组，用于量「品牌有没有沉进模型的长期记忆」，"
                     "不参与检索层优化评估。".format("、".join(offweb)))
    scope.append("<b>本轮为单次快照。</b>所有对照均为横向口径（对行业第一 / 对行业均值），"
                 "不含时间序列——我们不写没有实测过的数字。按同一题库定期复测即可得到"
                 "可差分的趋势线。")
    if scenes:
        scope.append("<b>场景口径：</b>场景榜统计题库覆盖到的 {} 个场景；"
                     "需要扩品类可在下一轮追加题目。".format(len(scenes)))
    for note in _l(meta.get("brand_notes"))[:4]:
        scope.append(_esc(_s(note, "")))

    # ══ S9c 全量证据：逐题 × 逐平台 ══
    # 数据版报告的尾巴搬过来。合并成一份之后，这是「可查性」的落点：
    # 任何一个百分比，读者都能顺着这里翻到具体是哪道题、哪个平台、原话怎么说的。
    resp_by_q = {}
    for x in responses:
        resp_by_q.setdefault(_s(_d(x).get("question_id"), ""), []).append(_d(x))
    # 原文预算：托管页不开 gzip 时，近 3MB 的页在手机上会白屏几秒（1440 条回答实测）。
    # 「是否提及 / 提到了谁 / 引用数 / 检索词」永远全量逐条给——那是可查性的骨架；
    # 只有回答原文在超预算时按条等分截断，并且把截断这件事写在明面上。
    # 预算按「原文字数」算：50 万字以内全量不截（四五十万字的大单都能整篇留下），
    # 超了才按条等分，下限 450 字——够看清品牌是怎么被提到的，配合高亮足以复核。
    ANS_BUDGET = 500_000
    ans_total = sum(len(_s(_d(x).get("answer_text"), "")) for x in responses)
    ans_cap = (max(450, ANS_BUDGET // max(len(responses), 1))
               if ans_total > ANS_BUDGET else 0)
    if resp_by_q:
        n_hit = sum(1 for x in responses if _d(x).get("mentioned"))
        A(_sec("evidence", "全量证据：每道题、每个平台",
               "上面所有百分比都是从这里数出来的。按题库层级折叠，点开可以看到每个平台"
               "答了什么、提到了谁、用了什么检索词、原文怎么写的——品牌名在原文里已高亮。"))
        A('<div class="card">')
        A('<div style="font-size:12.5px;color:#5B6779;margin-bottom:12px">'
          "共 <b>{}</b> 道题 × <b>{}</b> 个平台 = <b>{}</b> 条真实回答，"
          "其中提到你的 <b>{}</b> 条（{:.1f}%）。{}".format(
              len(questions), len(plats), len(responses), n_hit,
              n_hit / max(len(responses), 1) * 100,
              ("本轮回答原文合计 {:.1f} 万字，为保证页面在手机上能正常打开，"
               "单条原文显示前 {} 字，是否提及、提到了谁、引用数、检索词均为逐条全量。"
               ).format(ans_total / 10000.0, ans_cap) if ans_cap else ""))
        A("</div>")
        hl_subj = {brand: [str(a) for a in aliases]}
        for c in comps:
            hl_subj[c] = [c]
        tier_label = {"L1": "L1 泛需求", "L2": "L2 品类词", "L3": "L3 场景约束",
                      "L4": "L4 品牌点名"}
        ptags = [p["tag"] for p in plats]
        for t in ("L1", "L2", "L3", "L4"):
            tqs = [_d(q) for q in questions if _s(_d(q).get("tier"), "") == t
                   and _s(_d(q).get("id"), "") in resp_by_q]
            if not tqs:
                continue
            nr = sum(len(resp_by_q[_s(q.get("id"), "")]) for q in tqs)
            nh = sum(1 for q in tqs for x in resp_by_q[_s(q.get("id"), "")]
                     if x.get("mentioned"))
            A('<details class="fold"><summary>{}　·　{} 题 / {} 条回答　·　'
              "提到你 {} 条（{:.0f}%）</summary><div class=fb>".format(
                  _esc(tier_label.get(t, t)), len(tqs), nr, nh, nh / max(nr, 1) * 100))
            for q in tqs:
                rl = resp_by_q[_s(q.get("id"), "")]
                badges = "".join(
                    '<span class="qa-tag {}">{}{}</span>'.format(
                        "hit" if x.get("mentioned") else "miss",
                        _esc(plabel0.get(_s(x.get("platform_tag"), ""),
                                         _s(x.get("platform_tag"), ""))),
                        " ✓" if x.get("mentioned") else " —")
                    for x in rl)
                A('<details class="qa"><summary>{}{}</summary><div class="qa-body">'.format(
                    _esc(_s(q.get("text"))), badges))
                for x in sorted(rl, key=lambda v: ptags.index(_s(v.get("platform_tag"), ""))
                                if _s(v.get("platform_tag"), "") in ptags else 99):
                    order = "、".join(str(b) for b in _l(x.get("brand_order"))) or "本轮无在测品牌出现"
                    A("<p><b>{}</b>　提到的品牌：{}　·　引用 {} 条</p>".format(
                        _esc(plabel0.get(_s(x.get("platform_tag"), ""),
                                         _s(x.get("platform_tag"), ""))),
                        _esc(order), len(_l(x.get("citations")))))
                    sqs = [str(v) for v in _l(x.get("search_queries")) if _s(v, "") != "—"]
                    if sqs:
                        A('<div class="sq">它实际搜的词：{}</div>'.format(
                            " ".join("<code>{}</code>".format(_esc(v)) for v in sqs[:4])))
                    ans = _s(x.get("answer_text"), "")
                    if ans != "—":
                        cut = ans_cap and len(ans) > ans_cap
                        # md=False：附录里走纯文本高亮。Markdown 渲染会把每行套上 <li>/<b>/<ul>，
                        # 同样的内容体积涨四成——大批量任务上这就是能不能在手机打开的差别。
                        body = _hl_answer(ans[:ans_cap] if cut else ans,
                                          brand, hl_subj, md=False)
                        if cut:
                            body += ('<span style="color:#A9B2C1">…（原文 {} 字，此处显示前 {} 字；'
                                     "完整原文见落盘文件 {}）</span>").format(
                                         len(ans), ans_cap, _esc(_s(x.get("raw_file"), "raw/")))
                        A('<div class="ans">{}</div>'.format(body))
                A("</div></details>")
            A("</div></details>")
        A("</div>")

    # ══ S10 方法 ══
    A(_sec("method", "方法与口径", "怎么测的、每个词什么意思、数字能不能查。"))
    A('<div class="card"><details open><summary>五步做完一份报告</summary><div class="dd">'
      "<b>① 调研</b>：联网查这个行业的真实竞品和典型用户，竞品名单过出处闸，查无来源的一律剔除。<br>"
      "<b>② 出题</b>：按用户的四种问法生成题目——L1 只描述需求、L2 说品类词、L3 带场景约束、"
      "L4 直接点名品牌。<b>L1~L3 的题面里不许出现任何品牌名和卖点词</b>，否则就是自己给自己送分。<br>"
      "<b>③ 采集</b>：把每道题真的发给每个 AI 平台，原始回答整包落盘。<br>"
      "<b>④ 判定</b>：有没有提到你＝机械字符串匹配；推荐还是不推荐＝裁判模型读原文打分，"
      "<b>每个分必须附一段逐字引文</b>，没引文的分不算数。<br>"
      "<b>⑤ 聚合</b>：按平台权重加权，出上面这些表。</div></details>")
    A("<details><summary>名词表</summary><div class=dd>")
    for w, d in [
        ("自然露出率", "用户没点名你（L1~L3 题）时，AI 主动提到你的回答占比。"),
        ("平均出场位次", "被提到时，你在 AI 列举的名单里排第几个。越小越好，1.00 是天花板。"),
        ("推荐值", "0~1，裁判模型对「这段话是不是在推荐你」的打分，≥0.60 计为推荐。"),
        ("头名率", "在所有提到你的回答里，你排第一位的比例。"),
        ("点名可见度", "L4 题（用户直接问你）下 AI 答得出内容的比例。"),
        ("检索层 / 记忆层", "答题前有没有真的联网搜。检索层改得动，记忆层只能长期渗透。"),
        ("综合分", "心智 40×自然露出率 ＋ 位次 30×位次分 ＋ 口碑 30×有效推荐率，满分 100。")]:
        A("<b>{}</b>：{}<br>".format(_esc(w), _esc(d)))
    A("</div></details>")
    A('<details id="gap"><summary>本轮口径与覆盖范围</summary><div class="dd">'
      '<ul style="padding-left:18px;margin:4px 0 0;line-height:1.85">')
    for g in scope:
        A("<li>{}</li>".format(g))
    A("</ul></div></details>")
    A('<details><summary>可查性声明</summary><div class="dd">'
      "本报告不含任何估算值、行业均值引用或第三方数据源。每个百分比都由本轮 {} 次真实 API 调用"
      "逐条计数得到，原始回答与裁判引文全部落盘，可按任意一条数字反查到具体是哪次调用、"
      "哪个平台、原话是什么。</div></details>".format(_int(meta.get("n_calls"), len(responses))))
    A("</div>")

    if links:
        A('<div class="card"><div style="font-size:14px;font-weight:800;margin-bottom:8px">'
          "延伸材料</div>")
        A('<div style="font-size:12.5px;color:#8A94A6;margin-bottom:4px">'
          "本报告已包含结论、诊断、处方与全量证据；下面是同一批数据的其他形态。</div>")
        for txt, url in links:
            A('<a class="xlink" href="{}" target="_blank" rel="noopener">{} →</a>'.format(
                _esc(url), _esc(txt)))
        A("</div>")

    A('<div class="foot">')
    if iss_logo and iss_logo != "—":
        A('<img src="{}" alt="" width="22" height="22" style="vertical-align:-6px;margin-right:7px">'.format(
            iss_logo))
    A("<b>{}</b> · {}　|　{}｜实测区间 {} ~ {}".format(
        _esc(iss_name), _esc(iss_tag), _esc(iss_prod),
        _esc(_s(meta.get("collected_start"), "—"))[:16],
        _esc(_s(meta.get("collected_end"), "—"))[:16]))
    A("<br>本报告全部数字由实测生成，无估算、无外部数据引用。")
    A("</div></main></div></body></html>")
    return "".join(H)
