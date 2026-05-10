from pathlib import Path

import pandas as pd
import requests


ROOT_DIR = Path(__file__).resolve().parents[2]
INPUT_DIR = ROOT_DIR / "data result" / "clean" / "demand"
OUTPUT_DIR = ROOT_DIR / "data result"

OLLAMA_URL = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "qwen2.5:7b"
REQUEST_TIMEOUT = 30

FILTER_PATTERN = (
    r"(?:salicylic acid|水楊酸|salicylic|sa cleanser|bha)"
)
SKIP_FILES = {"youtube_videos.csv"}

TEXT_COLUMN_MAPPING = {
    "babykingdom.csv": "post_content",
    "babykingdom_kept.csv": "post_content",
    "instagram_comments_raw.csv": "comment_text",
    "instagram_posts_raw.csv": "caption",
    "instagram_kept.csv": "text",
    "lihkg_skincare_selenium.csv": "reply_text",
    "lihkg_kept.csv": "reply_text",
    "reddit_hk_skincare_posts_comments.csv": "text",
    "reddit_kept.csv": "text",
    "youtube_comments_raw.csv": "comment_text",
    "youtube_kept.csv": "comment_text",
}

PROMPT_TEMPLATE = (
    "Read the following post or comment and classify the author's attitude toward "
    "salicylic acid as a skincare ingredient into exactly one of these four categories:\n"
    "1. purchase_intent — actively wants to buy a salicylic acid product, asking where "
    "to buy, or seeking recommendations\n"
    "2. positive_demand — used it, recommending it, or expressing positive sentiment "
    "about its effectiveness\n"
    "3. complaint_or_negative — expressing disappointment, side effects, difficulty "
    "finding it, or negative experience\n"
    "4. neutral_awareness — simply mentioning the ingredient without clear sentiment "
    "or intent\n\n"
    "Reply with only the category label. No explanation."
)

VALID_LABELS = {
    "purchase_intent",
    "positive_demand",
    "complaint_or_negative",
    "neutral_awareness",
}


def classify_sentiment(text_value: str) -> str:
    prompt = f"{PROMPT_TEMPLATE}\n\nText:\n{text_value}"
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "temperature": 0,
        "stream": False,
    }

    try:
        response = requests.post(OLLAMA_URL, json=payload, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        result = response.json()
        label = str(result.get("response", "")).strip()
        return label if label in VALID_LABELS else "error"
    except Exception as exc:  # noqa: BLE001
        print(f"Warning: classification failed, set to 'error'. Reason: {exc}")
        return "error"


def collect_salicylic_acid_rows() -> pd.DataFrame:
    if not INPUT_DIR.exists():
        raise FileNotFoundError(f"Input directory not found: {INPUT_DIR}")

    matched_frames = []

    for csv_path in sorted(INPUT_DIR.glob("*.csv")):
        file_name = csv_path.name

        if file_name in SKIP_FILES:
            print(f"Skipping {file_name} (no text content).")
            continue

        text_column = TEXT_COLUMN_MAPPING.get(file_name)
        if text_column is None and file_name.endswith("_kept.csv"):
            base_file = file_name.replace("_kept.csv", ".csv")
            text_column = TEXT_COLUMN_MAPPING.get(base_file)
        if text_column is None:
            print(f"Warning: no text-column mapping for {file_name}, skipping.")
            continue

        df = pd.read_csv(csv_path, encoding="utf-8-sig")
        if text_column not in df.columns:
            print(
                f"Warning: column '{text_column}' not found in {file_name}, skipping."
            )
            continue

        text_series = df[text_column].fillna("").astype(str)
        mask = text_series.str.contains(
            FILTER_PATTERN, case=False, na=False, regex=True
        )
        filtered = df.loc[mask].copy()

        if filtered.empty:
            continue

        filtered["source"] = file_name
        filtered["_text_for_sentiment"] = filtered[text_column].fillna("").astype(str)
        matched_frames.append(filtered)

    if not matched_frames:
        return pd.DataFrame()

    return pd.concat(matched_frames, ignore_index=True)


def build_summary(result_df: pd.DataFrame) -> pd.DataFrame:
    if result_df.empty:
        return pd.DataFrame(columns=["sentiment_label", "count", "percentage"])

    summary = (
        result_df["sentiment_label"]
        .value_counts(dropna=False)
        .rename_axis("sentiment_label")
        .reset_index(name="count")
    )
    total = int(summary["count"].sum())
    summary["percentage"] = (
        (summary["count"] / total * 100).round(2).map(lambda x: f"{x:.2f}%")
    )
    return summary


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    merged_df = collect_salicylic_acid_rows()
    if merged_df.empty:
        print(
            "No rows found matching salicylic acid filter "
            "(salicylic acid / 水楊酸 / salicylic / sa cleanser / bha)."
        )
        empty_result = pd.DataFrame(columns=["source", "sentiment_label"])
        empty_summary = pd.DataFrame(columns=["sentiment_label", "count", "percentage"])
        empty_result.to_csv(
            OUTPUT_DIR / "salicylic_acid_sentiment.csv",
            index=False,
            encoding="utf-8-sig",
        )
        empty_summary.to_csv(
            OUTPUT_DIR / "salicylic_acid_sentiment_summary.csv",
            index=False,
            encoding="utf-8-sig",
        )
        print("Total processed rows: 0")
        print(empty_summary)
        return

    merged_df["sentiment_label"] = merged_df["_text_for_sentiment"].apply(
        classify_sentiment
    )
    result_df = merged_df.drop(columns=["_text_for_sentiment"])
    summary_df = build_summary(result_df)

    sentiment_output = OUTPUT_DIR / "salicylic_acid_sentiment.csv"
    summary_output = OUTPUT_DIR / "salicylic_acid_sentiment_summary.csv"
    result_df.to_csv(sentiment_output, index=False, encoding="utf-8-sig")
    summary_df.to_csv(summary_output, index=False, encoding="utf-8-sig")

    print(f"Total processed rows: {len(result_df)}")
    print(summary_df.to_string(index=False))


if __name__ == "__main__":
    main()
