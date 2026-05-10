import os
import re
from pathlib import Path

import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[2]
CLEAN_NEEDS_PATH = ROOT_DIR / "data result" / "clean_needs.csv"
YESTYLE_PATH = ROOT_DIR / "data result" / "clean" / "supply" / "yestyle_kept.csv"
OUTPUT_PATH = ROOT_DIR / "data result" / "gap_report.csv"

SEARCH_COLUMNS = ["product_name", "major_ingredients", "features"]
TOP_PRODUCTS_COUNT = 3


def build_search_text(products_df):
    products_df = products_df.copy()
    for col in SEARCH_COLUMNS:
        if col not in products_df.columns:
            products_df[col] = ""
        products_df[col] = products_df[col].fillna("").astype(str)
    products_df["_search_text"] = products_df[SEARCH_COLUMNS].agg(" ".join, axis=1).str.lower()
    return products_df


def extract_keywords(need_text):
    stopwords = {
        "for", "and", "the", "with", "from", "that", "this", "into",
        "skin", "skincare", "products", "product", "treatment", "treatments",
        "effective", "affordable", "alternative", "alternatives",
        "options", "option", "daily", "gentle", "based",
        "serum", "cream", "mask", "toner", "cleanser", "essence",
        "lotion", "gel", "oil", "moisturizer", "moisturising",
        "care", "concern", "concerns", "use", "combination",
        "rich", "repair", "targeted", "lightweight",
    }
    normalised = need_text.lower().replace("-", " ")
    tokens = re.findall(r"[a-z0-9]+", normalised)
    keywords = [t for t in tokens if t not in stopwords and len(t) > 2]
    return keywords


def find_matching_products(need_text, products_df):
    keywords = extract_keywords(need_text)
    if not keywords:
        return pd.DataFrame()

    mask = pd.Series(True, index=products_df.index)
    for keyword in keywords:
        mask = mask & products_df["_search_text"].str.contains(re.escape(keyword), regex=True, na=False)

    matched = products_df[mask]

    return matched


def main():
    needs_df = pd.read_csv(CLEAN_NEEDS_PATH, encoding="utf-8-sig")
    products_df = pd.read_csv(YESTYLE_PATH, encoding="utf-8")

    for col in SEARCH_COLUMNS:
        if col not in products_df.columns:
            products_df[col] = ""
        products_df[col] = products_df[col].fillna("").astype(str)

    products_df = build_search_text(products_df)

    rows = []
    for _, row in needs_df.iterrows():
        need = str(row["representative_need"])
        frequency = int(row["total_frequency"])
        category = str(row.get("category", ""))

        matched = find_matching_products(need, products_df)
        supply_count = len(matched)
        gap_score = round(frequency / (supply_count + 1), 4)

        if not matched.empty and "product_name" in matched.columns:
            top_products = " | ".join(matched["product_name"].head(TOP_PRODUCTS_COUNT).tolist())
        else:
            top_products = ""

        rows.append({
            "need": need,
            "category": category,
            "demand_frequency": frequency,
            "supply_count": supply_count,
            "gap_score": gap_score,
            "top_matching_products": top_products,
        })

    output_df = pd.DataFrame(rows)
    output_df = output_df.sort_values("gap_score", ascending=False).reset_index(drop=True)

    os.makedirs(os.path.dirname(OUTPUT_PATH) if os.path.dirname(OUTPUT_PATH) else ".", exist_ok=True)
    output_df.to_csv(OUTPUT_PATH, index=False, encoding="utf-8-sig")

    print(f"Total needs analysed: {len(output_df)}")
    print(f"Needs with 0 supply: {(output_df['supply_count'] == 0).sum()}")
    print(f"Needs with supply >= 10: {(output_df['supply_count'] >= 10).sum()}")
    print(f"\nTop 15 gaps by gap_score:")
    print(output_df.head(15)[["need", "demand_frequency", "supply_count", "gap_score"]].to_string(index=False))
    print(f"\nSaved to: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
