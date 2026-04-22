import hashlib
import re
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse


def normalize_text(value: str) -> str:
    text = (value or "").strip().lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def normalize_url(raw_url: str) -> str:
    if not raw_url:
        return ""

    try:
        parsed = urlparse(raw_url.strip())
    except Exception:
        return ""

    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""

    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]

    # Remove tracking params only.
    tracking_prefixes = ("utm_", "fbclid", "gclid", "mc_", "igshid")
    kept_query = []
    for key, val in parse_qsl(parsed.query, keep_blank_values=False):
        low = key.lower()
        if low.startswith(tracking_prefixes) or low in tracking_prefixes:
            continue
        kept_query.append((key, val))

    query = urlencode(kept_query)
    return urlunparse((parsed.scheme.lower(), host, parsed.path or "/", "", query, ""))


def title_fingerprint(title: str) -> str:
    norm = normalize_text(title)
    return hashlib.md5(norm.encode("utf-8")).hexdigest()[:16]


def article_identity(article: dict) -> str:
    normalized_url = normalize_url(str(article.get("url", "") or ""))
    if normalized_url:
        return f"url:{normalized_url}"

    source = normalize_text(str(article.get("source", "") or "unknown"))
    title = title_fingerprint(str(article.get("title", "") or ""))
    return f"fallback:{source}:{title}"


def deduplicate_articles(articles: list[dict]) -> list[dict]:
    seen = set()
    unique = []

    for article in articles:
        identity = article_identity(article)
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(article)

    return unique
