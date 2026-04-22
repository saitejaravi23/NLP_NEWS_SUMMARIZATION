import argparse
import json
import os

import joblib
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, f1_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline


def load_records(path: str) -> list[dict]:
    if path.lower().endswith(".jsonl"):
        with open(path, "r", encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict) and "articles" in data:
        return data["articles"]
    if isinstance(data, list):
        return data
    raise ValueError("Unsupported JSON shape")


def build_text(df: pd.DataFrame, fields: list[str]) -> pd.Series:
    parts = []
    for field in fields:
        if field in df.columns:
            parts.append(df[field].fillna(""))
    if not parts:
        raise ValueError(f"None of the text fields exist: {fields}")
    return pd.Series(" ", index=df.index).str.cat(parts, sep=" ").str.replace(r"\s+", " ", regex=True).str.strip()


def main() -> None:
    parser = argparse.ArgumentParser(description="Train lightweight domain relevance classifier")
    parser.add_argument("--input", required=True, help="Path to labeled .json/.jsonl")
    parser.add_argument("--text-fields", nargs="+", default=["title", "description", "content"], help="Text fields")
    parser.add_argument("--label-field", default="domain", help="Label column name")
    parser.add_argument("--output-dir", default="artifacts", help="Directory to save model + report")
    args = parser.parse_args()

    records = load_records(args.input)
    df = pd.DataFrame(records)

    if args.label_field not in df.columns:
        raise ValueError(f"Label field '{args.label_field}' not found")

    df = df.dropna(subset=[args.label_field]).copy()
    df[args.label_field] = df[args.label_field].astype(str).str.strip()
    df = df[df[args.label_field] != ""]

    X = build_text(df, args.text_fields)
    y = df[args.label_field]

    if y.nunique() < 2:
        raise ValueError("Need at least 2 label classes for classifier training")

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=42, stratify=y
    )

    pipeline = Pipeline([
        ("tfidf", TfidfVectorizer(stop_words="english", max_features=10000, ngram_range=(1, 2))),
        ("clf", LogisticRegression(max_iter=1200, class_weight="balanced")),
    ])

    pipeline.fit(X_train, y_train)
    pred = pipeline.predict(X_test)

    macro_f1 = float(f1_score(y_test, pred, average="macro"))
    report = classification_report(y_test, pred, output_dict=True, zero_division=0)

    os.makedirs(args.output_dir, exist_ok=True)
    model_path = os.path.join(args.output_dir, "relevance_model.joblib")
    report_path = os.path.join(args.output_dir, "relevance_report.json")

    joblib.dump(pipeline, model_path)
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump({"macro_f1": macro_f1, "report": report, "labels": sorted(np.unique(y).tolist())}, f, indent=2)

    print(f"Model saved: {model_path}")
    print(f"Report saved: {report_path}")
    print(f"Macro F1: {macro_f1:.4f}")


if __name__ == "__main__":
    main()
