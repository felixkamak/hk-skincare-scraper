import re
import sys
from pathlib import Path

import pandas as pd


SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parents[1] if SCRIPT_DIR.parent.name == "scripts" else SCRIPT_DIR
INPUT_DIR = PROJECT_ROOT / "data result" / "demand data source"
CLEAN_OUTPUT_DIR = PROJECT_ROOT / "data result" / "clean" / "demand"
AUDIT_OUTPUT_DIR = PROJECT_ROOT / "data result" / "audit"
OUTPUT_FILE = CLEAN_OUTPUT_DIR / "instagram_kept.csv"
REMOVED_FILE = AUDIT_OUTPUT_DIR / "instagram_removed.csv"
POSTS_FILE = "instagram_posts_raw.csv"
COMMENTS_FILE = "instagram_comments_raw.csv"

FOREIGN_RE = re.compile(r"[а-яА-Я가-힣؀-ۿ᠀-ᠿ]")
URL_RE = re.compile(r"https?://")
HASHTAG_RE = re.compile(r"#\w+")

PRICE_RE = re.compile(r"(HK\$|\$|優惠|折扣|promo|off)", re.IGNORECASE)
CONTACT_RE = re.compile(r"(whatsapp|wa\.me|DM|查詢)", re.IGNORECASE)
SIGNAL_WORDS = [
    "moistur",
    "hydrat",
    "acne",
    "pore",
    "SPF",
    "sunscreen",
    "retinol",
    "vitamin",
    "niacinamide",
    "ceramide",
    "serum",
    "toner",
    "cleanser",
    "exfoliat",
    "mask",
    "保濕",
    "暗瘡",
    "防曬",
    "精華",
    "毛孔",
    "敏感",
    "去角質",
    "修護",
]
SIGNAL_RE = re.compile("|".join(re.escape(word) for word in SIGNAL_WORDS), re.IGNORECASE)

# Filter G: clinic / salon in-person service promotion
# Triggered when post has BOTH a booking call-to-action AND an in-person service context.
# This catches posts that slip past Filter F because they contain skincare signal words
# (e.g. "毛孔", "暗瘡") alongside clinic/treatment promotional copy.
BOOKING_CTA_RE = re.compile(
    r"(立即預約|歡迎預約|即刻預約"
    r"|DM\s*免費諮詢|免費諮詢\s*DM|歡迎\s*DM|DM\s*查詢"
    r"|WhatsApp\s*:\s*\d|致電預約"
    r"|book\s*now|book\s*a\s*(slot|session|treatment|consultation|appointment)"
    r"|link\s*in\s*bio.*book|book.*link\s*in\s*bio"
    r"|\d{4}\s*\d{4}.*預約|預約.*\d{4}\s*\d{4})",
    re.IGNORECASE,
)
CLINIC_SERVICE_RE = re.compile(
    r"(療程|診所|美容院|美容中心|醫學美容"
    r"|salon|clinic|spa\s*treatment|in-clinic|in\s*clinic"
    r"|IPL|電波|水光|光子|激光|射頻|超聲刀|HIFU"
    r"|單次消費|試做價|體驗價|首次優惠|新客優惠"
    r"|眼睫毛|睫毛嫁接|nail|美甲)",
    re.IGNORECASE,
)


def require_input_file(filename):
    path = INPUT_DIR / filename
    if not path.exists():
        print(f"Could not find required input file: {path}")
        sys.exit(1)

    return path


def non_hashtag_word_count(text):
    text_without_hashtags = HASHTAG_RE.sub(" ", text)
    return len(re.findall(r"\b\w+\b", text_without_hashtags))


def is_spa_promo_only(text):
    return bool(PRICE_RE.search(text)) and bool(CONTACT_RE.search(text)) and not bool(SIGNAL_RE.search(text))


def is_clinic_service_promo(text):
    """
    Filter G: Drop posts that are promoting in-person clinic/salon services.

    These are business accounts advertising treatments (電波, IPL, 水光, etc.)
    or service bookings (睫毛, nail). They slip past Filter F because they often
    include skincare signal words alongside promo copy. The key signal is a direct
    booking call-to-action paired with an in-person service context.
    """
    return bool(BOOKING_CTA_RE.search(text)) and bool(CLINIC_SERVICE_RE.search(text))


