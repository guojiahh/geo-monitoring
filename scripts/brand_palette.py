#!/usr/bin/env python3
"""从品牌官网提取视觉元素（颜色、品牌色变量、字体、标志颜色），生成「品牌视觉来源」记录。

用法（在项目根目录）：
  python3 scripts/brand_palette.py --url https://www.品牌官网/ \
      --logo reports/<品牌>/<批次>/01-资料/<官方标志>.svg \
      --out reports/<品牌>/<批次>/01-资料/品牌视觉来源.json

只读公开页面，不登录、不提交表单；请求头使用通用名称，不携带任何个人信息。
结果里的 suggested 只是按出现频率给的建议，最终配色须人工对照官网确认后写进页面内容的 theme。
官网若由脚本动态渲染、读不到样式，可把浏览器另存的 HTML/CSS 用 --file 传入。
"""
from __future__ import annotations

import argparse
import colorsys
import hashlib
import json
import re
import sys
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) brand-palette-reader/1.0"
MAX_BYTES = 4_000_000
MAX_SHEETS = 12
BJ = timezone(timedelta(hours=8))

HEX = re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b")
RGB = re.compile(r"rgba?\(\s*(\d{1,3})[\s,]+(\d{1,3})[\s,]+(\d{1,3})(?:[\s,/]+([\d.]+%?))?\s*\)")
VAR = re.compile(r"(--[\w-]*(?:brand|primary|accent|main|theme|secondary|highlight|key)[\w-]*)\s*:\s*([^;}{]+)", re.I)
FONT = re.compile(r"font-family\s*:\s*([^;}{]+)", re.I)
# 常见网页组件库与系统控件的默认色：出现频率高但不是品牌色（Ant Design、Bootstrap、Element、Vant、Swiper、iOS）
FRAMEWORK = {
    "#1890ff", "#1677ff", "#40a9ff", "#096dd9", "#ff4d4f", "#52c41a", "#faad14", "#13c2c2", "#722ed1", "#eb2f96",
    "#007bff", "#0d6efd", "#dc3545", "#28a745", "#198754", "#ffc107", "#17a2b8", "#0dcaf0", "#6c757d", "#6610f2",
    "#409eff", "#67c23a", "#e6a23c", "#f56c6c", "#909399",
    "#1989fa", "#ee0a24", "#07c160", "#ff976a",
    "#007aff", "#ff3b30", "#34c759", "#ff9500", "#5856d6",
}
FRAMEWORK_VARS = re.compile(r"^--(?:swiper|bs|ant|el|van|tw|mdc|mat|chakra|v-)", re.I)


