#!/usr/bin/env python3
"""W4 信源聚类：引用 URL → 注册域 → 中文站名 → 按域名计数聚类 → PR 杠杆结论。

零依赖 stdlib。下游（analyze/render）只认 cluster() 的输出形状：
[{"domain","site","count","sample_urls"}]，count 降序、同 count 按域名字典序。
"""
import re
from urllib.parse import urlsplit

# 双后缀（公共后缀的常用子集）：注册域要保三段，如 news.sina.com.cn → sina.com.cn，
# xxx.gov.cn → xxx.gov.cn（政府站点本身就在三段上）。
_TWO_PART_SUFFIXES = {
    "com.cn", "net.cn", "org.cn", "gov.cn", "edu.cn", "ac.cn",
    "com.hk", "org.hk", "com.tw", "org.tw",
    "co.jp", "co.kr", "com.sg", "co.uk", "org.uk", "com.au",
}

_LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")

# 域名 → 中文站名。未收录的域名 site 直接取域名本身。
SITE_NAMES = {
    "zhihu.com": "知乎",
    "csdn.net": "CSDN",
    "sohu.com": "搜狐",
    "baidu.com": "百度",          # 含 baijiahao.baidu.com（百家号）
    "toutiao.com": "今日头条",
    "163.com": "网易",
    "qq.com": "腾讯网",
    "bilibili.com": "B站",
    "douyin.com": "抖音",
    "iesdouyin.com": "抖音",
    "xiaohongshu.com": "小红书",
    "weibo.com": "微博",
    "douban.com": "豆瓣",
    "36kr.com": "36氪",
    "sina.com.cn": "新浪",
    "sina.cn": "新浪（移动端）",
    "ifeng.com": "凤凰网",
    "zhaopin.com": "智联招聘",
    "jianshu.com": "简书",
    "sogou.com": "搜狗",
    "so.com": "360搜索",
    # 教育赛道常见信源
    "jzb.com": "家长帮",
    "eol.cn": "中国教育在线",
    "xdf.cn": "新东方",
    "xueersi.com": "学而思网校",
    "zybang.com": "作业帮",
    "zuoyebang.com": "作业帮",
    "yuanfudao.com": "猿辅导",
    "youdao.com": "网易有道",
    "hujiang.com": "沪江",
    "vipkid.com.cn": "VIPKID",
    "babytree.com": "宝宝树",
    "meipian.cn": "美篇",
    # 主流媒体
    "people.com.cn": "人民网",
    "xinhuanet.com": "新华网",
    "thepaper.cn": "澎湃新闻",
    "bjnews.com.cn": "新京报",
    "huanqiu.com": "环球网",
    "cctv.com": "央视网",
}


def domain_of(url):
    """抽注册域：zhuanlan.zhihu.com → zhihu.com；news.163.com → 163.com；
    news.sina.com.cn → sina.com.cn；xxx.gov.cn → 保留三段。坏 URL 返回 ""。

    规则：取 hostname 末两段为主域+后缀；若末两段命中双后缀表（com.cn/gov.cn…）
    则取末三段。子域前缀（www/m/blog/zhuanlan/baijiahao…）因此天然被剥掉。
    """
    if not isinstance(url, str):
        return ""
    url = url.strip()
    if not url or " " in url:
        return ""
    try:
        host = urlsplit(url).hostname
        if not host and "://" not in url:
            # 容忍无 scheme 的 "www.sohu.com/a/1" 形态
            host = urlsplit("//" + url).hostname
    except ValueError:
        return ""
    if not host:
        return ""
    labels = host.strip(".").lower().split(".")
    if len(labels) < 2 or not all(_LABEL_RE.match(x) for x in labels):
        return ""
    if all(x.isdigit() for x in labels):  # 裸 IP：原样返回
        return ".".join(labels)
    if len(labels) >= 3 and ".".join(labels[-2:]) in _TWO_PART_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def cluster(citations):
    """[{"title","url"}] 全量引用 → 按注册域聚类。

    返回 [{"domain","site","count","sample_urls"}]：count 降序、同 count 按域名
    字典序；sample_urls 最多 3 条且去重（保留首见顺序）；坏 URL 跳过；空入参 []。
    """
    buckets = {}  # domain -> {"count": int, "sample_urls": [..]}
    for c in citations or []:
        url = (c or {}).get("url", "")
        dom = domain_of(url)
        if not dom:
            continue
        b = buckets.setdefault(dom, {"count": 0, "sample_urls": []})
        b["count"] += 1
        if url not in b["sample_urls"] and len(b["sample_urls"]) < 3:
            b["sample_urls"].append(url)
    out = [
        {"domain": dom, "site": SITE_NAMES.get(dom, dom),
         "count": b["count"], "sample_urls": b["sample_urls"]}
        for dom, b in buckets.items()
    ]
    out.sort(key=lambda x: (-x["count"], x["domain"]))
    return out


def pr_leverage(clusters, top_n=5):
    """由聚类结果生成一句人话结论：在哪发 PR 被豆包采集的杠杆最高。"""
    tops = [c for c in (clusters or []) if c.get("count", 0) > 0][:top_n]
    if not tops:
        return "本轮回答未引用任何可解析信源，暂无法给出发稿渠道建议。"
    head = "优先在{}发布内容（被引用{}次，采集杠杆最高）".format(
        tops[0]["site"], tops[0]["count"])
    if len(tops) == 1:
        return head + "。"
    rest = "、".join("{}（{}次）".format(c["site"], c["count"]) for c in tops[1:])
    return head + "，其次是{}；这些渠道最容易被豆包检索并引用。".format(rest)
