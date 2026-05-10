import json
import re
import time
from pathlib import Path

import pandas as pd
import requests


GENERIC_TERMS_BLOCKLIST = {
    # Generic product categories
    "serum", "cleanser", "gentle cleanser", "mild cleanser",
    "moisturizing cream", "daily moisturizer",
    "masks", "sheet masks", "sheet mask",
    "soothing mask", "hydrating mask", "moisturizing mask", "calming mask",
    "compact essence", "facial essence", "toning essence",
    "essence lotion", "milky essence", "lightweight essence", "hydrating essence",
    "hand lotion", "hydrating lotion",
    "gentle toner", "daily toner",
    "spf", "spf cream", "spf lotion",
    "soothing cream", "hydrating balm", "moisturizing lip",
    "calming serum", "hydrating facial",
    # Product attributes
    "lightweight", "lightweight formula",
    "fast absorbing", "absorbency", "absorbency booster",
    "penetrating formula", "skin permeability",
    "affordable", "non comedogenic", "alcohol free",
    "oil free", "non greasy", "plant based", "non sticky",
    "nonirritating", "silicone free", "soybean oil free",
    "antimicrobial", "non sensitizing", "low irritant",
    "moisture boost", "deep hydrating", "matte finish",
    # Too broad
    "anti aging", "brightening", "firming", "gentle",
    "morning", "skin care", "cleansing", "cleansing routine", "dry skin",
    # Texture/format descriptors
    "creamy consistency", "gel texture", "tapioca starch",
    # Packaging
    "pump bottle", "toner bottle",
    # Won't return useful results on YesStyle
    "hong kong", "taiwanese moisturizer", "local moisture", "taiwan beauty",
    "regionally formulated", "globally consistent", "on the go",
    "melanin rich", "asiaticose", "smooth forehead", "forehead texture",
    "soothing solution", "pore", "pore cleansing", "honey", "indigo",
    # Chinese terms
    "large容量", "essence瓶", "密集补水", "密集保湿", "长效补水", "控油收缩", "pore缩小",
    # High-volume YesStyle categories / ingredients — guaranteed results, no gap signal
    "sunscreen", "sunblock",
    "mask", "clay mask", "hydration",
    "toner", "skin toner",
    "retinol", "retinol serum",
    "hyaluronic acid",
    "niacinamide",
    "centella asiatica",
    "blackhead",
    "dark circle",
    "natural",
    "lip balm",
    "vitamin c",
}

MANUAL_OVERRIDES = {
    "skin brightening and evening out skin tone": ["brightening toner", "skin tone serum", "glow serum"],
    "azelaic acid products": ["azelaic acid serum", "azelaic acid cream", "bha serum"],
}

ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_RESULT = ROOT_DIR / "data result"
GAP_REPORT_FILE = DATA_RESULT / "track2_clean_needs.csv"
KEPT_OUTPUT_FILE = DATA_RESULT / "track2_search_terms_kept.csv"
REMOVED_OUTPUT_FILE = DATA_RESULT / "track2_search_terms_removed.csv"
OLLAMA_URL = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "qwen2.5:7b"

SYSTEM_PROMPT = """You are a beauty product search expert. Convert consumer skincare need descriptions into 2-3 short, concrete search keywords that would appear in actual product names on an Asian beauty e-commerce site like YesStyle.

Rules:
- Each keyword should be 1-3 words maximum
- Use ingredient names, product types, or benefit terms that appear in real product names
- Do NOT use vague phrases like "effective" or "best" or "alternative"
- Output ONLY a JSON array of strings, nothing else
- Example input: "oil-control products" -> ["oil control", "sebum control", "mattifying"]
- Example input: "eye cream for dark circles" -> ["dark circle", "brightening eye", "under eye"]
- Example input: "scar treatment" -> ["scar serum", "post acne", "blemish scar"]
- Example input: "intensive hydration" -> ["hyaluronic acid", "moisture barrier", "deep hydrating"]
- Do NOT copy or extract words directly from the input description. Derive search terms from the underlying skincare concept, not the wording.
"""

CHINESE_SYSTEM_PROMPT = """You are a beauty product search expert for Hong Kong consumers. Convert a skincare need description into 1-2 short Chinese search keywords that a Hong Kong consumer would type into YesStyle.

Rules:
- Output Traditional Chinese only (繁體中文)
- Each keyword should be 2-4 Chinese characters
- Use terms that appear in real product names or that HK consumers actually search
- Do NOT translate the English words literally — use natural HK consumer search language
- Output ONLY a JSON array of strings, nothing else
- Example input: "scar treatment products" -> ["痘印", "暗印"]
- Example input: "skincare for hormonal skin concerns" -> ["荷爾蒙暗瘡", "生理期肌膚"]
- Example input: "skin brightening and evening out skin tone" -> ["美白精華", "暗沉"]
- Example input: "oil-control sunscreen" -> ["控油防曬"]
- Example input: "azelaic acid products" -> ["壬二酸"]
"""

STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "for",
    "from",
    "in",
    "of",
    "on",
    "or",
    "product",
    "products",
    "the",
    "to",
    "with",
}


def contains_non_ascii(value):
    return any(ord(char) > 127 for char in str(value).strip())


