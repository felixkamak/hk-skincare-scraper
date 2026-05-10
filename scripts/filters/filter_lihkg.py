import os
import re
from pathlib import Path

import pandas as pd


ROOT_DIR = Path(__file__).resolve().parents[2]
INPUT_PATH = ROOT_DIR / "data result" / "demand data source" / "lihkg_skincare_selenium.csv"
KEPT_PATH = ROOT_DIR / "data result" / "clean" / "demand" / "lihkg_kept.csv"
REMOVED_PATH = ROOT_DIR / "data result" / "audit" / "lihkg_removed.csv"

OFF_TOPIC_TERMS = [
    "美容黑店",
    "黑店",
    "美容工作坊",
    "家用美容儀",
    "美容儀",
    "美容院出左單",
    "美容院工作",
    "求美容院提介",
    "脫毛機",
    "靈氣美容",
]


def main():
    df = pd.read_csv(INPUT_PATH, encoding="utf-8")
    total = len(df)

    drop_reason = pd.Series("", index=df.index, dtype="object")
    title = df["thread_title"].fillna("").astype(str)
    reply = df["reply_text"].fillna("").astype(str)
    off_topic_pattern = "|".join(re.escape(term) for term in OFF_TOPIC_TERMS)

    mask = (drop_reason == "") & title.str.contains(off_topic_pattern, case=False, regex=True, na=False)
    drop_reason.loc[mask] = "off_topic_thread"

    mask = (drop_reason == "") & (reply.str.strip().str.len() < 15)
    drop_reason.loc[mask] = "too_short"

    mask = (drop_reason == "") & reply.duplicated(keep="first")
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
