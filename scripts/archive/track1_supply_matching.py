import re
from pathlib import Path

import pandas as pd


ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data result"
DEMAND_FILE = DATA_DIR / "seed_demand.csv"
PRODUCTS_FILE = DATA_DIR / "clean" / "supply" / "yestyle_kept.csv"
OUTPUT_FILE = DATA_DIR / "supply_gap.csv"

SYNONYMS = {
    "anti_aging": ["anti-aging", "anti aging", "antiaging", "anti-ageing"],
    "oiliness": ["oil control", "oily", "sebum control", "mattifying"],
    "dryness": ["dry skin", "hydrating", "moisturizing", "moisture"],
    "sensitivity": ["sensitive", "soothing", "calming"],
    "scar": ["scar", "blemish", "post-acne"],
    "brightening": ["brightening", "brightness", "radiance", "glowing"],
    "barrier": ["barrier", "skin barrier", "barrier repair"],
}


SEED_LAYERS = {
    # Brand layer -> search `brand` column
    "cosrx": "brand",
    "laneige": "brand",
    "innisfree": "brand",
    "anua": "brand",
    "skin1004": "brand",
    "numbuzin": "brand",
    "tatcha": "brand",
    "hada_labo": "brand",
    # Ingredient layer -> search `major_ingredients` column
    "hyaluronic_acid": "ingredient",
    "glycerin": "ingredient",
    "ceramide": "ingredient",
    "squalane": "ingredient",
    "niacinamide": "ingredient",
    "vitamin_c": "ingredient",
    "tranexamic_acid": "ingredient",
    "kojic_acid": "ingredient",
    "arbutin": "ingredient",
    "azelaic_acid": "ingredient",
    "retinol": "ingredient",
    "peptide": "ingredient",
    "collagen": "ingredient",
    "coenzyme_q10": "ingredient",
    "salicylic_acid": "ingredient",
    "aha": "ingredient",
    "benzoyl_peroxide": "ingredient",
    "centella": "ingredient",
    "tea_tree": "ingredient",
    "zinc_oxide": "ingredient",
    # Feature layer -> search `features` column
    "acne": "feature",
    "hyperpigmentation": "feature",
    "pore": "feature",
    "sensitivity": "feature",
    "dryness": "feature",
    "oiliness": "feature",
    "anti_aging": "feature",
    "brightening": "feature",
    "scar": "feature",
    "fragrance_free": "feature",
    "reef_safe": "feature",
    "non_comedogenic": "feature",
    "clean_beauty": "feature",
    "barrier": "feature",
    "spf": "feature",
}


def require_columns(df, required_columns, file_name):
    missing_columns = [col for col in required_columns if col not in df.columns]
    if missing_columns:
        raise ValueError(
            f"{file_name} is missing required columns: {', '.join(missing_columns)}"
        )


def main():
    demand_required = [
        "ingredient",
        "total_count",
        "babykingdom_count",
        "lihkg_count",
        "reddit_count",
        "youtube_count",
        "instagram_count",
    ]
    products_required = [
        "product_name",
        "brand",
        "price_hkd",
        "rating",
        "review_count",
        "product_url",
        "category_tag",
        "major_ingredients",
        "features",
    ]

    demand_df = pd.read_csv(DEMAND_FILE, encoding="utf-8-sig")
    products_df = pd.read_csv(PRODUCTS_FILE, encoding="utf-8-sig")

    require_columns(demand_df, demand_required, DEMAND_FILE)
    require_columns(products_df, products_required, PRODUCTS_FILE)

    products_df["review_count"] = pd.to_numeric(
        products_df["review_count"], errors="coerce"
    ).fillna(0)

    brand_text = products_df["brand"].fillna("").astype(str)
    ingredient_text = products_df["major_ingredients"].fillna("").astype(str)
    feature_text = products_df["features"].fillna("").astype(str)

    results = []
    seed_keywords = demand_df["ingredient"].fillna("").astype(str).tolist()

    for ingredient in seed_keywords:
        keyword = ingredient.replace("_", " ").strip()
        variants = SYNONYMS.get(ingredient, [keyword])
        layer = SEED_LAYERS.get(ingredient, "ingredient")
        if layer == "brand":
            search_target = brand_text
        elif layer == "feature":
            search_target = feature_text
        else:
            search_target = ingredient_text

        variants = [variant.strip() for variant in variants if variant.strip()]

        if variants:
            pattern = "|".join(re.escape(variant) for variant in variants)
            matches = search_target.str.contains(pattern, case=False, regex=True, na=False)
        else:
            matches = pd.Series(False, index=products_df.index)

        matching_products = products_df.loc[matches]

        results.append(
            {
                "ingredient": ingredient,
                "layer": layer,
                "product_count": int(matches.sum()),
                "weighted_review_count": int(matching_products["review_count"].sum()),
            }
        )

    supply_df = pd.DataFrame(results)

    output_df = demand_df.merge(supply_df, on="ingredient", how="left")
    output_df["product_count"] = output_df["product_count"].fillna(0).astype(int)
    output_df["weighted_review_count"] = (
        output_df["weighted_review_count"].fillna(0).astype(int)
    )

    output_df["gap_score"] = (
        output_df["total_count"] / (output_df["weighted_review_count"] + 1)
    ).round(4)

    output_df = output_df[
        [
            "ingredient",
            "layer",
            "total_count",
            "product_count",
            "weighted_review_count",
            "gap_score",
        ]
    ].sort_values("gap_score", ascending=False)

    output_df.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")

    print(f"Done. Processed {len(seed_keywords)} keywords and saved {OUTPUT_FILE}.")


if __name__ == "__main__":
    main()
