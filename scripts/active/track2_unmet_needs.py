import json
import os
import re
import time
from pathlib import Path

import emoji
import pandas as pd
from dotenv import load_dotenv

# Required: pip install emoji openpyxl

try:
    from openai import OpenAI
except ModuleNotFoundError as exc:
    raise SystemExit(
        "Missing Python package: openai\n"
        "Install project dependencies with:\n"
        "  python -m pip install -r requirements.txt\n"
        "Or install just this package with:\n"
        "  python -m pip install openai"
    ) from exc

load_dotenv()

OLLAMA_MODEL = "qwen2.5:14b"  # If unavailable locally, fall back to "qwen2.5:7b".
OLLAMA_BASE_URL = "http://localhost:11434/v1"
SAMPLE_SIZE = 1000
MANUAL_SAMPLE_SIZES = {
    "instagram": 220,
    "youtube": 200,
    "reddit": 180,
    "babykingdom": 220,
    "lihkg": 180,
}
MIN_TEXT_LENGTH = 30
MAX_TEXT_LENGTH = 1500
ROOT_DIR = Path(__file__).resolve().parents[2]
CLEAN_DEMAND_DIR = ROOT_DIR / "data result" / "clean" / "demand"

INPUT_FILES = [
    {
        "file_name": "reddit_kept.csv",
        "text_column": "text",
        "context_column": None,
        "context_label": None,
        "text_label": "Post",
        "source": "reddit",
    },
    {
        "file_name": "youtube_kept.csv",
        "text_column": "comment_text",
        "context_column": "video_title",
        "context_label": "Video",
        "text_label": "Comment",
        "source": "youtube",
    },
    {
        "file_name": "babykingdom_kept.csv",
        "text_column": "post_content",
        "context_column": "thread_title",
        "context_label": "Thread",
        "text_label": "Post",
        "source": "babykingdom",
    },
    {
        "file_name": "lihkg_kept.csv",
        "text_column": "reply_text",
        "context_column": "thread_title",
        "context_label": "Thread",
        "text_label": "Reply",
        "source": "lihkg",
    },
]

SYSTEM_PROMPT = """
You are a skincare market analyst specialising in Hong Kong consumer behaviour. Extract UNMET NEEDS from consumer text — things people explicitly want but cannot find, or are clearly disappointed do not exist.

Only extract needs matching one of these categories:
- ingredient: a specific ingredient they searched for but could not find
- formulation: a texture, format, or combination they wish existed
- product_type: a product category they feel is missing or under-represented
- concern: a skin concern they feel is not addressed by available products

CRITICAL RULES for writing the "need" field:
- Write in English always, even if the source text is Chinese
- Be GENERAL, not hyper-specific. Capture the pattern, not the individual detail.
- BAD: "products for severe persistent jaw acne" → GOOD: "targeted acne treatment for specific face zones"
- BAD: "products for PCOS-related skin issues" → GOOD: "skincare for hormonal skin concerns"
- BAD: "product for white bumps under eyes" → GOOD: "targeted treatment for under-eye skin texture"
- Max 10 words per need description
- If multiple reviews express the same pattern, use the same generalised phrasing

Do NOT extract: complaints about products already owned, shipping or price complaints, brand preferences, general compliments, spa or salon services.

Respond ONLY in this exact JSON format:
[
  {
    "review_number": 1,
    "needs": [
      {
        "need": "generalised need description in English (max 10 words)",
        "category": "ingredient | formulation | product_type | concern",
        "confidence": "high | medium | low",
        "quote": "short supporting quote from the review (max 80 chars)"
      }
    ]
  }
]

If a review has no unmet needs, set "needs" to [].
Return valid JSON only. No explanation, no markdown, no extra text.
""".strip()


FOREIGN_LANGUAGE_RANGES = [
    (0x0400, 0x04FF),  # Cyrillic
    (0x0600, 0x06FF),  # Arabic
    (0xAC00, 0xD7AF),  # Korean Hangul
    (0x3040, 0x309F),  # Japanese Hiragana
    (0x30A0, 0x30FF),  # Japanese Katakana
    (0x0E00, 0x0E7F),  # Thai
    (0x1800, 0x18AF),  # Mongolian
]


def is_foreign_language(text):
    if not isinstance(text, str):
        text = "" if text is None else str(text)

    for start, end in FOREIGN_LANGUAGE_RANGES:
        count = sum(1 for char in text if start <= ord(char) <= end)
        if count > 5:
            return True

    return False


