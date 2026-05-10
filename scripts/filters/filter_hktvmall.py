import os
import re
from pathlib import Path

import pandas as pd


ROOT_DIR = Path(__file__).resolve().parents[2]
INPUT_PATH = ROOT_DIR / "data result" / "supply data source" / "hktvmall_skincare_enriched_v2.csv"
KEPT_PATH = ROOT_DIR / "data result" / "clean" / "supply" / "hktvmall_kept.csv"
REMOVED_PATH = ROOT_DIR / "data result" / "audit" / "hktvmall_removed.csv"

SKINCARE_CATEGORY_TERMS = [
    "Cleansing Foam",
    "Cleansing Milk",
    "Cleansing Gel",
    "Cleansing Balm",
    "Cleansing Soap",
    "Cleansing Powder",
    "Facial Cleanser",
    "Toner",
    "Moisturizing Serum",
    "Brightening Serum",
    "Anti-Aging Wrinkle Serum",
    "Pore Minimizing Serum",
    "Serum For Sensitive Skin",
    "Serum For Men",
    "Day Cream",
    "Night Cream",
    "Day & Night Cream",
    "Soothing Cream",
    "Brightening Cream",
    "SPF",
    "Sun Protection",
    "After Sun Care",
    "Eye Cream",
    "Sheet Mask",
    "Clay Mask",
    "Sleeping Mask",
    "Cream Mask",
    "Soothing Mask",
    "Emulsion",
    "Makeup Remover",
    "Scrub",
    "Exfoliant",
    "Hydrating Mist",
    "Moisturizer",
    "Moisturising",
]


def main():
    df = pd.read_csv(INPUT_PATH, encoding="utf-8")
    total = len(df)

    drop_reason = pd.Series("", index=df.index, dtype="object")
    category = df["category"].fillna("").astype(str)
    name = df["name"].fillna("").astype(str)
    rating = pd.to_numeric(df["rating"], errors="coerce")
    price = pd.to_numeric(df["price"], errors="coerce")
    category_pattern = "|".join(re.escape(term) for term in SKINCARE_CATEGORY_TERMS)

    mask = (drop_reason == "") & ~category.str.contains(category_pattern, case=False, regex=True, na=False)
    drop_reason.loc[mask] = "non_skincare_category"

    mask = (drop_reason == "") & (rating.isna() | rating.eq(0))
    drop_reason.loc[mask] = "no_rating"

    mask = (drop_reason == "") & (price > 2000)
    drop_reason.loc[mask] = "price_too_high"

    mask = (drop_reason == "") & name.duplicated(keep="first")
    drop_reason.loc[mask] = "duplicate"

    kept = df.loc[drop_reason == ""].copy()
    removed = df.loc[drop_reason != ""].copy()
    removed["drop_reason"] = drop_reason.loc[drop_reason != ""]

    os.makedirs(os.path.dirname(KEPT_PATH), exist_ok=True)
    os.makedirs(os.path.dirname(REMOVED_PATH), exist_ok=True)

    kept.to_csv(KEPT_PATH, index=False, encoding="utf-8")
    removed.to_csv(REMOVED_PATH, index=False, encoding="utf-8")

    print(f"total: {total}")
    print(f"kept: {len(kept)}")
    print(f"dropped: {len(removed)}")
    for reason, count in removed["drop_reason"].value_counts().items():
        print(f"{reason}: {count}")


if __name__ == "__main__":
    main()
