import os
from pathlib import Path

import pandas as pd


ROOT_DIR = Path(__file__).resolve().parents[2]
INPUT_PATH = ROOT_DIR / "data result" / "demand data source" / "babykingdom.csv"
KEPT_PATH = ROOT_DIR / "data result" / "clean" / "demand" / "babykingdom_kept.csv"
REMOVED_PATH = ROOT_DIR / "data result" / "audit" / "babykingdom_removed.csv"


def main():
    df = pd.read_csv(INPUT_PATH, encoding="utf-8")
    total = len(df)

    content = df["post_content"].fillna("").astype(str)
    content = content.str.replace(r"^回覆.{0,40}的帖子\s*", "", regex=True)
    content = content.str.replace(r"本帖最後由.{0,60}編輯.*$", "", regex=True)
    content = content.str.replace(r"上傳\s*下載附件\s*\([^)]+\)", "", regex=True)
    df["post_content"] = content

    drop_reason = pd.Series("", index=df.index, dtype="object")

    mask = (drop_reason == "") & (content.str.strip().str.len() < 30)
    drop_reason.loc[mask] = "too_short"

    mask = (drop_reason == "") & content.duplicated(keep="first")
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