def load_and_standardise(base_dir):
    frames = []

    for config in INPUT_FILES:
        file_path = CLEAN_DEMAND_DIR / config["file_name"]
        if not file_path.exists():
            file_path = base_dir / config["file_name"]

        if not file_path.exists():
            raise FileNotFoundError(
                f"Could not find cleaned input file: {config['file_name']}\n"
                f"Checked:\n"
                f"- {CLEAN_DEMAND_DIR / config['file_name']}\n"
                f"- {base_dir / config['file_name']}"
            )

        df = pd.read_csv(file_path, encoding="utf-8-sig")

        if config["text_column"] not in df.columns:
            raise ValueError(
                f"{config['file_name']} is missing text column: {config['text_column']}"
            )

        context_column = config["context_column"]
        if context_column is not None and context_column not in df.columns:
            raise ValueError(
                f"{config['file_name']} is missing context column: {context_column}"
            )

        columns = [config["text_column"]]
        if context_column is not None:
            columns.append(context_column)

        frame = df[columns].copy()
        frame = frame.rename(columns={config["text_column"]: "filter_text"})
        frame["filter_text"] = frame["filter_text"].fillna("").astype(str).str.strip()
        if config["source"] == "reddit":
            frame["filter_text"] = frame["filter_text"].str.replace(
                r'^\[POST\] .+? \|\| ', '', regex=True
            ).str.strip()

        text_label = config["text_label"]
        if context_column is None:
            frame["llm_input"] = f"[{text_label}]: " + frame["filter_text"]
        else:
            context_label = config["context_label"]
            context_values = frame[context_column].fillna("").astype(str).str.strip()
            frame["llm_input"] = (
                f"[{context_label}]: "
                + context_values
                + f"\n[{text_label}]: "
                + frame["filter_text"]
            )

        frame = frame[["filter_text", "llm_input"]]
        frame["source"] = config["source"]
        frames.append(frame)

    # Instagram: load pre-filtered combined posts+comments
    instagram_kept_file = CLEAN_DEMAND_DIR / "instagram_kept.csv"
    if not instagram_kept_file.exists():
        instagram_kept_file = base_dir / "instagram_kept.csv"

    if instagram_kept_file.exists():
        instagram_df = pd.read_csv(instagram_kept_file, encoding="utf-8-sig")
        instagram_frame = pd.DataFrame()
        instagram_frame["filter_text"] = instagram_df["text"].fillna("").astype(str).str.strip()
        instagram_frame["llm_input"] = instagram_frame["filter_text"]  # already has [POST]/[COMMENTS] labels
        instagram_frame["source"] = "instagram"
        instagram_frame = instagram_frame[instagram_frame["filter_text"] != ""]
        frames.append(instagram_frame)
    else:
        print("Warning: instagram_kept.csv not found, skipping Instagram source.")

    return pd.concat(frames, ignore_index=True)


def is_too_numeric(text):
    if not text:
        return True

    numeric_chars = sum(char.isdigit() for char in text)
    return numeric_chars / len(text) > 0.5


def is_too_url_heavy(text):
    if not text:
        return True

    url_chars = sum(len(match) for match in re.findall(r"https?://\S+|www\.\S+|\S*http\S*", text))
    return url_chars / len(text) > 0.5


NO_SIGNAL_TOKENS = {
    "好正",
    "正",
    "靚",
    "beautiful",
    "nice",
    "good",
    "great",
    "love it",
    "amazing",
    "wow",
    "哈哈",
    "同意",
    "like",
    "支持",
    "agree",
    "thx",
    "thanks",
    "thank you",
    "gg",
    "ok",
    "okay",
    "yes",
    "no",
    "係",
    "唔係",
    "得",
    "唔得",
}


