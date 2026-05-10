"""
Instagram Phase 2: Scrape comments from public posts without login.
Instagram allows viewing public posts anonymously — just dismiss the signup popup.
No account = no account-level 429 rate limiting.

Before running:
  1. Make sure data/instagram_posts_raw.csv exists (run instagram_post_scraper.py first)

Run: python instagram_comment_scraper.py
"""
import csv
import os
import random
import re
import sys
import time

from dotenv import load_dotenv

load_dotenv()

try:
    import undetected_chromedriver as uc
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.action_chains import ActionChains
    from selenium.webdriver.common.keys import Keys
    from selenium.webdriver.remote.remote_connection import RemoteConnection
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
except ImportError:
    print("Error: Run: pip install undetected-chromedriver selenium")
    sys.exit(1)

MAX_COMMENTS_PER_POST = 25
PAGE_RESTART_INTERVAL = 25
WEBDRIVER_COMMAND_TIMEOUT = 45

INPUT_POSTS     = os.path.join("data", "instagram_posts_raw.csv")
OUTPUT_COMMENTS = os.path.join("data", "instagram_comments_raw.csv")

COMMENT_FIELDS = ["shortcode", "post_url", "hashtag_scraped", "commenter", "comment_text"]

BEAUTY_KEYWORDS = [
    # Chinese
    "護膚", "保養", "精華", "乳液", "防曬", "洗面", "爽膚水", "面膜",
    "成份", "敏感肌", "乾燥", "補濕", "毛孔", "暗瘡", "美白", "去角質",
    "眼霜", "保濕", "修護", "玻尿酸", "煙醯胺", "維他命",
    # English
    "skincare", "skin care", "serum", "moisturizer", "moisturiser",
    "cleanser", "toner", "sunscreen", "spf", "ingredient", "acne",
    "hydrat", "retinol", "niacinamide", "hyaluronic", "vitamin c",
    "essence", "emulsion", "lotion", "cream", "mask", "exfoliat",
]

NOISE_KEYWORDS = [
    "bts", "kpop", "k-pop", "concert", "演唱會", "selfie", "自拍",
    "ootd", "food", "美食", "旅行", "travel", "fitness", "gym",
]


# ── Beauty filter ─────────────────────────────────────────────────────────────

def is_beauty_post(row):
    shortcode = str(row.get("shortcode") or "")
    if len(shortcode) < 10:
        return False
    text = " ".join([
        str(row.get("caption") or ""),
        str(row.get("hashtags_in_caption") or ""),
    ]).lower()
    has_beauty = any(kw.lower() in text for kw in BEAUTY_KEYWORDS)
    has_noise  = any(kw.lower() in text for kw in NOISE_KEYWORDS)
    if not text.strip():
        return True
    return has_beauty and not has_noise


# ── Browser ───────────────────────────────────────────────────────────────────

def launch_browser():
    print("[INFO] Launching browser (no login required)...")
    try:
        RemoteConnection.set_timeout(WEBDRIVER_COMMAND_TIMEOUT)
    except Exception:
        pass
    options = uc.ChromeOptions()
    options.add_argument("--window-size=1440,900")
    options.page_load_strategy = "eager"
    driver = uc.Chrome(options=options, headless=False, version_main=147)
    driver.set_page_load_timeout(25)
    driver.set_script_timeout(20)
    return driver


def restart_browser(driver):
    try:
        driver.quit()
    except Exception:
        pass
    time.sleep(3)
    return launch_browser()


def _dismiss_signup_popup(driver):
    """Close Instagram's 'Sign up to see more' overlay if it appears."""
    selectors = [
        "[aria-label='Close']",
        "[aria-label='close']",
        "div[role='dialog'] button",
        "button[class*='close']",
        "button[class*='Close']",
        "svg[aria-label='Close']",
        "svg[aria-label='close']",
    ]
    dismissed = False
    for sel in selectors:
        try:
            for el in driver.find_elements(By.CSS_SELECTOR, sel):
                if el.is_displayed():
                    el.click()
                    time.sleep(0.4)
                    dismissed = True
                    break
            if dismissed:
                return True
        except Exception:
            pass
    # Fallback: Escape key
    try:
        driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
        time.sleep(0.4)
    except Exception:
        pass
    return dismissed


