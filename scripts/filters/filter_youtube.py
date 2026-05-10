import os
import re
from pathlib import Path

import pandas as pd


ROOT_DIR = Path(__file__).resolve().parents[2]
INPUT_PATH = ROOT_DIR / "data result" / "demand data source" / "youtube_comments_raw.csv"
KEPT_PATH = ROOT_DIR / "data result" / "clean" / "demand" / "youtube_kept.csv"
REMOVED_PATH = ROOT_DIR / "data result" / "audit" / "youtube_removed.csv"

OFF_TOPIC_TERMS = [
    "haul",
    "開箱",
    "戰利品",
    "彩妝",
    "makeup",
    "fashion",
    "vlog",
    "DAISO",
    "Sephora",
    "MUA",
    "outfit",
]


def main():
    df = pd.read_csv(INPUT_PATH, encoding="utf-8")
    total = len(df)

    drop_reason = pd.Series("", index=df.index, dtype="object")
    title = df["video_title"].fillna("").astype(str)
    comment = df["comment_text"].fillna("").astype(str)
    off_topic_pattern = "|".join(re.escape(term) for term in OFF_TOPIC_TERMS)

    mask = (drop_reason == "") & title.str.contains(off_topic_pattern, case=False, regex=True, na=False)
    drop_reason.loc[mask] = "off_topic_video"

    mask = (drop_reason == "") & (comment.str.strip().str.len() < 15)
    drop_reason.loc[mask] = "too_short"

    emoji_pattern = re.compile(
        r'^[\U00010000-\U0010ffff\u2600-\u27ff\u2300-\u23ff\u2B50-\u2B55'
        r'\u2700-\u27BF\uFE00-\uFE0F\u200D\u20E3\s\u2640-\u2642'
        r'\u0030-\u0039\u00A9\u00AE\u2122\u2139❤♥]+$'
    )
    mask = (drop_reason == "") & comment.str.match(emoji_pattern, na=False)
    drop_reason.loc[mask] = "emoji_only"

    mask = (drop_reason == "") & comment.duplicated(keep="first")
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