def remove_reason(text):
    if not text:
        return "empty"

    if len(text) < MIN_TEXT_LENGTH:
        return "too_short"

    if is_too_numeric(text):
        return "too_numeric"

    if is_too_url_heavy(text):
        return "url_heavy"

    text_without_emoji = emoji.replace_emoji(text, replace="").strip()
    if len(text_without_emoji) < 10:
        return "emoji_only"

    tokens = re.findall(r"[\w\u4e00-\u9fff]+", text_without_emoji.lower())
    normalized_text = " ".join(tokens)
    if tokens and (
        normalized_text in NO_SIGNAL_TOKENS
        or all(token in NO_SIGNAL_TOKENS for token in tokens)
    ):
        return "no_signal"

    SPA_KEYWORDS = [
        "facial",
        "美容院",
        "美容中心",
        "療程",
        "護膚療程",
        "salon",
        "beauty salon",
        "預約",
        "hifu",
        "激光療程",
        "醫美",
    ]
    SKINCARE_NEED_SIGNALS = [
        "ingredient",
        "成分",
        "推介",
        "recommend",
        "搵唔到",
        "買唔到",
        "想搵",
        "有冇",
        "邊隻好",
        "moisturiser",
        "moisturizer",
        "sunscreen",
        "spf",
        "serum",
        "toner",
        "cleanser",
        "retinol",
        "niacinamide",
        "acid",
        "酸",
        "精華",
        "保濕",
        "防曬",
        "去暗瘡",
        "暗瘡",
        "敏感",
        "毛孔",
        "美白",
        "抗衰老",
        "補水",
    ]
    lowered_text = text.lower()
    if (
        any(keyword.lower() in lowered_text for keyword in SPA_KEYWORDS)
        and not any(keyword.lower() in lowered_text for keyword in SKINCARE_NEED_SIGNALS)
    ):
        return "spa_only"

    return ""


def filter_reviews(df):
    if "remove_reason" not in df.columns:
        df["remove_reason"] = None

    filtered = df.copy()
    filtered["filter_text"] = filtered["filter_text"].fillna("").astype(str).str.strip()
    filtered["remove_reason"] = filtered["filter_text"].apply(remove_reason)

    kept_df = filtered[filtered["remove_reason"] == ""].copy()
    removed_df = filtered[filtered["remove_reason"] != ""].copy()

    kept_df["filter_text"] = kept_df["filter_text"].str.slice(0, MAX_TEXT_LENGTH)
    kept_df = kept_df.drop(columns=["remove_reason"]).reset_index(drop=True)
    removed_df = removed_df.reset_index(drop=True)

    return kept_df, removed_df


def export_filter_report(kept_df, removed_df, base_dir):
    kept_file = base_dir / "track2_kept.xlsx"
    removed_file = base_dir / "track2_removed.xlsx"

    kept_df[["source", "filter_text", "llm_input"]].to_excel(
        kept_file, index=False
    )
    removed_df[["source", "filter_text", "llm_input", "remove_reason"]].to_excel(
        removed_file, index=False
    )

    print(f"Total loaded: {len(kept_df) + len(removed_df)}")
    print(f"Total kept: {len(kept_df)}")
    print(f"Total removed: {len(removed_df)}")
    print("Removed count per reason:")
    if removed_df.empty:
        print("- None")
    else:
        for reason, count in removed_df["remove_reason"].value_counts().sort_index().items():
            print(f"- {reason}: {count}")

    print("Kept count per source:")
    if kept_df.empty:
        print("- None")
    else:
        for source, count in kept_df["source"].value_counts().sort_index().items():
            print(f"- {source}: {count}")


def stratified_sample(df):
    sampled_parts = []
    for source, target_n in MANUAL_SAMPLE_SIZES.items():
        source_df = df[df["source"] == source]
        if source_df.empty:
            print(f"Warning: no rows found for source '{source}', skipping.")
            continue
        actual_n = min(target_n, len(source_df))
        if actual_n < target_n:
            print(f"Warning: {source} only has {len(source_df)} rows, sampling all of them.")
        sampled_parts.append(source_df.sample(n=actual_n, random_state=42))

    sampled = pd.concat(sampled_parts, ignore_index=True)
    sampled = sampled.sample(frac=1, random_state=42).reset_index(drop=True)

    print("Rows sampled per source:")
    for source, count in sampled["source"].value_counts().sort_index().items():
        print(f"- {source}: {count}")

    return sampled


def detect_language(text):
    if not text:
        return "en"

    chinese_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
    return "zh" if chinese_chars > 0 else "en"


def build_user_prompt(batch):
    numbered_reviews = "\n".join(
        f"{idx + 1}. {text}" for idx, text in enumerate(batch["llm_input"].tolist())
    )

    return f"""
Here are {len(batch)} reviews. Extract unmet needs from each:

{numbered_reviews}
""".strip()


