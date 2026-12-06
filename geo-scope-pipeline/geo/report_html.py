#!/usr/bin/env python3
"""渲染：results.json（契约 v2）→ 单文件自包含 HTML 诊断报告。

设计语言（组件体系，非仅 token）：
  * 浅底 hero（白底+蓝/橙 radial 微光斑），kicker 胶囊 + 超大黑标题 + 橙色下划线强调
    + hero KPI 条（橙色大数）——不是实心色横幅；
  * 居中 section-head：橙色大写 eyebrow + clamp(28~40px) 800 字重标题 + 灰副题；
  * 粉彩 moat 卡（blue-light/orange-lt/green-lt/purple-lt/teal-lt + 同色大数）；
  * 白卡 why-card：顶部彩色编号 + 底部 border-top punch 线，hover 浮起；
  * 蓝渐变 CTA 结论区（橙 radial 光斑 + 玻璃 stats 面板 + #FFC78A 强调）；
  * 深蓝 #0E1A33 页脚。节背景 白/灰 交替。
硬约束不变：**零外链**（单文件，断网/附件/打印皆可）；字段缺失以 — 兜底，绝不泄漏 "None"。
v3.9 起回答正文过 Markdown 渲染（模型答案几乎全是 Markdown，不解析就满屏星号竖线）。
零依赖 stdlib。
"""

import re

from . import highlight
from .brand_logo import LOGO_DATA_URI
from .report import (FUNNEL_NOTE, _KIND_LABEL, _TIER_DEF, _TIER_LABEL,
                     _compete_conclusion, _d, _funnel_insight, _has_natural,
                     _int, _l, _num, _outcome_cell, _pct, _platforms,
                     _pr_conclusion, _rank, _rank_note, _rec, _s,
                     _subject_sort_key, _tiers_present, _view_natural,
                     _view_weighted, _weight_formula, _weight_note, _wpct)


def _esc(v, default="—"):
    """安全字符串 + HTML 转义，绝不产出 'None'。"""
    t = _s(v, default)
    return (t.replace("&", "&amp;").replace("<", "&lt;")
             .replace(">", "&gt;").replace('"', "&quot;"))


def _w100(v):
    """比例值 → 条形宽度百分数字符串（0~100 截断，缺数为 0）。"""
    n = _num(v)
    if n is None:
        return "0"
    return "{:.1f}".format(max(0.0, min(100.0, n * 100.0)))


def _esc_raw(t):
    """原样 HTML 转义（不 strip——高亮切片的边缘空白是正文的一部分，不能裁）。"""
    return (str(t).replace("&", "&amp;").replace("<", "&lt;")
                  .replace(">", "&gt;").replace('"', "&quot;"))


_MD_ROW = re.compile(r"^\s*\|(.+)\|\s*$")
_MD_SEP = re.compile(r"^[\s|:\-]+$")


