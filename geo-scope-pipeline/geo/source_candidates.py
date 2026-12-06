"""Search candidates/source union for display; no citation requirement or scoring."""
from urllib.parse import urlsplit


def merge(*groups):
    """Deduplicate by exact trimmed URL within one answer, keeping first order."""
    rows, by_url = [], {}
    for group in groups:
        if not isinstance(group, (list, tuple)):
            continue
        for item in group:
            if isinstance(item, str):
                url, title = item.strip(), ""
            elif isinstance(item, dict):
                value = item.get("url") or item.get("link")
                if not isinstance(value, str):
                    continue
                url, title = value.strip(), str(item.get("title") or item.get("name") or "")
            else:
                continue
            try:
                parsed = urlsplit(url)
                if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
                    continue
            except ValueError:
                continue
            if url in by_url:
                if title and not by_url[url]["title"]:
                    by_url[url]["title"] = title
            else:
                row = {"title": title, "url": url}
                rows.append(row)
                by_url[url] = row
    return rows


def from_response(response):
    """Union of the additive search_candidates field and legacy citations."""
    response = response if isinstance(response, dict) else {}
    return merge(response.get("search_candidates"), response.get("citations"))


def from_provider(raw, normalized):
    """Include Kimi REST search evidence; other adapters' sources already normalize."""
    raw = raw if isinstance(raw, dict) else {}
    normalized = normalized if isinstance(normalized, dict) else {}
    groups = [normalized.get("search_candidates"), normalized.get("citations")]
    for trace in raw.get("moonshot_search_trace") or []:
        if isinstance(trace, dict):
            response = trace.get("response") or {}
            if isinstance(response, dict):
                groups.append(response.get("search_results"))
    return merge(*groups)