# ── Comment noise filter ──────────────────────────────────────────────────────

_NOISE_EXACT = {"回覆", "已編輯", "隱藏", "更多選項", "翻譯年糕"}
_NOISE_RE = re.compile(
    r'^\d+[週天月年小時分秒]前?$'
    r'|^\d+個讚$'
    r'|^查看全部\d+則回覆$'
    r'|^查看更多回覆$'
    r'|^\d+則回覆$'
)


def _is_comment_noise(commenter, text):
    if commenter:
        normalized_commenter = commenter.lstrip("/")
        if normalized_commenter.startswith(("accounts/", "explore/", "legal/", "web/")):
            return True
        if "/reels/audio/" in commenter or "/" in commenter:
            return True
    if text in _NOISE_EXACT:
        return True
    if _NOISE_RE.match(text):
        return True
    return False


def _is_valid_commenter(commenter):
    commenter = (commenter or "").strip()
    if not commenter:
        return False
    if "/" in commenter:
        return False
    return True


# ── Comment scraping ──────────────────────────────────────────────────────────

def _find_comment_panel(driver, textarea_el):
    """Walk up from textarea to find the first ancestor where scrollTop actually moves."""
    return driver.execute_script("""
        var el = arguments[0].parentElement;
        for (var i = 0; i < 20; i++) {
            if (!el) break;
            var before = el.scrollTop;
            el.scrollTop = 9999;
            var after = el.scrollTop;
            el.scrollTop = before;
            if (after > 0) return el;
            el = el.parentElement;
        }
        return null;
    """, textarea_el)


def _extract_visible_comment_candidates(driver):
    return driver.execute_script("""
        var spans = document.querySelectorAll('span[dir="auto"]');
        var out = [];
        for (var i = 0; i < spans.length; i++) {
            var text = (spans[i].textContent || '').trim();
            if (!text || text.length < 2 || text.length > 400) continue;
            var commenter = '';
            var el = spans[i];
            for (var j = 0; j < 6; j++) {
                el = el.parentElement;
                if (!el) break;
                var a = el.querySelector('a[href^="/"][href$="/"]');
                if (a) {
                    var h = a.getAttribute('href') || '';
                    commenter = h.replace(/^\\//, '').replace(/\\/$/, '');
                    break;
                }
            }
            out.push({commenter: commenter, text: text});
        }
        return out;
    """)


def _scroll_comments(driver, panel):
    if panel:
        driver.execute_script("arguments[0].scrollTop += 450;", panel)
    else:
        ActionChains(driver).scroll_by_amount(0, 450).perform()


def _scrape_post_comments(driver, post):
    """Open one post page anonymously and return up to MAX_COMMENTS_PER_POST comment rows."""
    url       = post.get("post_url", "")
    shortcode = post.get("shortcode", "")
    hashtag   = post.get("hashtag_scraped", "")

    driver.get(url)

    # Wait for post content to render
    try:
        WebDriverWait(driver, 30).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, 'span[dir="auto"]'))
        )
        time.sleep(2)
    except Exception:
        return []

    # Dismiss signup popup — appears after a short delay
    _dismiss_signup_popup(driver)
    time.sleep(1)

    # Find the scrollable comment panel
    panel = None

    try:
        textarea = driver.find_element(
            By.CSS_SELECTOR, 'textarea[placeholder], textarea[aria-label]'
        )
        panel = _find_comment_panel(driver, textarea)
    except Exception:
        pass

    if not panel:
        try:
            panel = driver.execute_script("""
                var els = document.querySelectorAll('div, section, main');
                for (var i = 0; i < els.length; i++) {
                    var el = els[i];
                    if (el.scrollHeight <= el.clientHeight + 20) continue;
                    var before = el.scrollTop;
                    el.scrollTop = 500;
                    var after = el.scrollTop;
                    el.scrollTop = before;
                    if (after > 0) return el;
                }
                return null;
            """)
        except Exception:
            pass

    if not panel:
        try:
            ActionChains(driver).move_by_offset(1050, 350).click().perform()
            time.sleep(0.5)
        except Exception:
            pass

    seen_texts = set()
    rows = []
    no_growth_rounds = 0

    for _ in range(40):
        previous_count = len(rows)

        try:
            results = _extract_visible_comment_candidates(driver)
        except Exception:
            break

        if not results:
            no_growth_rounds += 1
        for item in results:
            if len(rows) >= MAX_COMMENTS_PER_POST:
                break
            commenter = (item.get("commenter") or "").strip()
            text = (item.get("text") or "").strip()
            if not _is_valid_commenter(commenter):
                continue
            if not text or len(text) < 2:
                continue
            if text in seen_texts:
                continue
            if _is_comment_noise(commenter, text):
                continue
            if commenter and text.startswith(commenter):
                text = text[len(commenter):].strip()
            if len(text) < 2:
                continue
            seen_texts.add(text)
            rows.append({
                "shortcode": shortcode,
                "post_url": url,
                "hashtag_scraped": hashtag,
                "commenter": commenter,
                "comment_text": text,
            })

        if len(rows) >= MAX_COMMENTS_PER_POST:
            break

        if len(rows) == previous_count:
            no_growth_rounds += 1
        else:
            no_growth_rounds = 0

        if no_growth_rounds >= 5:
            break

        try:
            _scroll_comments(driver, panel)
        except Exception:
            break
        time.sleep(0.8)
        _dismiss_signup_popup(driver)

    return rows


