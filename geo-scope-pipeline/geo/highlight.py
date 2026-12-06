#!/usr/bin/env python3
"""提及高亮引擎 v2.5（借鉴 FireGEO text-highlighting：检测证据随文回放）。

产出的是**区间**而非改写后的文本——渲染层拿区间自行转义拼接，
保证高亮与转义互不污染。重叠消解规则：同起点长匹配优先，其余先现优先
（FireGEO 按置信度取高，我们的 substring 口径没有置信度，长度即特异性）。
零依赖 stdlib、纯函数、大小写不敏感（casefold，与 metrics 口径一致）。
"""


def spans(text, subjects):
    """text × {主体名: [别名]} → [(start, end, 主体名)] 非重叠区间，按位置升序。

    - 别名与主体名都参与匹配；长度 <2 的串忽略（防误报）；
    - 同一位置多主体命中：更长的匹配赢；等长先到先得。
    """
    t = str(text or "")
    cf = t.casefold()
    if not cf:
        return []
    cands = []
    for name, als in (subjects or {}).items():
        alias_set = {str(a).strip() for a in list(als or []) + [name]}
        for a in alias_set:
            if len(a) < 2:
                continue
            acf = a.casefold()
            start = 0
            while True:
                i = cf.find(acf, start)
                if i < 0:
                    break
                cands.append((i, i + len(acf), str(name)))
                start = i + 1
    # 起点升序、同起点长者优先；线性扫掠丢弃与已保留区间重叠的候选
    cands.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    out, last_end = [], 0
    for s, e, n in cands:
        if s >= last_end:
            out.append((s, e, n))
            last_end = e
    return out