def filter_posts(posts):
    posts = posts.copy()
    posts["caption_clean"] = posts["caption"].fillna("").astype(str).str.strip()
    posts["drop_filter"] = None
    dropped_counts = {letter: 0 for letter in ["A", "B", "C", "D", "E", "F", "G"]}

    mask = posts["drop_filter"].isna() & (posts["caption"].isna() | (posts["caption_clean"].str.len() < 30))
    posts.loc[mask, "drop_filter"] = "A"
    dropped_counts["A"] = int(mask.sum())

    mask = posts["drop_filter"].isna() & posts["caption_clean"].str.contains(FOREIGN_RE, na=False)
    posts.loc[mask, "drop_filter"] = "B"
    dropped_counts["B"] = int(mask.sum())

    mask = posts["drop_filter"].isna() & posts["caption_clean"].duplicated(keep="first")
    posts.loc[mask, "drop_filter"] = "C"
    dropped_counts["C"] = int(mask.sum())

    mask = posts["drop_filter"].isna() & (posts["caption_clean"].apply(lambda text: len(URL_RE.findall(text))) > 3)
    posts.loc[mask, "drop_filter"] = "D"
    dropped_counts["D"] = int(mask.sum())

    mask = posts["drop_filter"].isna() & (posts["caption_clean"].apply(non_hashtag_word_count) < 5)
    posts.loc[mask, "drop_filter"] = "E"
    dropped_counts["E"] = int(mask.sum())

    mask = posts["drop_filter"].isna() & posts["caption_clean"].apply(is_spa_promo_only)
    posts.loc[mask, "drop_filter"] = "F"
    dropped_counts["F"] = int(mask.sum())

    mask = posts["drop_filter"].isna() & posts["caption_clean"].apply(is_clinic_service_promo)
    posts.loc[mask, "drop_filter"] = "G"
    dropped_counts["G"] = int(mask.sum())

    kept_posts = posts[posts["drop_filter"].isna()].copy()
    return posts, kept_posts, dropped_counts


def filter_comments_for_shortcode(comments):
    comments = comments.copy()
    comments["comment_clean"] = comments["comment_text"].fillna("").astype(str).str.strip()
    comments["remove_reason"] = None

    mask = comments["remove_reason"].isna() & (comments["comment_clean"].str.len() < 15)
    comments.loc[mask, "remove_reason"] = "comment_too_short"

    mask = comments["remove_reason"].isna() & comments["comment_clean"].str.contains(FOREIGN_RE, na=False)
    comments.loc[mask, "remove_reason"] = "comment_foreign_language"

    mask = comments["remove_reason"].isna() & comments["comment_clean"].duplicated(keep="first")
    comments.loc[mask, "remove_reason"] = "comment_duplicate"

    kept_comments = comments[comments["remove_reason"].isna()]["comment_clean"].tolist()
    removed_comments = comments[comments["remove_reason"].notna()].copy()
    return kept_comments, removed_comments


def main():
    posts_file = require_input_file(POSTS_FILE)
    comments_file = require_input_file(COMMENTS_FILE)

    posts = pd.read_csv(posts_file, encoding="utf-8-sig")
    comments = pd.read_csv(comments_file, encoding="utf-8-sig")

    filtered_posts, kept_posts, dropped_counts = filter_posts(posts)

    total_posts = len(posts)
    posts_kept = len(kept_posts)
    print("Post filtering summary:")
    print(f"  total posts: {total_posts}")
    for letter in ["A", "B", "C", "D", "E", "F", "G"]:
        label = {
            "A": "caption too short / empty",
            "B": "foreign language",
            "C": "duplicate caption",
            "D": "too many URLs",
            "E": "too few non-hashtag words",
            "F": "spa/price promo (no signal words)",
            "G": "clinic/salon service booking promo",
        }[letter]
        print(f"  posts dropped by filter {letter} ({label}): {dropped_counts[letter]}")
    print(f"  posts kept: {posts_kept}")

    rows = []
    removed_rows = []
    comments_by_shortcode = {
        shortcode: group
        for shortcode, group in comments.groupby("shortcode", sort=False)
    }

    for _, post in filtered_posts[filtered_posts["drop_filter"].notna()].iterrows():
        removed_rows.append(
            {
                "record_type": "post",
                "shortcode": post["shortcode"],
                "text": post["caption_clean"],
                "remove_reason": "post_filter_" + post["drop_filter"],
            }
        )

    for _, post in kept_posts.iterrows():
        shortcode = post["shortcode"]
        caption = post["caption_clean"]
        post_comments = comments_by_shortcode.get(shortcode)

        kept_comments = []
        if post_comments is not None:
            kept_comments, removed_comments = filter_comments_for_shortcode(post_comments)
            for _, comment in removed_comments.iterrows():
                removed_rows.append(
                    {
                        "record_type": "comment",
                        "shortcode": shortcode,
                        "text": comment["comment_clean"],
                        "remove_reason": comment["remove_reason"],
                    }
                )

        if kept_comments:
            text = "[POST] " + caption + "\n[COMMENTS]\n" + "\n".join(kept_comments)
        else:
            text = "[POST] " + caption

        rows.append(
            {
                "shortcode": shortcode,
                "text": text,
                "comment_count_kept": len(kept_comments),
            }
        )

    output = pd.DataFrame(rows, columns=["shortcode", "text", "comment_count_kept"])
    removed_output = pd.DataFrame(
        removed_rows,
        columns=["record_type", "shortcode", "text", "remove_reason"],
    )
    CLEAN_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    AUDIT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")
    removed_output.to_csv(REMOVED_FILE, index=False, encoding="utf-8-sig")

    average_comments = output["comment_count_kept"].mean() if not output.empty else 0
    print("Final output summary:")
    print(f"  total rows written: {len(output)}")
    print(f"  removed rows written: {len(removed_output)}")
    print(f"  average comments per post: {average_comments:.2f}")


if __name__ == "__main__":
    main()
