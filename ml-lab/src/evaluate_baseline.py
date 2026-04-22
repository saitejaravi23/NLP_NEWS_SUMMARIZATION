import argparse
import json
from urllib.parse import urlparse


def is_valid_http_url(url: str) -> bool:
    if not url:
        return False
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def evaluate(baseline: dict) -> dict:
    trends = baseline.get("trends", [])
    all_articles = []
    for t in trends:
        all_articles.extend(t.get("articles", []))

    total = len(all_articles)
    valid_links = sum(1 for a in all_articles if is_valid_http_url(str(a.get("url", "") or "")))

    publisher_ratio = []
    for t in trends:
        count = max(1, int(t.get("articles_count", 0) or 0))
        sources = int(t.get("source_count", 0) or 0)
        publisher_ratio.append(sources / count)

    metrics = {
        "total_trends": len(trends),
        "total_surface_articles": total,
        "valid_link_ratio": (valid_links / total) if total else 0.0,
        "avg_unique_publisher_ratio": (sum(publisher_ratio) / len(publisher_ratio)) if publisher_ratio else 0.0,
    }
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate baseline trust metrics")
    parser.add_argument("--input", required=True, help="Path to baseline_output.json")
    parser.add_argument("--output", default="artifacts/metrics.json", help="Metrics output path")
    args = parser.parse_args()

    with open(args.input, "r", encoding="utf-8") as f:
        baseline = json.load(f)

    metrics = evaluate(baseline)

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(metrics, f, indent=2)

    print(json.dumps(metrics, indent=2))
    print(f"Saved metrics: {args.output}")


if __name__ == "__main__":
    main()