# ── Save ──────────────────────────────────────────────────────────────────────

def _save_comments(rows):
    rows = [
        row for row in rows
        if _is_valid_commenter(row.get("commenter"))
    ]
    os.makedirs("data", exist_ok=True)
    with open(OUTPUT_COMMENTS, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=COMMENT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"[INFO] Saved {len(rows)} comments to {OUTPUT_COMMENTS}")


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    # Load posts
    if not os.path.exists(INPUT_POSTS):
        print(f"[ERROR] {INPUT_POSTS} not found. Run instagram_post_scraper.py first.")
        sys.exit(1)

    all_posts = []
    with open(INPUT_POSTS, "r", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            all_posts.append(row)
    print(f"[INFO] Loaded {len(all_posts)} posts from {INPUT_POSTS}")

    # Beauty filter
    filtered_posts = [p for p in all_posts if is_beauty_post(p)]
    removed = len(all_posts) - len(filtered_posts)
    print(f"[INFO] Beauty filter: {len(filtered_posts)} kept, {removed} removed from {len(all_posts)} total")

    if not filtered_posts:
        print("[WARN] No posts to scrape comments for. Exiting.")
        sys.exit(0)

    driver = launch_browser()
    try:
        est_min = max(1, len(filtered_posts) * 12 // 60)
        print(f"\n[INFO] Fetching comments for {len(filtered_posts)} posts (~{est_min} min est.)...")

        all_rows = []
        consecutive_fails = 0
        for i, post in enumerate(filtered_posts, 1):
            if not post.get("post_url"):
                continue

            # Restart browser regularly to clear memory/accumulated state
            if i > 1 and (i - 1) % PAGE_RESTART_INTERVAL == 0:
                print(f"  [INFO] Restarting browser at post {i} to clear memory...")
                driver = restart_browser(driver)
                consecutive_fails = 0

            try:
                rows = _scrape_post_comments(driver, post)
                all_rows.extend(rows)
                consecutive_fails = 0
            except Exception as e:
                print(f"  [WARN] {post.get('post_url', '')}: {e}")
                consecutive_fails += 1
                if "Read timed out" in str(e) or consecutive_fails >= 2:
                    print(f"  [INFO] {consecutive_fails} consecutive failures — restarting browser...")
                    driver = restart_browser(driver)
                    consecutive_fails = 0

            if i % 10 == 0:
                print(f"  [{i}/{len(filtered_posts)}] processed — {len(all_rows)} comments so far")
            time.sleep(random.uniform(3, 6))

    finally:
        _save_comments(all_rows)
        driver.quit()

    print("\n── Summary ──────────────────────────────")
    print(f"  Posts processed : {len(filtered_posts)}")
    print(f"  Total comments  : {len(all_rows)}")


if __name__ == "__main__":
    main()
