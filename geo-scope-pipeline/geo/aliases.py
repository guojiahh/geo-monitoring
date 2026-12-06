#!/usr/bin/env python3
"""品牌别名变体生成器 v2.5（借鉴 FireGEO generateBrandVariations，中文适配版）。

FireGEO 的英文形态学变换（驼峰/所有格/公司后缀/TLD 猜测）对中文品牌全部空转，
且 TLD 自动变体是系统性误报源——不学。中文场景真正有用的变体：
全角↔半角、去空格（中英混写常见「XBuds 耳机」/「XBuds耳机」）、
括号拆分（「某某思维（某某AI学）」→ 全名+括号外+括号内）、连字符剥离。

守则：变体长度 <2 一律丢弃（短串在 substring 口径下是误报炸弹）；
生成是保守枚举，宁缺勿滥——召回缺口由人工别名补，误报没法事后救。
"""

# 全角 ASCII（U+FF01~FF5E）→ 半角；全角空格 → 半角空格
_FULLWIDTH = {i: i - 0xFEE0 for i in range(0xFF01, 0xFF5F)}
_FULLWIDTH[0x3000] = 0x20


def _halfwidth(s):
    return s.translate(_FULLWIDTH)


def expand(names):
    """别名列表 → 变体扩充后的列表（保序去重，原名在前）。"""
    out, seen = [], set()

    def add(v):
        v = str(v or "").strip()
        if len(v) >= 2 and v.casefold() not in seen:
            seen.add(v.casefold())
            out.append(v)

    for name in names or []:
        n = str(name or "").strip()
        if not n:
            continue
        add(n)
        half = _halfwidth(n)
        add(half)
        for base in (n, half):
            add(base.replace(" ", "").replace("　", ""))
            add(base.replace("-", ""))
            # 括号拆分：中英文括号，外名与内名各自成词
            for l, r in (("（", "）"), ("(", ")")):
                if l in base and base.endswith(r):
                    outer, inner = base[:-1].split(l, 1)
                    add(outer)
                    add(inner)
    return out