def extract_json_response(content):
    content = content.strip()

    try:
        return json.loads(content)
    except json.JSONDecodeError:
        start = content.find("[")
        end = content.rfind("]")
        if start != -1 and end != -1 and end > start:
            return json.loads(content[start : end + 1])
        raise


def extract_batch_needs(client, model, batch, batch_number):
    user_prompt = build_user_prompt(batch)

    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0,
    )

    content = response.choices[0].message.content

    try:
        parsed = extract_json_response(content)
    except Exception as exc:
        print(f"JSON parsing failed for batch {batch_number}: {exc}")
        return []

    extracted_rows = []

    for item in parsed:
        review_number = item.get("review_number")
        needs = item.get("needs", [])

        if not isinstance(review_number, int):
            continue

        row_index = review_number - 1
        if row_index < 0 or row_index >= len(batch):
            continue

        source = batch.iloc[row_index]["source"]
        lang = batch.iloc[row_index]["lang"]

        if not isinstance(needs, list):
            continue

        for need in needs:
            if not isinstance(need, dict):
                continue

            need_text = str(need.get("need", "")).strip()
            category = str(need.get("category", "")).strip()
            confidence = str(need.get("confidence", "")).strip()
            quote = str(need.get("quote", "")).strip()

            if not need_text:
                continue

            extracted_rows.append(
                {
                    "need": need_text,
                    "category": category,
                    "confidence": confidence,
                    "quote": quote,
                    "source": source,
                    "lang": lang,
                }
            )

    return extracted_rows


def iter_language_batches(sampled_df, batch_size=10):
    for start in range(0, len(sampled_df), batch_size):
        batch = sampled_df.iloc[start : start + batch_size].reset_index(drop=True)
        lang = batch.iloc[0]["lang"] if not batch.empty else ""
        yield lang, batch


def most_common(series):
    values = series.dropna().astype(str)
    values = values[values.str.strip() != ""]

    if values.empty:
        return ""

    return values.mode().iloc[0]


def compile_results(needs_df):
    if needs_df.empty:
        return pd.DataFrame(
            columns=[
                "need",
                "category",
                "frequency",
                "confidence",
                "sample_quote",
                "sources",
                "languages",
            ]
        )

    grouped = needs_df.groupby("need", as_index=False).agg(
        category=("category", most_common),
        frequency=("need", "size"),
        confidence=("confidence", most_common),
        sample_quote=("quote", "first"),
        sources=("source", lambda values: ", ".join(sorted(set(values)))),
        languages=("lang", lambda values: ", ".join(sorted(set(values)))),
    )

    return grouped.sort_values("frequency", ascending=False).reset_index(drop=True)


def main():
    script_dir = Path(__file__).resolve().parent
    base_dir = script_dir.parents[1] if script_dir.name == "active" and script_dir.parent.name == "scripts" else script_dir
    output_file = base_dir / "track2_unmet_needs_v3.csv"

    master_df = load_and_standardise(base_dir)
    kept_df, removed_df = filter_reviews(master_df)
    export_filter_report(kept_df, removed_df, base_dir)
    sampled_df = stratified_sample(kept_df)
    sampled_df["lang"] = sampled_df["filter_text"].apply(detect_language)

    client = OpenAI(base_url="http://localhost:11434/v1", api_key="ollama")
    model = "qwen2.5:14b"

    all_needs = []
    reviews_processed = 0
    batch_number = 0

    for lang, batch in iter_language_batches(sampled_df, batch_size=10):
        if batch.empty:
            continue

        batch_number += 1

        batch_needs = extract_batch_needs(client, model, batch, batch_number)
        all_needs.extend(batch_needs)
        reviews_processed += len(batch)

        if batch_number % 5 == 0:
            print(
                f"Progress: {batch_number} batches done, "
                f"{reviews_processed} reviews processed so far."
            )

        time.sleep(1.5)

    needs_df = pd.DataFrame(
        all_needs,
        columns=["need", "category", "confidence", "quote", "source", "lang"],
    )
    output_df = compile_results(needs_df)
    output_df.to_csv(output_file, index=False, encoding="utf-8-sig")

    print(f"Total reviews processed: {reviews_processed}")
    print(f"Total unique unmet needs found: {len(output_df)}")
    print("Top 10 needs by frequency:")

    if output_df.empty:
        print("- None")
    else:
        for _, row in output_df.head(10).iterrows():
            print(f"- {row['need']}: {row['frequency']}")


if __name__ == "__main__":
    main()
