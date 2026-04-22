import argparse
import json
import os
import re
from collections import Counter

import numpy as np
from sklearn.cluster import KMeans
from sklearn.feature_extraction.text import TfidfVectorizer

from deduplicate import deduplicate_articles


def _to_article_like(record: dict) -> dict:
    roles = record.get("roles_responsibilities", []) or []
    skills = record.get("skills_required", []) or []
    tools = record.get("tools_technologies", []) or []
    future_scope = str(record.get("future_scope", "") or "")

    content_parts = [
        " ".join(str(x) for x in roles if x),
        " ".join(str(x) for x in skills if x),
        " ".join(str(x) for x in tools if x),
        future_scope,
    ]

    return {
        "id": str(record.get("id", "") or ""),
        "title": str(record.get("title", "") or ""),
        "description": str(record.get("description", "") or ""),
        "content": " ".join(p for p in content_parts if p).strip(),
        "domain": str(record.get("domain", "") or ""),
        "source": "careerpath_dataset",
        "url": "",
        "published": str(record.get("last_updated", "") or ""),
    }


def load_records(path: str) -> list[dict]:
    if path.lower().endswith(".jsonl"):
        with open(path, "r", encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict) and "articles" in data:
        return data["articles"]
    if isinstance(data, dict) and "jobs" in data:
        return [_to_article_like(item) for item in data["jobs"] if isinstance(item, dict)]
    if isinstance(data, list):
        return data
    raise ValueError("Unsupported JSON shape. Provide a list or {'articles': [...]}.")


def clean_text(value: str) -> str:
    text = (value or "").strip()
    text = re.sub(r"\s+", " ", text)
    return text


def article_text(article: dict) -> str:
    title = clean_text(str(article.get("title", "") or ""))
    description = clean_text(str(article.get("description", "") or ""))
    content = clean_text(str(article.get("content", "") or ""))
    return f"{title}. {description}. {content}".strip()


def keyword_score(text: str, domain_keywords: list[str]) -> float:
    t = text.lower()
    hits = sum(1 for kw in domain_keywords if kw.lower() in t)
    return hits / max(1, len(domain_keywords))


def summarize_cluster(cluster_articles: list[dict], max_sentences: int = 2) -> str:
    if not cluster_articles:
        return "No summary available."

    candidates = []
    for article in cluster_articles[:5]:
        text = article_text(article)
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            s = clean_text(sentence)
            if len(s.split()) >= 8:
                candidates.append(s)

    return " ".join(candidates[:max_sentences]) if candidates else clean_text(str(cluster_articles[0].get("title", "")))


def run_pipeline(input_path: str, domain: str, top_k: int, output_path: str, domain_keywords_path: str) -> None:
    with open(domain_keywords_path, "r", encoding="utf-8") as f:
        domain_map = json.load(f)

    if domain not in domain_map:
        raise ValueError(f"Unknown domain '{domain}'. Add it in config/domain_keywords.json")

    keywords = domain_map[domain]
    records = load_records(input_path)

    filtered = []
    for r in records:
        text = article_text(r)
        if not text:
            continue
        score = keyword_score(text, keywords)
        if score <= 0:
            continue
        enriched = dict(r)
        enriched["relevance_score"] = float(score)
        filtered.append(enriched)

    deduped = deduplicate_articles(filtered)

    if not deduped:
        raise RuntimeError("No articles left after filtering + dedup.")

    docs = [article_text(r) for r in deduped]
    vectorizer = TfidfVectorizer(stop_words="english", max_features=4000)
    X = vectorizer.fit_transform(docs)

    n_clusters = max(1, min(5, len(deduped) // 3))
    if len(deduped) < 4:
        n_clusters = 1

    if n_clusters == 1:
        labels = np.zeros(len(deduped), dtype=int)
    else:
        labels = KMeans(n_clusters=n_clusters, random_state=42, n_init=10).fit_predict(X)

    clusters = {}
    for idx, label in enumerate(labels):
        clusters.setdefault(int(label), []).append(deduped[idx])

    ranked = sorted(clusters.items(), key=lambda kv: len(kv[1]), reverse=True)[:top_k]

    trend_objects = []
    for i, (cluster_id, articles) in enumerate(ranked, start=1):
        sources = [str(a.get("source", "Unknown") or "Unknown") for a in articles]
        unique_sources = sorted(set(sources))
        title_counter = Counter(clean_text(str(a.get("title", "") or "")) for a in articles)
        trend_title = title_counter.most_common(1)[0][0] if title_counter else f"Trend {i}"

        avg_rel = sum(float(a.get("relevance_score", 0.0)) for a in articles) / max(1, len(articles))
        signal_score = min(10, max(1, int(round((len(articles) * 0.9) + (len(unique_sources) * 0.8) + (avg_rel * 4.5)))))

        trend_objects.append({
            "trend_id": i,
            "cluster_id": cluster_id,
            "trend_title": trend_title,
            "summary": summarize_cluster(articles),
            "articles_count": len(articles),
            "source_count": len(unique_sources),
            "sources": unique_sources,
            "signal_score": signal_score,
            "articles": articles[:5],
        })

    result = {
        "domain": domain,
        "total_input": len(records),
        "after_filter": len(filtered),
        "after_dedup": len(deduped),
        "total_trends": len(trend_objects),
        "trends": trend_objects,
    }

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    print(f"Saved baseline output: {output_path}")
    print(f"Input={len(records)} | Filtered={len(filtered)} | Deduped={len(deduped)} | Trends={len(trend_objects)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run baseline pipeline: cleaning, dedup, clustering, ranking, summarization.")
    parser.add_argument("--input", required=True, help="Path to input .json or .jsonl")
    parser.add_argument("--domain", required=True, help="Domain key (e.g. ai, finance, cybersecurity)")
    parser.add_argument("--top-k", type=int, default=5, help="Max trends to keep")
    parser.add_argument("--output", default="artifacts/baseline_output.json", help="Output JSON path")
    parser.add_argument("--domain-keywords", default="config/domain_keywords.json", help="Domain keyword config")
    args = parser.parse_args()

    run_pipeline(args.input, args.domain, args.top_k, args.output, args.domain_keywords)


if __name__ == "__main__":
    main()
