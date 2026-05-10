import os
from pathlib import Path

import pandas as pd


ROOT_DIR = Path(__file__).resolve().parents[2]
INPUT_PATH = ROOT_DIR / "data result" / "demand data source" / "reddit_hk_skincare_posts_comments.csv"
KEPT_PATH = ROOT_DIR / "data result" / "clean" / "demand" / "reddit_kept.csv"
REMOVED_PATH = ROOT_DIR / "data result" / "audit" / "reddit_removed.csv"


def main():
    df = pd.read_csv(INPUT_PATH, encoding="utf-8")
    total = len(df)

    drop_reason = pd.Series("", index=df.index, dtype="object")
    text = df["text"].fillna("").astype(str)

    mask = (drop_reason == "") & text.str.match(r"^\[POST\] .{0,100}$", na=False)
    drop_reason.loc[mask] = "title_only"

    mask = (drop_reason == "") & (text.str.strip().str.len() < 30)
    drop_reason.loc[mask] = "too_short"

    mask = (drop_reason == "") & text.duplicated(keep="first")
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