def _md_render(html):
    """把已转义+已高亮的回答文本里的 Markdown 渲染成 HTML（v3.9）。

    实测 400 条回答里加粗 393、列表 348、有序 321、标题 239、表格 85——模型几乎
    全程用 Markdown 作答，不解析就是满屏 `**星号**` 和 `|竖线|`，客户直接说"不像人话"。

    顺序很重要：**必须在 _hl_answer 之后调用**。高亮的区间是按原文偏移算的，
    先转 HTML 会让偏移全错；而此时串里唯一的真标签就是我们自己插的 <mark>，
    正则不会误伤（`&lt;` 之类已被转义成实体）。
    """
    lines = str(html or "").split("\n")
    out, i, in_ul, in_ol = [], 0, False, False

    def close():
        nonlocal in_ul, in_ol
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_ol:
            out.append("</ol>")
            in_ol = False

    while i < len(lines):
        ln = lines[i]
        # ① 表格：连续 |...| 行，第二行是分隔行才算表（否则是正文里的竖线）
        m = _MD_ROW.match(ln)
        if m and i + 1 < len(lines) and _MD_SEP.match(lines[i + 1] or "") \
                and "|" in (lines[i + 1] or ""):
            close()
            head = [c.strip() for c in m.group(1).split("|")]
            i += 2
            body = []
            while i < len(lines) and _MD_ROW.match(lines[i]):
                body.append([c.strip() for c in _MD_ROW.match(lines[i]).group(1).split("|")])
                i += 1
            out.append('<div class="md-tw"><table class="md-t"><thead><tr>'
                       + "".join("<th>{}</th>".format(c) for c in head)
                       + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join("<td>{}</td>".format(c) for c in row)
                                 + "</tr>" for row in body)
                       + "</tbody></table></div>")
            continue
        # ② 分隔线
        if re.match(r"^\s*(-{3,}|\*{3,})\s*$", ln):
            close()
            out.append('<hr class="md-hr">')
            i += 1
            continue
        # ③ 标题
        h = re.match(r"^\s*(#{1,6})\s+(.*)$", ln)
        if h:
            close()
            lvl = min(len(h.group(1)), 4)
            out.append('<div class="md-h md-h{}">{}</div>'.format(lvl, h.group(2).strip()))
            i += 1
            continue
        # ④ 列表
        ul = re.match(r"^\s*[-*+]\s+(.*)$", ln)
        ol = re.match(r"^\s*(\d+)[.、)]\s+(.*)$", ln)
        if ul:
            if in_ol:
                out.append("</ol>")
                in_ol = False
            if not in_ul:
                out.append('<ul class="md-l">')
                in_ul = True
            out.append("<li>{}</li>".format(ul.group(1)))
            i += 1
            continue
        if ol:
            if in_ul:
                out.append("</ul>")
                in_ul = False
            if not in_ol:
                out.append('<ol class="md-l">')
                in_ol = True
            out.append("<li>{}</li>".format(ol.group(2)))
            i += 1
            continue
        close()
        if ln.strip():
            out.append("<div>{}</div>".format(ln))
        i += 1
    close()
    s = "\n".join(out)
    # ⑤ 行内：加粗 / 行内代码。斜体不做——中文里 * 常是正文符号，误伤大于收益。
    # 长度上限按 HTML 串算，而品牌高亮会往里插 <mark class=… title=…> 约 48 字/个，
    # 上限设小了会让「**…品牌A…品牌B…**」这种整句加粗漏掉。
    # [^*\n] 已保证不跨行不跨下一个星号，放宽是安全的。
    s = re.sub(r"\*\*([^*\n]{1,600}?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"`([^`\n]{1,300}?)`", r'<code class="md-c">\1</code>', s)
    return s


def _hl_answer(text, brand, subjects, md=True):
    """回答原文 → 品牌提及高亮的 HTML（先算区间、逐段原样转义，转义与高亮互不污染）。

    md=True 时再过一遍 Markdown 渲染（模型答案几乎全是 Markdown）。"""
    t = str(text or "")
    parts, pos = [], 0
    for s, e, name in highlight.spans(t, subjects):
        parts.append(_esc_raw(t[pos:s]))
        cls = "hl-b" if name == brand else "hl-c"
        parts.append('<mark class="{}" title="{}">{}</mark>'.format(
            cls, _esc(name), _esc_raw(t[s:e])))
        pos = e
    parts.append(_esc_raw(t[pos:]))
    html = "".join(parts)
    return _md_render(html) if md else html


# ────────── 样式：官网 token + 官网组件纹理 ──────────
_CSS = """
:root{
  --blue:#1659E5; --blue-mid:#3D7FFF; --blue-light:#E8F0FF; --blue-bg:#F4F8FF;
  --orange:#FF7A00; --orange-lt:#FFF1E0;
  --black:#1A1A2E; --gray-bg:#F5F7FB; --gray-line:#E2E8F0; --gray-text:#6B7A99;
  --green:#00C28B; --green-lt:#E0F7EC; --purple:#8B5CF6; --purple-lt:#F1EBFF;
  --teal:#00AFA5; --teal-lt:#DFF4F2;
  --shadow-sm:0 1px 2px rgba(15,23,42,.04),0 1px 1px rgba(15,23,42,.03);
  --shadow-md:0 6px 24px -8px rgba(22,89,229,.12),0 2px 6px rgba(15,23,42,.04);
  --shadow-lg:0 24px 48px -16px rgba(22,89,229,.18),0 4px 12px rgba(15,23,42,.04);
  --radius-sm:8px; --radius:14px; --radius-lg:22px; --max:1120px;
}
*,*::before,*::after{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;font-family:"PingFang SC","Helvetica Neue","Inter",-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif;
  font-size:16px;line-height:1.6;color:var(--black);background:#fff;
  -webkit-font-smoothing:antialiased;overflow-x:hidden}
p,h1,h2,h3,h4,li,span,div{word-break:break-word;overflow-wrap:anywhere}
code{font-family:"SF Mono",Menlo,Consolas,monospace;font-size:12px;background:var(--gray-bg);
  border-radius:4px;padding:1px 6px}
.container{max-width:var(--max);margin:0 auto;padding:0 32px}

/* NAV（官网 sticky 毛玻璃） */
.nav{position:sticky;top:0;z-index:50;background:rgba(255,255,255,.85);
  backdrop-filter:saturate(180%) blur(12px);-webkit-backdrop-filter:saturate(180%) blur(12px);
  border-bottom:1px solid rgba(226,232,240,.7)}
.nav-inner{display:flex;align-items:center;justify-content:space-between;height:60px}
.brand{display:flex;align-items:center;gap:10px;font-weight:800;font-size:16px;letter-spacing:-.01em}
.brand-logo{width:30px;height:30px;object-fit:contain;display:block}
.brand small{font-weight:500;color:var(--gray-text);font-size:12.5px;margin-left:2px}
.nav-pill{display:inline-flex;align-items:center;padding:7px 16px;border-radius:999px;
  border:1px solid var(--gray-line);font-size:13px;font-weight:600;color:var(--gray-text)}

/* HERO（官网浅底 + 光斑，绝不做实心色横幅） */
.hero{position:relative;padding:72px 0 56px;overflow:hidden;background:
  radial-gradient(1200px 600px at 80% -10%,rgba(255,122,0,.07),transparent 60%),
  radial-gradient(1100px 700px at 10% 30%,rgba(22,89,229,.08),transparent 55%),
  linear-gradient(180deg,#fff 0%,var(--blue-bg) 70%,#fff 100%)}
.kicker{display:inline-flex;align-items:center;gap:8px;padding:6px 14px;border-radius:999px;
  background:#fff;border:1px solid var(--blue-light);font-size:13px;font-weight:600;
  color:var(--blue);box-shadow:var(--shadow-sm)}
.kicker .dot{width:6px;height:6px;border-radius:999px;background:var(--orange)}
h1.hero-title{margin:22px 0 14px;font-size:clamp(34px,4.4vw,54px);line-height:1.14;
  font-weight:800;letter-spacing:-.02em;color:var(--black)}
h1.hero-title .accent{color:var(--blue)}
h1.hero-title .underline{background-image:linear-gradient(180deg,transparent 65%,rgba(255,122,0,.32) 65%,rgba(255,122,0,.32) 92%,transparent 92%);background-repeat:no-repeat}
.hero-sub{font-size:17px;line-height:1.65;color:var(--gray-text);max-width:640px}
.hero-sub strong{color:var(--black);font-weight:600}
.hero-kpis{margin-top:38px;display:grid;grid-template-columns:repeat(4,1fr);gap:24px;max-width:720px}
.kpi .v{font-size:30px;font-weight:800;color:var(--orange);letter-spacing:-.01em;line-height:1.1}
.kpi .l{font-size:12.5px;color:var(--gray-text);margin-top:4px}
.hero-meta{margin-top:26px;font-size:13px;color:var(--gray-text)}

/* SECTION（官网居中大节头 + 交替底色） */
section{padding:72px 0}
section.alt{background:var(--gray-bg)}
.section-head{text-align:center;max-width:820px;margin:0 auto 44px}
.section-head .eyebrow{font-size:13px;font-weight:700;color:var(--orange);
  letter-spacing:.12em;text-transform:uppercase;margin-bottom:12px}
.section-head h2{font-size:clamp(26px,3vw,38px);line-height:1.2;letter-spacing:-.02em;
  font-weight:800;margin:0 0 12px}
.section-head h2 .accent{color:var(--blue)}
.section-head .sub{font-size:15.5px;color:var(--gray-text);line-height:1.6;margin:0}

/* 粉彩 moat 卡（数据概况） */
.moat-grid{display:grid;grid-template-columns:repeat(5,1fr);gap:18px}
.moat-card{padding:24px 22px;border-radius:var(--radius-lg);position:relative;overflow:hidden}
.moat-card.m1{background:var(--blue-light)}   .moat-card.m1 .mnum{color:var(--blue)}
.moat-card.m2{background:var(--orange-lt)}    .moat-card.m2 .mnum{color:var(--orange)}
.moat-card.m3{background:var(--green-lt)}     .moat-card.m3 .mnum{color:var(--green)}
.moat-card.m4{background:var(--purple-lt)}    .moat-card.m4 .mnum{color:var(--purple)}
.moat-card.m5{background:var(--teal-lt)}      .moat-card.m5 .mnum{color:var(--teal)}
.moat-card .mnum{font-size:30px;font-weight:900;letter-spacing:-.02em;line-height:1.05}
.moat-card .mlab{font-size:13px;font-weight:600;color:var(--black);opacity:.75;margin-top:8px}
.stat-meta{text-align:center;margin-top:22px;font-size:13px;color:var(--gray-text)}

/* 白卡三大指标（官网 why-card 纹理） */
.why-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:22px}
.why-card{display:flex;flex-direction:column;background:#fff;border-radius:var(--radius-lg);
  padding:32px 30px;border:1px solid var(--gray-line);
  transition:transform .2s ease,box-shadow .2s ease}
.why-card:hover{transform:translateY(-4px);box-shadow:var(--shadow-md)}
.why-card .num{font-size:13px;font-weight:800;letter-spacing:.12em;margin-bottom:14px;text-transform:uppercase}
.why-card.b1 .num{color:var(--blue)}
.why-card.b2 .num{color:var(--purple)}
.why-card.b3 .num{color:var(--orange)}
.why-card .big{font-size:46px;font-weight:800;letter-spacing:-.02em;line-height:1.05;margin:0 0 4px}
.why-card.b1 .big{color:var(--blue)}
.why-card.b2 .big{color:var(--black)}
.why-card.b3 .big{color:var(--orange)}
.why-card .nn{font-size:12.5px;font-weight:600;color:var(--gray-text);margin-bottom:12px}
.why-card p{margin:0;font-size:14px;line-height:1.7;color:var(--gray-text)}
.why-card .punch{margin-top:auto;padding-top:16px;border-top:1px solid var(--gray-line);
  font-size:13.5px;font-weight:700;line-height:1.5}
.why-card.b1 .punch{color:var(--blue)}
.why-card.b2 .punch{color:var(--purple)}
.why-card.b3 .punch{color:var(--orange)}
.note{max-width:860px;margin:20px auto 0;background:var(--blue-light);color:var(--blue);
  border-radius:var(--radius-sm);padding:10px 18px;font-size:13px;font-weight:600;line-height:1.6}

/* 卡壳（漏斗/信源共用白卡） */
.card{background:#fff;border:1px solid var(--gray-line);border-radius:var(--radius-lg);
  padding:28px 30px;box-shadow:var(--shadow-sm)}

/* 漏斗条形 */
.funnel-row{display:grid;grid-template-columns:180px 1fr 170px;gap:18px;align-items:center;
  padding:15px 0;border-bottom:1px solid var(--gray-line)}
.funnel-row:last-child{border-bottom:0}
.f-tier .t{font-weight:800;font-size:15px}
.f-tier .d{font-size:12px;color:var(--gray-text);line-height:1.5;margin-top:2px}
.f-track{height:14px;background:var(--gray-bg);border-radius:999px;overflow:hidden}
.f-fill{display:block;height:100%;border-radius:999px;background:linear-gradient(90deg,var(--blue),var(--blue-mid))}
.f-fill.l4{background:linear-gradient(90deg,var(--orange),#FF9D43)}
.f-val{text-align:right}
.f-val b{font-size:16px;font-weight:800}
.f-val span{display:block;font-size:12px;color:var(--gray-text)}
.insight{margin-top:20px;background:var(--blue-bg);border:1px solid var(--blue-light);
  border-left:4px solid var(--orange);border-radius:0 var(--radius) var(--radius) 0;
  padding:16px 20px;font-size:14px;line-height:1.7}
.insight b{color:var(--orange);margin-right:8px}
.footnote{margin-top:14px;font-size:12.5px;color:var(--gray-text);line-height:1.6}

/* 表格 */
.table-wrap{overflow-x:auto;background:#fff;border:1px solid var(--gray-line);border-radius:var(--radius)}
.table-wrap table{width:100%;border-collapse:collapse;font-size:14px;min-width:640px}
.table-wrap th{background:var(--gray-bg);color:var(--gray-text);font-size:12.5px;font-weight:700;
  text-align:left;padding:12px 16px;white-space:nowrap;letter-spacing:.02em}
.table-wrap td{padding:12px 16px;border-top:1px solid var(--gray-line);vertical-align:top}
tr.row-weighted td{background:var(--blue-light);font-weight:700}
tr.row-brand td{background:var(--blue-light);font-weight:700}

/* 信源条形 */
.bar-row{display:grid;grid-template-columns:160px 1fr 84px;gap:14px;align-items:center;padding:10px 0}
.bar-row .b-label{font-size:13.5px;font-weight:600}
.bar-row .b-label small{color:var(--gray-text);font-weight:500;margin-left:6px}
.b-track{height:10px;background:var(--gray-bg);border-radius:999px;overflow:hidden}
.b-fill{display:block;height:100%;border-radius:999px;background:linear-gradient(90deg,var(--blue),var(--blue-mid))}
.bar-row .b-val{text-align:right;font-size:13px;font-weight:700}

/* 印象双卡（粉彩 moat 纹理） */
.imp-grid{display:grid;grid-template-columns:1fr 1fr;gap:22px}
.imp-card{padding:28px 28px;border-radius:var(--radius-lg)}
.imp-card.pos{background:var(--green-lt)}
.imp-card.neg{background:var(--orange-lt)}
.imp-card .men{font-size:13px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;margin-bottom:12px}
.imp-card.pos .men{color:var(--green)}
.imp-card.neg .men{color:var(--orange)}
.imp-card ul{list-style:none;margin:0;padding:0}
.imp-card li{padding:8px 0 8px 16px;position:relative;font-size:14.5px;font-weight:600;line-height:1.55}
.imp-card li::before{content:"·";position:absolute;left:2px;top:7px;font-weight:800}
.imp-card details{margin-top:4px}
.imp-card summary{cursor:pointer;font-size:12.5px;font-weight:600;color:var(--gray-text)}
.imp-card .ev{margin-top:8px;background:rgba(255,255,255,.75);border-radius:var(--radius-sm);
  padding:12px 14px;font-size:13px;font-weight:400;line-height:1.65;color:var(--black)}
.extras{margin-top:22px;background:#fff;border:1px solid var(--gray-line);
  border-radius:var(--radius-lg);padding:24px 28px;font-size:14px;line-height:1.85;color:var(--gray-text)}
.extras b{color:var(--black)}

/* CTA 结论区（官网蓝渐变 + 橙光斑 + 玻璃 stats 面板） */
.cta-section{background:
  radial-gradient(800px 400px at 80% 20%,rgba(255,122,0,.15),transparent 60%),
  linear-gradient(135deg,var(--blue) 0%,#0F45BC 100%);
  padding:80px 0;color:#fff;position:relative;overflow:hidden}
.cta-section::before{content:"";position:absolute;top:-100px;right:-100px;width:360px;height:360px;
  background:rgba(255,122,0,.12);border-radius:50%;filter:blur(40px)}
.cta-inner{display:grid;grid-template-columns:1.35fr 1fr;gap:56px;align-items:center;position:relative}
.cta-section .eyebrow{font-size:13px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;
  color:#FFC78A;margin-bottom:14px}
.cta-section h2{font-size:clamp(28px,3.4vw,42px);line-height:1.18;margin:0 0 16px;
  font-weight:800;letter-spacing:-.02em}
.cta-section h2 .acc{color:#FFC78A}
.cta-section .sub{font-size:16px;line-height:1.75;opacity:.88;max-width:560px;margin:0}
.cta-stats{background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.14);
  border-radius:var(--radius-lg);padding:30px;display:grid;gap:22px}
.cta-stat{display:flex;align-items:baseline;gap:14px;padding-bottom:16px;
  border-bottom:1px solid rgba(255,255,255,.12)}
.cta-stat:last-child{border-bottom:0;padding-bottom:0}
.cta-stat .csv{font-size:30px;font-weight:800;color:#FFC78A;letter-spacing:-.01em;min-width:112px}
.cta-stat .csl{font-size:13.5px;opacity:.9;line-height:1.5}

/* 附录 */
.fold{background:#fff;border:1px solid var(--gray-line);border-radius:var(--radius);
  padding:0;margin-bottom:14px;overflow:hidden}
.fold summary{cursor:pointer;padding:16px 20px;font-size:14.5px;font-weight:700;list-style:none}
.fold summary::-webkit-details-marker{display:none}
.fold summary::before{content:"▸";margin-right:10px;color:var(--blue);font-size:12px}
.fold[open] summary::before{content:"▾"}
.fold-body{padding:0 20px 18px;font-size:13.5px;color:var(--gray-text);line-height:1.8}
.fold-body table{font-size:13px;border-collapse:collapse;width:100%}
.fold-body th,.fold-body td{text-align:left;padding:8px 10px;border-top:1px solid var(--gray-line)}
.claim{background:var(--green-lt);border-radius:var(--radius);padding:18px 22px;
  font-size:14px;font-weight:600;color:var(--black);margin-top:8px}
.claim b{color:var(--green)}

/* FOOTER（官网深蓝） */
footer{background:#0E1A33;color:rgba(255,255,255,.75);padding:36px 0;font-size:13.5px}
footer .brand{color:#fff}
footer .f-inner{display:flex;align-items:center;justify-content:space-between;gap:20px;flex-wrap:wrap}

/* v2.2 原始回复内嵌 + 检索词块 */
.ans{font-size:13px;line-height:1.75;color:var(--gray-text);
  background:#FAFBFF;border:1px solid #E8EDF7;border-radius:10px;padding:14px 16px;margin:8px 0}
.ans>div{margin:2px 0}
.ans .md-h{font-weight:700;color:#0E1A33;margin:12px 0 4px}
.ans .md-h1{font-size:15px}.ans .md-h2{font-size:14.5px}
.ans .md-h3{font-size:13.5px}.ans .md-h4{font-size:13px;color:#5B6779}
.ans .md-l{margin:4px 0 8px;padding-left:20px}
.ans .md-l li{margin:3px 0}
.ans .md-hr{border:0;border-top:1px solid #E8EDF7;margin:12px 0}
.ans .md-c{background:#EEF2FA;border-radius:4px;padding:1px 5px;font-size:12px;
  font-family:ui-monospace,Menlo,monospace}
.ans .md-tw{overflow-x:auto;margin:10px 0}
.ans .md-t{border-collapse:collapse;font-size:12.5px;min-width:100%}
.ans .md-t th{background:#F4F7FE;color:#0E1A33;font-weight:600;text-align:left;
  padding:6px 10px;border:1px solid #E8EDF7;white-space:nowrap}
.ans .md-t td{padding:6px 10px;border:1px solid #E8EDF7;vertical-align:top}
.qa{border:1px solid #E8EDF7;border-radius:10px;margin:8px 0;background:#fff}
.qa>summary{cursor:pointer;padding:10px 14px;font-size:14px;font-weight:600;list-style:none}
.qa>summary::-webkit-details-marker{display:none}
.qa[open]>summary{border-bottom:1px solid #E8EDF7}
.qa .qa-body{padding:10px 14px 14px}
.qa-tag{display:inline-block;font-size:12px;font-weight:700;border-radius:999px;
  padding:2px 10px;margin-left:8px;vertical-align:1px}
.qa-tag.hit{color:#0B7A45;background:#E7F8EF}
.qa-tag.miss{color:#8A94A6;background:#F1F3F8}
.sq{font-size:12.5px;color:var(--gray-text);margin:6px 0}
.sq code{background:#F4F6FB;border-radius:6px;padding:1px 6px}
.ans mark{border-radius:4px;padding:0 2px;font-style:normal}
.ans mark.hl-b{background:#FFE3C2;color:#8A4A00;font-weight:700}
.ans mark.hl-c{background:#DCE6FB;color:#123B8F}

/* RESPONSIVE */
@media(max-width:960px){
  .moat-grid{grid-template-columns:repeat(3,1fr)}
  .why-grid,.imp-grid{grid-template-columns:1fr}
  .cta-inner{grid-template-columns:1fr;gap:36px}
  .hero-kpis{grid-template-columns:repeat(2,1fr)}
}
@media(max-width:640px){
  .container{padding:0 20px}
  section{padding:52px 0}
  .moat-grid{grid-template-columns:repeat(2,1fr)}
  .funnel-row{grid-template-columns:1fr;gap:8px}
  .f-val{text-align:left}
  .bar-row{grid-template-columns:110px 1fr 64px}
}
"""


def _sec_head(eyebrow, title, sub=None):
    """官网居中节头：橙色大写 eyebrow + 800 字重大标题 + 灰副题。"""
    h = ['<div class="section-head">',
         '<div class="eyebrow">{}</div>'.format(_esc(eyebrow)),
         "<h2>{}</h2>".format(_esc(title))]
    if sub:
        h.append('<p class="sub">{}</p>'.format(_esc(sub)))
    h.append("</div>")
    return "".join(h)


def render_html(results):
    r = _d(results)
    meta = _d(r.get("meta"))
    brand = _s(meta.get("brand"), "目标品牌")
    industry = _s(meta.get("industry"))
    platforms = _platforms(meta)
    questions = [_d(q) for q in _l(r.get("questions"))]
    responses = [_d(x) for x in _l(r.get("responses"))]
    scores = [_d(x) for x in _l(r.get("scores"))]
    metrics = _d(r.get("metrics"))
    weighted = _view_weighted(metrics)
    natural_v = _view_natural(metrics)
    has_nat = _has_natural(metrics)
    by_tier = _d(metrics.get("by_tier"))
    sources = _d(r.get("sources"))
    impressions = _d(r.get("impressions"))
    rubric = _d(r.get("rubric"))

    by_intent_group = _d(metrics.get("by_intent_group"))
    outcomes = _d(metrics.get("outcomes"))
    search_behavior = _d(r.get("search_behavior"))
    plat_label = {p["tag"]: p["label"] for p in platforms if p.get("tag")}

    bm = _d(_d(weighted).get(brand))
    nm = _d(_d(natural_v).get(brand))
    n_brand, n_nat = _int(bm.get("n")), _int(nm.get("n"))
    n_q = _int(meta.get("n_questions"), len(questions))
    n_calls = _int(meta.get("n_calls"))
    end = _s(meta.get("collected_end"), "")
    report_date = end.split("T")[0] if end and "T" in end else _s(end, "—")
    start_s = _s(meta.get("collected_start"), "—").split("T")[0]
    competitors = [str(c) for c in _l(r.get("competitors"))]
    resp_by_id = {x.get("id"): x for x in responses}
    score_by_id = {x.get("response_id"): x for x in scores}
    nat_rank_v = _num(nm.get("avg_rank"))

    # 出品方署名随 meta.issuer 走；不传则用默认署名 GEO-Scope（不带 logo）。
    iss = _d(meta.get("issuer"))
    iss_name = _s(iss.get("name"), "GEO-Scope")
    default_iss = iss_name == "GEO-Scope"
    iss_small = _s(iss.get("small"), "")
    iss_tagline = _s(iss.get("tagline"), "GEO 测评")
    iss_logo = _s(iss.get("logo"), LOGO_DATA_URI if default_iss else "")

    def _brand_mark(small_text):
        img = ('<img class="brand-logo" src="{}" alt="{}" width="30" height="30">'.format(
            iss_logo, _esc(iss_name)) if iss_logo and iss_logo != "—" else "")
        small = "<small>{}</small>".format(_esc(small_text)) if small_text and small_text != "—" else ""
        return '<div class="brand">{}{}{}</div>'.format(img, _esc(iss_name), small)

    H = ['<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">',
         '<meta name="viewport" content="width=device-width, initial-scale=1">',
         "<title>「{}」GEO 摸底诊断报告 · {}</title>".format(_esc(brand), _esc(iss_name)),
         "<style>{}</style></head><body>".format(_CSS)]

    # ── NAV ──
    H.append('<nav class="nav"><div class="container nav-inner">')
    H.append(_brand_mark(iss_tagline))
    H.append('<span class="nav-pill">诊断报告 · {}</span>'.format(_esc(report_date)))
    H.append("</div></nav>")

    # ── HERO（浅底 + KPI 条） ──
    H.append('<header class="hero"><div class="container">')
    H.append('<span class="kicker"><span class="dot"></span>GEO SCOPE · 生成式引擎优化摸底</span>')
    H.append('<h1 class="hero-title">「<span class="accent">{}</span>」'
             '<span class="underline">GEO 摸底诊断报告</span></h1>'.format(_esc(brand)))
    H.append('<p class="hero-sub">以真实用户视角，在 <strong>{}</strong> 个 AI 入口发起 '
             "<strong>{}</strong> 次真实接口调用，逐条记录模型回答，"
             "量化品牌在 AI 答案中的露出、排名与推荐倾向。</p>".format(
                 max(len(platforms), 1), n_calls))
    H.append('<div class="hero-kpis">')
    for v, l in [(_pct(nm.get("exposure_rate"), default="0.0%"), "自然露出率（L1–L3）"),
                 (_rank(nm.get("avg_rank")) if nat_rank_v is not None else "—", "自然排名"),
                 (_rec(bm.get("avg_recommend")), "推荐值（点名口碑）"),
                 (_int(sources.get("total_citations")), "捕获引用信源")]:
        H.append('<div class="kpi"><div class="v">{}</div><div class="l">{}</div></div>'.format(v, _esc(l)))
    H.append("</div>")
    H.append('<p class="hero-meta">行业：{} · 采集时间窗：{} ~ {} · 加权口径：{} · 出品：{}</p>'.format(
        _esc(industry), _esc(start_s), _esc(report_date), _esc(_weight_note(platforms)),
        _esc(iss_name)))
    H.append("</div></header>")

    # ── 01 数据概况（粉彩 moat 卡） ──
    H.append('<section><div class="container">')
    H.append(_sec_head("01 · Overview", "数据概况", "所有数字来自真实接口调用，原始响应逐条落盘，可复核。"))
    H.append('<div class="moat-grid">')
    stat_items = [(n_q, "分层测试问题"), (n_calls, "真实接口调用"),
                  (max(len(platforms), 1), "AI 平台入口"), (len(competitors), "对照竞品"),
                  (_int(sources.get("total_citations")), "捕获引用信源")]
    for i, (v, l) in enumerate(stat_items, 1):
        H.append('<div class="moat-card m{}"><div class="mnum">{}</div>'
                 '<div class="mlab">{}</div></div>'.format(i, v, _esc(l)))
    H.append("</div>")
    H.append('<p class="stat-meta">采集时间窗 {} ~ {}，双平台并行采集，断点续采保证零遗漏。</p>'.format(
        _esc(start_s), _esc(report_date)))
    H.append("</div></section>")

    # ── 02 核心指标（why-card 白卡三连） ──
    H.append('<section class="alt"><div class="container">')
    cal = "露出率与排名取自然口径（L1–L3，剔除点名题）" if has_nat else "双平台加权合成"
    H.append(_sec_head("02 · Core Metrics", "核心GEO指标", "「{}」三项必要指标，{}。".format(brand, cal)))
    H.append('<div class="why-grid">')
    H.append('<div class="why-card b1"><div class="num">Visibility · 自然露出率</div>'
             '<div class="big">{}</div><div class="nn">n={}</div>'
             "<p>用户不点名品牌的自然提问下，AI 回答提及「{}」的比例——品牌真实的 AI 可见度。</p>"
             '<div class="punch">自然流量的入场券</div></div>'.format(
                 _pct(nm.get("exposure_rate"), default="0.0%"), n_nat, _esc(brand)))
    H.append('<div class="why-card b2"><div class="num">Ranking · 自然排名</div>'
             '<div class="big">{}</div><div class="nn">n={}</div>'
             "<p>自然语境下被提及时在推荐序列中的平均位次，越小越靠前；点名题的恒真位次不计入。</p>"
             '<div class="punch">在推荐列表里的座次</div></div>'.format(
                 _rank(nm.get("avg_rank")) if nat_rank_v is not None else "—", n_nat))
    H.append('<div class="why-card b3"><div class="num">Sentiment · 推荐值</div>'
             '<div class="big">{}</div><div class="nn">n={}</div>'
             "<p>被提及（含点名题）时，AI 按自建评分标准（0~1）的推荐倾向自评——存量口碑。</p>"
             '<div class="punch">被想起时，AI 怎么说你</div></div>'.format(
                 _rec(bm.get("avg_recommend")), n_brand))
    H.append("</div>")
    if has_nat:
        H.append('<div class="note">参考：全口径露出率（含点名题）{}（n={}）——点名题必然提及，仅作对照。'
                 "加权口径：{}，公式见附录。</div>".format(
                     _pct(bm.get("exposure_rate"), default="0.0%"), n_brand,
                     _esc(_weight_note(platforms))))
    else:
        H.append('<div class="note">加权口径：{}，公式见附录。</div>'.format(_esc(_weight_note(platforms))))
    rn = _rank_note(questions, responses)
    if rn:
        H.append('<div class="note">{}</div>'.format(_esc(rn)))
    H.append("</div></section>")

    # ── 03 梯度漏斗 ──
    H.append('<section><div class="container">')
    H.append(_sec_head("03 · Tier Funnel", "梯度漏斗",
                       "从「只有痛点」到「点名品牌」四层用户旅程，逐层考察「{}」的露出表现。".format(brand)))
    H.append('<div class="card">')
    for tier in _tiers_present(by_tier):
        tm = _d(_d(by_tier.get(tier)).get(brand))
        er = tm.get("exposure_rate")
        n_txt = ("露出 {} · 排名 {} · n={}".format(_pct(er, default="0.0%"),
                 _rank(tm.get("avg_rank")), _int(tm.get("n"))) if tm else "本层暂无样本")
        fill_cls = "f-fill l4" if tier == "L4" else "f-fill"
        H.append('<div class="funnel-row"><div class="f-tier"><div class="t">{}</div>'
                 '<div class="d">{}</div></div>'
                 '<div class="f-track"><span class="{}" style="width:{}%"></span></div>'
                 '<div class="f-val"><b>{}</b><span>{}</span></div></div>'.format(
                     _esc(_TIER_LABEL.get(tier, tier)), _esc(_TIER_DEF.get(tier, "—")),
                     fill_cls, _w100(er), _pct(er, default="0.0%"), _esc(n_txt)))
    H.append("</div>")
    H.append('<div class="insight"><b>落差解读</b>{}</div>'.format(_esc(_funnel_insight(brand, by_tier))))
    H.append('<p class="footnote">{}</p>'.format(_esc(FUNNEL_NOTE)))
    if by_intent_group:
        H.append('<div class="table-wrap" style="margin-top:28px"><table><thead><tr>'
                 "<th>意图切片（自然口径）</th><th>「{}」露出率</th><th>竞品最高</th><th>n</th></tr></thead><tbody>".format(_esc(brand)))
        for gname, gview in by_intent_group.items():
            gv = _d(gview)
            gbm = _d(gv.get(brand))
            best_name, best_exp = None, None
            for name, m in gv.items():
                if name == brand:
                    continue
                e = _num(_d(m).get("exposure_rate"))
                if e is not None and (best_exp is None or e > best_exp):
                    best_name, best_exp = name, e
            best = "{}（{}）".format(_esc(best_name), _pct(best_exp)) if best_name else "—"
            H.append("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                _esc(gname), _pct(gbm.get("exposure_rate"), default="0.0%"), best, _int(gbm.get("n"))))
        H.append("</tbody></table></div>")
        H.append('<p class="footnote">意图组由题目 intent 字段按有序关键词表机械归组（首中即归、'
                 "L4 点名题不参与，规则全文见附录），回答「品牌在哪类用户意图中缺席」。</p>")
    H.append("</div></section>")

    # ── 04 双模型对比 ──
    H.append('<section class="alt"><div class="container">')
    H.append(_sec_head("04 · Dual Model", "双模型对比",
                       "分平台明细与加权值并排展示——加权口径全透明，不给黑箱数。"))
    H.append('<div class="table-wrap"><table><thead><tr>'
             "<th>平台</th><th>模型</th><th>权重</th><th>露出率</th><th>平均排名</th><th>推荐值</th><th>n</th></tr></thead><tbody>")
    bp = _d(metrics.get("by_platform"))
    for p in platforms:
        pm = _d(_d(bp.get(p["tag"])).get(brand))
        H.append("<tr><td>{}</td><td><code>{}</code></td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            _esc(p["label"]), _esc(p["model"]), _wpct(p["weight"]),
            _pct(pm.get("exposure_rate"), default="0.0%"),
            _rank(pm.get("avg_rank")), _rec(pm.get("avg_recommend")), _int(pm.get("n"))))
    H.append('<tr class="row-weighted"><td>加权合成</td><td>—</td><td>100%</td>'
             "<td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                 _pct(bm.get("exposure_rate"), default="0.0%"),
                 _rank(bm.get("avg_rank")), _rec(bm.get("avg_recommend")), _int(bm.get("n"))))
    H.append("</tbody></table></div>")
    H.append('<p class="footnote">口径：本表为全口径（含点名题），用于展示两模型差异与加权构成；'
             "头部指标的自然口径见「核心GEO指标」。</p>")
    H.append("</div></section>")

    # ── 05 竞品对比 ──
    H.append('<section><div class="container">')
    comp_sub = ("各主体在同一批自然语境问题（L1–L3）上的加权表现——竞品同台的公平战场。"
                if has_nat else "各主体在同一批问题上的加权表现，口径与核心指标一致。")
    H.append(_sec_head("05 · Competitive Matrix", "竞品对比", comp_sub))
    H.append('<div class="table-wrap"><table><thead><tr>'
             "<th>主体</th><th>露出率</th><th>平均排名</th><th>推荐值</th><th>n</th></tr></thead><tbody>")
    subjects = sorted(((str(k), _d(v)) for k, v in _d(natural_v).items()), key=_subject_sort_key)
    for name, m in subjects:
        cls = ' class="row-brand"' if name == brand else ""
        H.append("<tr{}><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            cls, _esc(name), _pct(m.get("exposure_rate"), default="0.0%"),
            _rank(m.get("avg_rank")), _rec(m.get("avg_recommend")), _int(m.get("n"))))
    if not subjects:
        H.append('<tr><td colspan="5">本轮暂无可对比的主体数据。</td></tr>')
    H.append("</tbody></table></div>")
    H.append('<div class="insight"><b>结论</b>{}</div>'.format(_esc(_compete_conclusion(brand, natural_v))))
    H.append('<p class="footnote">推荐值对每个被提及主体在其被提及的回答上逐条评审（同一评分标准）；'
             "从未被提及则为 —。</p>")
    nat_out = _d(outcomes.get("natural"))
    if nat_out:
        thr = _num(outcomes.get("threshold"))
        H.append('<div class="table-wrap" style="margin-top:28px"><table><thead><tr>'
                 "<th>结局分布（自然口径）</th><th>未露出</th><th>提及·未推荐</th><th>提及·推荐</th><th>提及·未评</th></tr></thead><tbody>")
        for name, dist in nat_out.items():
            cls = ' class="row-brand"' if name == brand else ""
            H.append("<tr{}><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                cls, _esc(name), _esc(_outcome_cell(dist, "未露出")),
                _esc(_outcome_cell(dist, "提及·未推荐")), _esc(_outcome_cell(dist, "提及·推荐")),
                _esc(_outcome_cell(dist, "提及·未评"))))
        H.append("</tbody></table></div>")
        note = ("每条回答对每个主体归入且仅归入一态；评审值 ≥ {} 记为推荐，未评=提及但评审缺档。".format(
            _rec(thr) if thr is not None else "0.60"))
        l4b = _d(_d(outcomes.get("l4")).get(brand))
        if l4b:
            note += (" 点名语境（L4）下「{}」共 {} 条：推荐 {} / 未推荐 {} / 未评 {} / 未露出 {}——"
                     "存量口碑的离散读法，与自然口径分开呈现。".format(
                         brand, _int(l4b.get("n")), _int(l4b.get("提及·推荐")),
                         _int(l4b.get("提及·未推荐")), _int(l4b.get("提及·未评")),
                         _int(l4b.get("未露出"))))
        H.append('<p class="footnote">{}</p>'.format(_esc(note)))
    H.append("</div></section>")

    # ── 06 信源聚类 ──
    H.append('<section class="alt"><div class="container">')
    H.append(_sec_head("06 · Source Clusters", "信源聚类",
                       "AI 回答引用了谁——信源集中度决定 PR 投放的杠杆效率。"))
    clusters = [_d(c) for c in _l(sources.get("clusters"))][:10]
    H.append('<div class="card">')
    if clusters:
        top = max(_int(c.get("count"), 1) for c in clusters) or 1
        for c in clusters:
            H.append('<div class="bar-row"><div class="b-label">{}<small>{}</small></div>'
                     '<div class="b-track"><span class="b-fill" style="width:{:.1f}%"></span></div>'
                     '<div class="b-val">{} 次</div></div>'.format(
                         _esc(c.get("site")), _esc(c.get("domain"), ""),
                         max(4.0, _int(c.get("count")) / top * 100), _int(c.get("count"))))
    else:
        H.append('<p class="footnote">本轮未捕获可聚类的引用信源。</p>')
    H.append("</div>")
    H.append('<div class="insight"><b>PR 杠杆</b>{}</div>'.format(_esc(_pr_conclusion(sources))))
    sb_plat = _d(search_behavior.get("by_platform"))
    if sb_plat:
        H.append('<div style="margin-top:36px">')
        H.append(_sec_head("06b · Search Behavior", "检索行为：模型搜了什么",
                           "信源回答「模型在读谁」，检索词回答更上游的问题——模型替用户敲进搜索框的原话，逐条取自 web_search 调用记录。"))
        H.append('<div class="table-wrap"><table><thead><tr>'
                 "<th>平台</th><th>联网触发</th><th>触发率</th><th>检索调用</th><th>检索词条数</th></tr></thead><tbody>")
        for tag, st in sb_plat.items():
            sd = _d(st)
            H.append("<tr><td>{}</td><td>{}/{}</td><td>{}</td><td>{} 次</td><td>{} 条</td></tr>".format(
                _esc(plat_label.get(tag, tag)), _int(sd.get("n_with_search")),
                _int(sd.get("n_records")), _pct(sd.get("trigger_rate")),
                _int(sd.get("n_calls")), _int(sd.get("n_queries"))))
        H.append("</tbody></table></div>")
        biq = [(name, _d(v)) for name, v in _d(search_behavior.get("brand_in_queries")).items()
               if _int(_d(v).get("natural")) or _int(_d(v).get("l4"))]
        if biq:
            H.append('<div class="table-wrap" style="margin-top:16px"><table><thead><tr>'
                     "<th>检索词层品牌心智</th><th>自然语境命中</th><th>点名语境命中</th></tr></thead><tbody>")
            for name, v in sorted(biq, key=lambda kv: -_int(kv[1].get("natural"))):
                cls = ' class="row-brand"' if name == brand else ""
                H.append("<tr{}><td>{}</td><td>{} 条</td><td>{} 条</td></tr>".format(
                    cls, _esc(name), _int(v.get("natural")), _int(v.get("l4"))))
            H.append("</tbody></table></div>")
            H.append('<p class="footnote">自然语境（L1–L3）下模型主动把品牌写进检索词——'
                     "比「回答提及」更上游的心智信号：搜谁 → 读谁 → 说谁。</p>")
        terms = [_d(t) for t in _l(search_behavior.get("top_terms"))][:12]
        if terms:
            H.append('<div class="sq"><b>高频检索词段</b>（品牌需要赢下的真实搜索面）：{}</div>'.format(
                " ".join("<code>{}</code>×{}".format(_esc(t.get("term")), _int(t.get("count")))
                         for t in terms)))
        H.append('<p class="footnote">未触发联网的回答为纯模型记忆作答——该比例越高，品牌越依赖训练语料中的既有印象而非实时内容。</p>')
        H.append("</div>")
    H.append("</div></section>")

    # ── 07 印象与建议（粉彩双卡 + details 证据） ──
    H.append('<section><div class="container">')
    H.append(_sec_head("07 · Perception", "印象与建议",
                       "AI 被点名时给出的正/负面评价聚类，每条挂原始回答证据。"))
    H.append('<div class="imp-grid">')
    for key, cls, men in (("positive", "pos", "Positive · 正面印象"),
                          ("negative", "neg", "Negative · 负面印象")):
        items = [_d(i) for i in _l(impressions.get(key))]
        H.append('<div class="imp-card {}"><div class="men">{}</div><ul>'.format(cls, men))
        if items:
            for it in items:
                rid = _s(it.get("evidence_response_id"), "")
                H.append("<li>{}".format(_esc(it.get("title"))))
                resp = _d(resp_by_id.get(rid))
                if resp:
                    sc = _d(score_by_id.get(rid))
                    ev = []
                    if sc.get("evidence_quote"):
                        ev.append("<b>评审引文（推荐值评分依据）：</b>{}".format(_esc(sc.get("evidence_quote"))))
                    ans = _s(resp.get("answer_text"), "")
                    if ans != "—":
                        ev.append("<b>回答节选：</b>{}".format(_esc(ans[:160])))
                    ev.append("<b>原始文件：</b><code>{}</code>".format(_esc(resp.get("raw_file"))))
                    H.append("<details><summary>证据 · {}</summary>"
                             '<div class="ev">{}</div></details>'.format(_esc(rid), "<br>".join(ev)))
                H.append("</li>")
        else:
            H.append("<li>本轮暂无归纳条目。</li>")
        H.append("</ul></div>")
    H.append("</div>")
    extras = _s(r.get("extras_freeform"), "")
    if extras != "—":
        H.append('<div class="extras"><b>附加观察</b><br>{}</div>'.format(
            _esc(extras).replace("①", "<br><b>①</b>").replace("②", "<br><b>②</b>")
                        .replace("③", "<br><b>③</b>").replace("④", "<br><b>④</b>")
                        .replace("⑤", "<br><b>⑤</b>")))
    H.append("</div></section>")

    # ── 08 诊断结论（官网 CTA 纹理：蓝渐变 + 玻璃 stats） ──
    H.append('<section class="cta-section"><div class="container cta-inner">')
    H.append("<div>")
    H.append('<div class="eyebrow">08 · Verdict</div>')
    H.append('<h2>被点名时答得上，<br>自然入口<span class="acc">谁在替你回答？</span></h2>')
    H.append('<p class="sub">自然语境的露出与排名是 GEO 的主战场：这部分缺席的份额，'
             "正在被竞品与第三方信源占据。以上每个数字都可回溯到原始回答文件复核。</p>")
    H.append("</div>")
    H.append('<div class="cta-stats">')
    H.append('<div class="cta-stat"><div class="csv">{}</div><div class="csl">「{}」自然露出率（L1–L3，n={}）</div></div>'.format(
        _pct(nm.get("exposure_rate"), default="0.0%"), _esc(brand), n_nat))
    comp_items = [(n, _d(m)) for n, m in _d(natural_v).items() if n != brand]
    top_comp = max(comp_items, key=lambda kv: _num(kv[1].get("exposure_rate")) or 0.0, default=None)
    if top_comp:
        H.append('<div class="cta-stat"><div class="csv">{}</div><div class="csl">自然露出最高竞品「{}」——差距即优化空间</div></div>'.format(
            _pct(top_comp[1].get("exposure_rate"), default="0.0%"), _esc(top_comp[0])))
    H.append('<div class="cta-stat"><div class="csv">{}</div><div class="csl">被点名时的推荐值（n={}）——口碑基础仍在</div></div>'.format(
        _rec(bm.get("avg_recommend")), n_brand))
    H.append("</div>")
    H.append("</div></section>")

    # ── 附录 · 证据链 ──
    H.append('<section class="alt"><div class="container">')
    H.append(_sec_head("Appendix", "附录 · 证据链", "题库、评分标准、加权公式与原始文件——每个数字可复核。"))
    for tier in _tiers_present({q.get("tier"): 1 for q in questions if q.get("tier")}):
        tier_qs = [q for q in questions if _s(q.get("tier"), "") == tier]
        if not tier_qs:
            continue
        H.append('<details class="fold"><summary>{}（{} 题）</summary><div class="fold-body"><ol>'.format(
            _esc(_TIER_LABEL.get(tier, tier)), len(tier_qs)))
        for q in tier_qs:
            H.append("<li>{}　<small>{} · {}</small></li>".format(
                _esc(q.get("text")), _esc(_KIND_LABEL.get(_s(q.get("kind"), ""), "")),
                _esc(q.get("persona"))))
        H.append("</ol></div></details>")
    untiered = [q for q in questions if not _s(q.get("tier"), "")]
    if untiered:
        H.append('<details class="fold"><summary>问题全列表（{} 题）</summary><div class="fold-body"><ol>'.format(len(untiered)))
        for q in untiered:
            H.append("<li>{}</li>".format(_esc(q.get("text"))))
        H.append("</ol></div></details>")
    H.append('<details class="fold"><summary>推荐值评分标准（rubric · 由模型自建：{}）</summary>'
             '<div class="fold-body"><table><thead><tr><th>分值</th><th>档位</th><th>判定依据</th></tr></thead><tbody>'.format(
                 _esc(rubric.get("generated_by"))))
    for lv in _l(rubric.get("levels")):
        lvd = _d(lv)
        H.append("<tr><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            _rec(lvd.get("score")), _esc(lvd.get("label")), _esc(lvd.get("criteria"), "—")))
    H.append("</tbody></table></div></details>")
    H.append('<details class="fold" open><summary>平台清单与加权公式</summary><div class="fold-body"><ul>')
    for p in platforms:
        H.append("<li>{}：<code>{}</code>（权重 {}）</li>".format(
            _esc(p["label"]), _esc(p["model"]), _wpct(p["weight"])))
    H.append("</ul><p>{}</p></div></details>".format(_esc(_weight_formula(platforms))))
    rules = [_d(x) for x in _l(meta.get("intent_group_rules"))]
    if rules:
        H.append('<details class="fold"><summary>意图分组规则（机械关键词表，无人工裁量）</summary>'
                 '<div class="fold-body"><table><thead><tr><th>意图组</th><th>关键词（有序，首中即归组）</th></tr></thead><tbody>')
        for ru in rules:
            kws = "、".join(str(k) for k in _l(ru.get("keywords"))) or "（兜底组：未命中前列关键词的全部意图）"
            H.append("<tr><td>{}</td><td>{}</td></tr>".format(_esc(ru.get("group")), _esc(kws)))
        H.append("</tbody></table></div></details>")

    # v2.2 原始回复速查：证据链一键可读（不必翻 raw/ 目录），逐层折叠防页面过长
    # v2.5 提及高亮：品牌=橙、竞品=蓝（竞品别名不入契约，按名称直匹配）
    hl_subjects = {brand: [str(a) for a in _l(meta.get("aliases"))]}
    for c in competitors:
        hl_subjects[c] = [c]
    resp_by_qid = {}
    for x in responses:
        resp_by_qid.setdefault(x.get("question_id"), []).append(x)
    if resp_by_qid:
        for tier in _tiers_present({q.get("tier"): 1 for q in questions if q.get("tier")}):
            tier_qs = [q for q in questions if _s(q.get("tier"), "") == tier and q.get("id") in resp_by_qid]
            if not tier_qs:
                continue
            n_resp = sum(len(resp_by_qid[q["id"]]) for q in tier_qs)
            H.append('<details class="fold"><summary>原始回复速查 · {}（{} 题 · {} 条回答）</summary>'
                     '<div class="fold-body">'.format(
                         _esc(_TIER_LABEL.get(tier, tier)), len(tier_qs), n_resp))
            for q in tier_qs:
                rs = resp_by_qid[q["id"]]
                badges = "".join('<span class="qa-tag {}">{}{}</span>'.format(
                    "hit" if x.get("mentioned") else "miss",
                    _esc(plat_label.get(x.get("platform_tag"), x.get("platform_tag")), ""),
                    " ✓" if x.get("mentioned") else " —") for x in rs)
                H.append('<details class="qa"><summary>{} · {}{}</summary><div class="qa-body">'.format(
                    _esc(q.get("id")), _esc(q.get("text")), badges))
                for x in sorted(rs, key=lambda v: [p["tag"] for p in platforms].index(v.get("platform_tag"))
                                if v.get("platform_tag") in [p["tag"] for p in platforms] else 99):
                    order = "、".join(str(b) for b in _l(x.get("brand_order"))) or "无任何在测品牌出现"
                    H.append("<p><b>{}</b>　提及品牌：{}　·　引用 {} 条</p>".format(
                        _esc(plat_label.get(x.get("platform_tag"), x.get("platform_tag"))),
                        _esc(order), len(_l(x.get("citations")))))
                    sqs = [str(sq) for sq in _l(x.get("search_queries")) if _s(sq, "")]
                    if sqs:
                        H.append('<div class="sq">检索词：{}</div>'.format(
                            " ".join("<code>{}</code>".format(_esc(sq)) for sq in sqs)))
                    ans = _s(x.get("answer_text"), "")
                    if ans != "—":
                        H.append('<div class="ans">{}</div>'.format(
                            _hl_answer(ans, brand, hl_subjects)))
                H.append("</div></details>")
            H.append("</div></details>")

    H.append('<details class="fold"><summary>原始响应文件（{} 份）</summary><div class="fold-body">'.format(len(responses)))
    H.append("<p>{}</p></div></details>".format(
        "<br>".join("<code>{}</code>".format(_esc(x.get("raw_file"))) for x in responses[:400])))
    qv = _s(meta.get("qbank_version"), "")
    qv_txt = ("题库版本 <code>{}</code>（内容哈希，复测须同版本方可直接对比）。".format(_esc(qv))
              if qv else "")
    H.append('<div class="claim"><b>真实数据声明：</b>所有数据来自真实接口调用，原始响应逐条存档于 '
             "<code>data/raw/</code>，评审证据与评分标准全部落盘，可逐项复核，无任何虚构数据。{}</div>".format(qv_txt))
    H.append("</div></section>")

    # ── FOOTER ──
    H.append('<footer><div class="container f-inner">')
    H.append(_brand_mark(iss_small))
    H.append("<div>{}报告日期 {}</div>".format(
        "GEO-Scope 生成 · " if default_iss else "", _esc(report_date)))
    H.append("</div></footer>")

    H.append("</body></html>")
    return "".join(H)