def fetch(url: str) -> tuple[str, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,text/css,*/*"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        body = resp.read(MAX_BYTES + 1)[:MAX_BYTES]
        charset = resp.headers.get_content_charset() or "utf-8"
        return resp.geturl(), body.decode(charset, errors="replace")


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sheets, self.inline, self.meta, self.svgs = [], [], {}, []
        self._style = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link" and "stylesheet" in (a.get("rel") or "") and a.get("href"):
            self.sheets.append(a["href"])
        elif tag == "meta" and a.get("name") in ("theme-color", "msapplication-TileColor"):
            self.meta[a["name"]] = a.get("content")
        elif tag == "style":
            self._style = True
        if a.get("style"):
            self.inline.append(a["style"])
        for key in ("fill", "stroke", "stop-color"):
            if a.get(key):
                self.svgs.append(a[key])

    def handle_endtag(self, tag):
        if tag == "style":
            self._style = False

    def handle_data(self, data):
        if self._style:
            self.inline.append(data)


def norm(token: str) -> str | None:
    """颜色写法 → #rrggbb；透明度低于 0.5 的颜色不计（多为遮罩、阴影）。"""
    token = token.strip()
    m = RGB.fullmatch(token)
    if m:
        r, g, b, alpha = m.groups()
        if alpha:
            a = float(alpha.rstrip("%")) / (100 if alpha.endswith("%") else 1)
            if a < .5:
                return None
        return "#{:02x}{:02x}{:02x}".format(*(min(255, int(x)) for x in (r, g, b)))
    if HEX.fullmatch(token):
        h = token[1:].lower()
        if len(h) in (3, 4):
            if len(h) == 4 and int(h[3], 16) < 8:
                return None
            h = "".join(c * 2 for c in h[:3])
        elif len(h) == 8:
            if int(h[6:], 16) < 128:
                return None
            h = h[:6]
        return "#" + h
    return None


def colors_in(text: str) -> Counter:
    found = Counter()
    for m in HEX.finditer(text):
        c = norm(m.group(0))
        if c:
            found[c] += 1
    for m in RGB.finditer(text):
        c = norm(m.group(0))
        if c:
            found[c] += 1
    return found


def rgb(hexcolor: str) -> tuple[float, float, float]:
    return tuple(int(hexcolor[i:i + 2], 16) / 255 for i in (1, 3, 5))


def luminance(hexcolor: str) -> float:
    def ch(c):
        return c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in rgb(hexcolor))
    return .2126 * r + .7152 * g + .0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return round((la + .05) / (lb + .05), 2)


def describe(hexcolor: str) -> dict:
    h, l, s = colorsys.rgb_to_hls(*rgb(hexcolor))
    kind = "neutral" if s < .12 or l < .04 or l > .97 else "chromatic"
    if kind == "neutral" and l < .25:
        kind = "dark"
    return {"hex": hexcolor, "kind": kind, "hue": round(h * 360), "lightness": round(l, 3),
            "saturation": round(s, 3), "contrast_on_white": contrast(hexcolor, "#ffffff")}


def suggest(colors: list[dict], logo: list[str], variables: dict) -> dict:
    """按频率给建议：primary 优先取标志色，其次品牌色变量，再次高频深色/彩色；accent 取与 primary 色相不同的高频彩色。"""
    ranked = [c for c in colors if c["kind"] != "neutral" or c["lightness"] < .25]
    primary, why = None, ""
    logo_cols = [describe(c) for c in logo if c not in ("#ffffff",)]
    if logo_cols:
        primary, why = logo_cols[0]["hex"], "官方标志填充色"
    if not primary:
        for name, value in variables.items():
            c = norm(value) if value else None
            if c and describe(c)["kind"] != "neutral":
                primary, why = c, f"官网样式变量 {name}"
                break
    if not primary and ranked:
        primary, why = ranked[0]["hex"], "官网样式中出现最多的非灰色"
    accent, awhy = None, ""
    if primary:
        ph = describe(primary)
        for c in colors:
            if c["kind"] != "chromatic" or c["hex"] == primary:
                continue
            far_hue = min(abs(c["hue"] - ph["hue"]), 360 - abs(c["hue"] - ph["hue"])) > 25
            if far_hue or abs(c["lightness"] - ph["lightness"]) > .25:
                accent, awhy = c["hex"], "官网样式中与主色区分明显的高频彩色"
                break
    return {"primary": primary, "primary_basis": why, "accent": accent, "accent_basis": awhy or "未找到，模板将以主色作强调色"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", required=True, help="品牌官网首页或品牌主页面")
    ap.add_argument("--logo", help="已下载的官方标志 SVG（读取其中的填充色）")
    ap.add_argument("--file", action="append", default=[], help="本地另存的 HTML/CSS，可重复")
    ap.add_argument("--out", required=True, help="输出 JSON，通常为批次 01-资料/品牌视觉来源.json；已存在时拒绝覆盖")
    args = ap.parse_args(argv)
    out = Path(args.out)
    if out.exists():
        print(f"输出已存在，不覆盖：{out}", file=sys.stderr)
        return 2

    sources, texts, errors = [], [], []
    final_url, html = fetch(args.url)
    sources.append({"url": final_url, "type": "html", "sha256": hashlib.sha256(html.encode()).hexdigest()})
    page = Page()
    page.feed(html)
    texts.append(("html", "\n".join(page.inline)))
    for href in page.sheets[:MAX_SHEETS]:
        url = urljoin(final_url, href)
        try:
            got, css = fetch(url)
            sources.append({"url": got, "type": "css", "sha256": hashlib.sha256(css.encode()).hexdigest()})
            texts.append(("css", css))
        except Exception as exc:  # noqa: BLE001 —— 单个样式表失败不影响其余
            errors.append(f"{url}: {type(exc).__name__}: {exc}")
    for f in args.file:
        body = Path(f).read_text(encoding="utf-8", errors="replace")
        sources.append({"file": f, "type": "local", "sha256": hashlib.sha256(body.encode()).hexdigest()})
        texts.append(("local", body))

    counts, variables, fonts = Counter(), {}, Counter()
    for _, text in texts:
        counts.update(colors_in(text))
        for name, value in VAR.findall(text):
            if not FRAMEWORK_VARS.match(name.strip()):
                variables.setdefault(name.strip(), value.strip())
        for fam in FONT.findall(text):
            fonts[re.sub(r"\s+", " ", fam.replace("!important", "").strip())] += 1
    counts.update(c for c in (norm(x) for x in page.svgs) if c)
    for value in page.meta.values():
        c = norm(value or "")
        if c:
            counts[c] += 5

    logo_colors = []
    if args.logo:
        svg = Path(args.logo).read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"(?:fill|stroke|stop-color)\s*[:=]\s*[\"']?\s*(#[0-9a-fA-F]{3,8}|rgba?\([^)]*\))", svg):
            c = norm(m.group(1))
            if c and c not in logo_colors:
                logo_colors.append(c)

    framework = {c: counts.pop(c) for c in list(counts) if c in FRAMEWORK}
    colors = [dict(describe(c), count=n) for c, n in counts.most_common(40)]
    families = [f for f, _ in fonts.most_common(20) if not re.search(r"mono|icon|awesome|iconfont", f, re.I)]
    record = {
        "checked_on": datetime.now(BJ).strftime("%Y-%m-%d"),
        "source_page": args.url, "final_url": final_url,
        "meta_theme_color": page.meta or None,
        "logo_file": args.logo, "logo_colors": [describe(c) for c in logo_colors],
        "brand_variables": dict(list(variables.items())[:40]),
        "top_colors": colors,
        "fonts": [{"family": f, "count": n} for f, n in fonts.most_common(10)],
        "excluded_framework_colors": framework,
        "suggested": dict(suggest(colors, logo_colors, variables),
                          fonts=families[:3] or None),
        "read": sources, "errors": errors,
        "note": "suggested 为按出现频率给出的建议，需人工对照官网确认；确认后的颜色写入页面内容 theme，并在 theme.source.record 指向本文件。品牌字体多需授权，网页只引用字体名称，不嵌入字体文件。",
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    s = record["suggested"]
    print(f"已写入：{out}\n读取 {len(sources)} 个来源（失败 {len(errors)}）；建议主色 {s['primary']}（{s['primary_basis']}），强调色 {s['accent']}（{s['accent_basis']}）")
    for c in colors[:12]:
        print(f"  {c['hex']}  {c['kind']:<9} ×{c['count']:<4} 对白底对比度 {c['contrast_on_white']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