def normalize_keyword(value):
    text = str(value).strip().lower()
    text = re.sub(r"[-_/]+", " ", text)
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return " ".join(text.split()[:3])


def fallback_keyword(need):
    words = normalize_keyword(need).split()
    meaningful_words = [word for word in words if word not in STOPWORDS]
    if not meaningful_words:
        meaningful_words = words
    return [" ".join(meaningful_words[:2]).strip()]


def extract_json_array(text):
    text = str(text or "").strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\[[\s\S]*\]", text)
        if not match:
            raise
        data = json.loads(match.group(0))

    if not isinstance(data, list):
        raise ValueError("Ollama response was not a JSON array")

    keywords = []
    for item in data:
        keyword = normalize_keyword(item)
        if keyword and keyword not in keywords:
            keywords.append(keyword)
        if len(keywords) == 3:
            break

    if not keywords:
        raise ValueError("Ollama returned no usable keywords")

    return keywords


def map_need_to_keywords(need):
    if need in MANUAL_OVERRIDES:
        return MANUAL_OVERRIDES[need]

    prompt = (
        f"{SYSTEM_PROMPT}\n\n"
        f'Convert this need to search keywords: "{need}"'
    )
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
    }

    try:
        response = requests.post(OLLAMA_URL, json=payload, timeout=120)
        response.raise_for_status()
        response_text = response.json().get("response", "")
        return extract_json_array(response_text)
    except Exception:
        return fallback_keyword(need)


def map_need_to_chinese_keywords(need):
    prompt = (
        f"{CHINESE_SYSTEM_PROMPT}\n\n"
        f'Convert this need to Chinese search keywords: "{need}"'
    )
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
    }
    try:
        response = requests.post(OLLAMA_URL, json=payload, timeout=120)
        response.raise_for_status()
        response_text = response.json().get("response", "")
        data = json.loads(response_text.strip())
        if not isinstance(data, list):
            return []
        result = []
        for item in data:
            term = str(item).strip()
            # Keep only if term contains CJK characters
            if term and any("\u4e00" <= char <= "\u9fff" for char in term):
                result.append(term)
            if len(result) == 2:
                break
        return result
    except Exception:
        return []


def main():
    gap_report = pd.read_csv(GAP_REPORT_FILE)
    rows = []
    kept_rows = []
    removed_rows = []

    for index, row in gap_report.iterrows():
        need = str(row.get("representative_need", "")).strip()
        demand_frequency = row.get("total_frequency", 0)
        keywords = map_need_to_keywords(need)
        chinese_keywords = map_need_to_chinese_keywords(need)
        padded_cn = chinese_keywords[:2] + [""] * (2 - len(chinese_keywords[:2]))
        time.sleep(0.5)

        padded_keywords = keywords[:3] + [""] * (3 - len(keywords[:3]))

        rows.append(
            {
                "representative_need": need,
                "total_frequency": demand_frequency,
                "search_term_1": padded_keywords[0],
                "search_term_2": padded_keywords[1],
                "search_term_3": padded_keywords[2],
                "search_term_cn_1": padded_cn[0],
                "search_term_cn_2": padded_cn[1],
            }
        )

        print(f'[{index + 1}/{len(gap_report)}] "{need}" -> {json.dumps(keywords)}')
        time.sleep(1)

    for row in rows:
        filtered_row = row.copy()
        for column in ["search_term_1", "search_term_2", "search_term_3"]:
            search_term = str(filtered_row.get(column, "")).strip()
            if search_term.lower() in GENERIC_TERMS_BLOCKLIST:
                filtered_row[column] = ""

        has_search_term_after_blocklist = any(
            str(filtered_row.get(column, "")).strip()
            for column in ["search_term_1", "search_term_2", "search_term_3"]
        )

        if not has_search_term_after_blocklist:
            filtered_row["removal_reason"] = "all search terms blocked"
            removed_rows.append(filtered_row)
            continue

        for column in ["search_term_1", "search_term_2", "search_term_3"]:
            search_term = str(filtered_row.get(column, "")).strip()
            if search_term and contains_non_ascii(search_term):
                filtered_row[column] = ""

        has_search_term_after_non_ascii = any(
            str(filtered_row.get(column, "")).strip()
            for column in ["search_term_1", "search_term_2", "search_term_3"]
        )
        if has_search_term_after_non_ascii:
            kept_rows.append(filtered_row)
        else:
            filtered_row["removal_reason"] = "all search terms non-ASCII"
            removed_rows.append(filtered_row)

    output_columns = [
        "representative_need",
        "total_frequency",
        "search_term_1",
        "search_term_2",
        "search_term_3",
        "search_term_cn_1",
        "search_term_cn_2",
    ]
    removed_columns = output_columns + ["removal_reason"]

    pd.DataFrame(kept_rows, columns=output_columns).to_csv(KEPT_OUTPUT_FILE, index=False)
    pd.DataFrame(removed_rows, columns=removed_columns).to_csv(REMOVED_OUTPUT_FILE, index=False)

    print(f"[MAPPER] Total rows: {len(rows)}")
    print(f"[MAPPER] Kept: {len(kept_rows)} \u2192 track2_search_terms_kept.csv")
    print(f"[MAPPER] Removed: {len(removed_rows)} \u2192 track2_search_terms_removed.csv")


if __name__ == "__main__":
    main()
