import os
from pathlib import Path
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[2]
INPUT_PATH = ROOT_DIR / "data result" / "supply data source" / "yestyle_products.csv"
KEPT_PATH = ROOT_DIR / "data result" / "clean" / "supply" / "yestyle_kept.csv"
REMOVED_PATH = ROOT_DIR / "data result" / "audit" / "yestyle_removed.csv"


def main():
    df = pd.read_csv(INPUT_PATH, encoding="utf-8")
    total = len(df)

    # Fix miscategorized product
    product_name = df["product_name"].fillna("").astype(str)
    mask = product_name.str.contains("Glutathione Niacinamide Sheet Mask", case=False, regex=False, na=False)
    mask &= df["category_tag"].fillna("").astype(str).eq("face_cleanser")
    df.loc[mask, "category_tag"] = "face_mask"

    # Fill nulls and truncate BEFORE splitting kept/removed
    df["major_ingredients"] = df["major_ingredients"].fillna("")
    df["features"] = df["features"].fillna("")
    df["features"] = df["features"].astype(str).str.slice(0, 500)

    # Drop duplicates
    drop_reason = pd.Series("", index=df.index, dtype="object")
    product_name = df["product_name"].fillna("").astype(str)
    mask = (drop_reason == "") & product_name.duplicated(keep="first")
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
        print(f"  {reason}: {count}")

    # Verify nulls
    result = pd.read_csv(KEPT_PATH, encoding="utf-8")
    print(f"Verification — major_ingredients nulls: {result['major_ingredients'].isnull().sum()}")
    print(f"Verification — features nulls: {result['features'].isnull().sum()}")


if __name__ == "__main__":
    main()
