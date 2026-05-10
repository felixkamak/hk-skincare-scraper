import csv
import datetime
import json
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
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
except ImportError:
    print("Error: Run: pip install undetected-chromedriver selenium")
    sys.exit(1)

HASHTAGS = [
    "hkskincare",
    "hkbeauty",
    "skincarehk",
    "hkbeautyblogger",
    "hongkongskincare",
    "hkskincareaddict",
    "skincarehongkong",
]

MAX_POSTS_PER_HASHTAG = 150
MAX_COMMENTS_PER_POST = 20

OUTPUT_POSTS    = os.path.join("data", "instagram_posts_raw.csv")
OUTPUT_COMMENTS = os.path.join("data", "instagram_comments_raw.csv")
COOKIES_FILE    = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".instagram_cookies.json")

POST_FIELDS = [
    "post_url", "shortcode", "date_posted", "caption",
    "hashtags_in_caption", "likes_count", "comments_count",
    "is_video", "username", "hashtag_scraped",
]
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

def is_beauty_post(row):
    shortcode = str(row.get("shortcode") or "")
    if len(shortcode) < 10:
        return False

    text = " ".join([
        str(row.get("caption") or ""),
        str(row.get("hashtags_in_caption") or ""),
    ]).lower()

    has_beauty = any(kw.lower() in text for kw in BEAUTY_KEYWORDS)
    has_noise = any(kw.lower() in text for kw in NOISE_KEYWORDS)

    # Posts with empty caption: keep if hashtag_scraped is a beauty hashtag
    if not text.strip():
        return True

    return has_beauty and not has_noise


LOGIN_URL  = "https://www.instagram.com/accounts/login/"
IG_HOME    = "https://www.instagram.com"
API_FRAGS  = ["/graphql/query", "/api/v1/tags", "/api/v1/feed/tag", "sections"]
SKIP_FRAGS = ["analytics", "logging", "ads_manager", "pixel", "banzai"]


# ── Helpers ───────────────────────────────────────────────────────────────────

def extract_hashtags(caption):
    if not caption:
        return ""
    return ",".join(re.findall(r"#\w+", caption))


def _ts_to_date(ts):
    try:
        return datetime.datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d")
    except Exception:
        return ""


# ── Browser ───────────────────────────────────────────────────────────────────

def launch_browser():
    print("[INFO] Launching browser...")
    options = uc.ChromeOptions()
    options.add_argument("--window-size=1440,900")
    options.set_capability("goog:loggingPrefs", {"performance": "ALL"})
    driver = uc.Chrome(options=options, headless=False, version_main=147)
    driver.set_script_timeout(30)
    return driver


def _is_logged_in(driver):
    """Reliable check: sessionid cookie only exists after full authentication."""
    try:
        url = driver.current_url
        # Still on a login/challenge page — not done yet
        if any(p in url for p in ["/accounts/login", "/challenge/", "/checkpoint/", "/email/"]):
            return False
        return any(c.get("name") == "sessionid" for c in driver.get_cookies())
    except Exception:
        return False


def _save_cookies(driver):
    try:
        with open(COOKIES_FILE, "w", encoding="utf-8") as f:
            json.dump(driver.get_cookies(), f)
        print("[INFO] Cookies saved.")
    except Exception as e:
        print(f"[WARN] Could not save cookies: {e}")


def _load_cookies(driver):
    if not os.path.exists(COOKIES_FILE):
        return False
    try:
        driver.get(IG_HOME)
        time.sleep(2)
        with open(COOKIES_FILE, "r", encoding="utf-8") as f:
            cookies = json.load(f)
        for c in cookies:
            try:
                driver.add_cookie(c)
            except Exception:
                pass
        driver.refresh()
        time.sleep(4)
        return True
    except Exception:
        return False


def ensure_logged_in(driver, username, password):
    # Try saved cookies first
    if os.path.exists(COOKIES_FILE):
        print("[INFO] Loading saved cookies...")
        _load_cookies(driver)
        if _is_logged_in(driver):
            print("[INFO] Logged in via saved cookies.")
            return
        print("[WARN] Saved cookies expired.")

    # Auto-fill login form
    driver.get(LOGIN_URL)
    time.sleep(4)
    try:
        u = driver.find_element(By.NAME, "username")
        p = driver.find_element(By.NAME, "password")
        u.clear()
        u.send_keys(username)
        time.sleep(0.5)
        p.clear()
        p.send_keys(password)
        time.sleep(0.5)
        p.submit()
        print("[INFO] Credentials submitted.")
    except Exception as e:
        print(f"[WARN] Auto-fill failed ({e}). Please log in manually in the browser.")

    # Wait up to 3 minutes — user may need to enter email code
    print("[INFO] Waiting for login — enter the email code in the browser if prompted...")
    print("       Script will continue automatically once login is confirmed.")
    for _ in range(180):
        time.sleep(1)
        if _is_logged_in(driver):
            print("[INFO] Login confirmed (sessionid cookie detected).")
            _save_cookies(driver)
            time.sleep(3)
            return

    print("[ERROR] Login not detected after 3 minutes. Exiting.")
    driver.quit()
    sys.exit(1)


# ── CDP response capture ──────────────────────────────────────────────────────

def _drain_responses(driver):
    collected = []
    try:
        logs = driver.get_log("performance")
    except Exception:
        return collected
    for entry in logs:
        try:
            msg = json.loads(entry["message"])["message"]
            if msg["method"] != "Network.responseReceived":
                continue
            url = msg["params"]["response"]["url"]
            if not any(f in url for f in API_FRAGS):
                continue
            if any(f in url for f in SKIP_FRAGS):
                continue
            rid = msg["params"]["requestId"]
            body = driver.execute_cdp_cmd("Network.getResponseBody", {"requestId": rid})
            raw = body.get("body", "")
            if raw:
                try:
                    collected.append(json.loads(raw))
                except Exception:
                    pass
        except Exception:
            pass
    return collected


# ── Post extraction ───────────────────────────────────────────────────────────

def _try_post(obj, hashtag):
    if not isinstance(obj, dict):
        return None
    shortcode = obj.get("code") or obj.get("shortcode")
    if not shortcode or len(str(shortcode)) < 5:
        return None

    taken_at = obj.get("taken_at") or obj.get("taken_at_timestamp")

    caption = ""
    cap_edges = (obj.get("edge_media_to_caption") or {}).get("edges", [])
    if cap_edges:
        caption = (cap_edges[0].get("node") or {}).get("text", "")
    else:
        raw_cap = obj.get("caption")
        if isinstance(raw_cap, dict):
            caption = raw_cap.get("text", "") or ""
        elif isinstance(raw_cap, str):
            caption = raw_cap

    owner = obj.get("user") or obj.get("owner") or {}
    username = owner.get("username", "") if isinstance(owner, dict) else ""

    is_video = bool(obj.get("is_video")) or obj.get("media_type") == 2

    likes = (obj.get("like_count")
             or (obj.get("edge_liked_by") or {}).get("count")
             or (obj.get("likes") or {}).get("count") or 0)
    comments = (obj.get("comment_count")
                or (obj.get("edge_media_to_comment") or {}).get("count")
                or (obj.get("comments") or {}).get("count") or 0)

    return {
        "post_url": f"https://www.instagram.com/p/{shortcode}/",
        "shortcode": str(shortcode),
        "date_posted": _ts_to_date(taken_at) if taken_at else "",
        "caption": caption,
        "hashtags_in_caption": extract_hashtags(caption),
        "likes_count": likes,
        "comments_count": comments,
        "is_video": is_video,
        "username": username,
        "hashtag_scraped": hashtag,
    }


def _extract_posts(obj, hashtag, seen, depth=0):
    rows = []
    if depth > 15 or not obj:
        return rows
    if isinstance(obj, list):
        for item in obj:
            rows.extend(_extract_posts(item, hashtag, seen, depth + 1))
    elif isinstance(obj, dict):
        hit = _try_post(obj, hashtag)
        if hit and hit["shortcode"] not in seen:
            seen.add(hit["shortcode"])
            rows.append(hit)
        else:
            for v in obj.values():
                if isinstance(v, (dict, list)):
                    rows.extend(_extract_posts(v, hashtag, seen, depth + 1))
    return rows


# ── Comment extraction ────────────────────────────────────────────────────────

# Noise patterns that appear alongside real comments in span[dir=auto] elements
_NOISE_EXACT = {"回覆", "已編輯", "隱藏", "更多選項", "翻譯年糕"}
_NOISE_RE = re.compile(
    r'^\d+[週天月年小時分秒]前?$'    # timestamps: 27週, 3天, 5小時
    r'|^\d+個讚$'                    # like counts: 5個讚
    r'|^查看全部\d+則回覆$'          # view replies
    r'|^查看更多回覆$'
    r'|^\d+則回覆$'
)


def _is_comment_noise(commenter, text):
    if commenter and "/reels/audio/" in commenter:
        return True
    if text in _NOISE_EXACT:
        return True
    if _NOISE_RE.match(text):
        return True
    return False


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


def _is_rate_limited(driver):
    try:
        # Check for browser-level error page (ERR_TOO_MANY_REQUESTS)
        src = driver.page_source
        if "429" in src or "too many" in src.lower() or "rate limit" in src.lower():
            return True
        # Check current URL redirected to login or error
        url = driver.current_url
        if "/accounts/login" in url or "challenge" in url:
            return True
        # Check for Instagram's challenge/block page via title
        try:
            title = driver.title.lower()
            if "problem" in title or "error" in title or "429" in title:
                return True
        except Exception:
            pass
        return False
    except Exception:
        return False


def _scrape_post_comments(driver, post):
    """Open one post page and return up to MAX_COMMENTS_PER_POST comment rows."""
    url       = post.get("post_url", "")
    shortcode = post.get("shortcode", "")
    hashtag   = post.get("hashtag_scraped", "")

    driver.get(url)

    # Handle 429 rate limit
    if _is_rate_limited(driver):
        print(f"    [429] Session flagged. Saving cookies and waiting 5 minutes...")
        _save_cookies(driver)
        time.sleep(300)
        driver.get("https://www.instagram.com")
        time.sleep(5)
        try:
            driver.get(url)
        except Exception:
            pass
        if _is_rate_limited(driver):
            print(f"    [429] Still rate limited after 5 min. Stopping comment scrape.")
            return []

    # Wait for comment spans to render — 30s to match test_comments.py
    try:
        WebDriverWait(driver, 30).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, 'span[dir="auto"]'))
        )
        time.sleep(3)
    except Exception:
        return []

    # Find the scrollable comment panel — same three-tier approach as test_comments.py
    panel = None

    # Tier 1: walk up from the comment textarea
    try:
        textarea = driver.find_element(
            By.CSS_SELECTOR, 'textarea[placeholder], textarea[aria-label]'
        )
        panel = _find_comment_panel(driver, textarea)
    except Exception:
        pass

    # Tier 2: global scrollTop test — scan all divs for first one that actually scrolls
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

    # Scroll panel — or fall back to mouse-wheel at right-panel coordinates
    if panel:
        for _ in range(15):
            try:
                driver.execute_script("arguments[0].scrollTop += 350;", panel)
            except Exception:
                break
            time.sleep(0.8)
    else:
        try:
            ActionChains(driver).move_by_offset(1050, 350).click().perform()
            time.sleep(0.5)
        except Exception:
            pass
        for _ in range(15):
            try:
                ActionChains(driver).scroll_by_amount(0, 350).perform()
            except Exception:
                break
            time.sleep(0.8)

    # Extract all spans + commenters in ONE JS batch call — avoids N separate CDP round-trips
    try:
        results = driver.execute_script("""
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
    except Exception:
        return []

    if not results:
        return []

    seen_texts = set()
    rows = []
    for item in results:
        if len(rows) >= MAX_COMMENTS_PER_POST:
            break
        commenter = (item.get("commenter") or "").strip()
        text = (item.get("text") or "").strip()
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

    return rows


def fetch_comments(driver, posts):
    est_min = max(1, len(posts) * 15 // 60)
    print(f"\n[INFO] Fetching comments for {len(posts)} posts (~{est_min} min est.)...")

    all_rows = []
    for i, post in enumerate(posts, 1):
        if not post.get("post_url"):
            continue

        # Restart browser every 100 posts to clear accumulated memory/state
        if i > 1 and (i - 1) % 100 == 0:
            print(f"  [INFO] Restarting browser at post {i} to clear memory...")
            _save_cookies(driver)
            driver.quit()
            driver = launch_browser()
            _load_cookies(driver)
            time.sleep(3)

        try:
            rows = _scrape_post_comments(driver, post)
            all_rows.extend(rows)
        except Exception as e:
            print(f"  [WARN] {post.get('post_url', '')}: {e}")

        if i % 10 == 0:
            print(f"  [{i}/{len(posts)}] processed — {len(all_rows)} comments so far")
        time.sleep(random.uniform(8, 15))

    print(f"  Done: {len(all_rows)} comments from {len(posts)} posts.")
    return all_rows, driver


# ── Hashtag scraper ───────────────────────────────────────────────────────────

def scrape_hashtag(driver, hashtag, seen_shortcodes):
    rows = []
    target_url = f"https://www.instagram.com/explore/tags/{hashtag}/"
    print(f"  Navigating to #{hashtag}...")

    # Retry navigation up to 3 times if Instagram redirects away
    for attempt in range(3):
        driver.get(target_url)
        time.sleep(4)
        current = driver.current_url
        hashtag_lower = hashtag.lower()
        if (f"/tags/{hashtag_lower}" in current.lower()
                or f"q=%23{hashtag_lower}" in current.lower()
                or f"q=%2523{hashtag_lower}" in current.lower()):
            print(f"  [OK] On hashtag page: {current}")
            break
        print(f"  [WARN] Redirected to {current}, retrying ({attempt+1}/3)...")
        time.sleep(random.uniform(3, 6))
    else:
        print(f"  [ERROR] Could not reach #{hashtag} page after 3 attempts. Skipping.")
        return []

    for _ in range(20):
        time.sleep(1)
        try:
            if driver.execute_script(
                "return document.querySelectorAll('a[href*=\"/p/\"]').length"
            ) > 0:
                break
        except Exception:
            pass

    stall = 0
    for _ in range(60):
        driver.execute_script("window.scrollBy(0, window.innerHeight * 2)")
        time.sleep(random.uniform(2.5, 4))
        prev_len = len(rows)
        for data in _drain_responses(driver):
            rows.extend(_extract_posts(data, hashtag, seen_shortcodes))
        if len(rows) >= MAX_POSTS_PER_HASHTAG:
            break
        if len(rows) == prev_len:
            stall += 1
            if stall >= 20:
                break
        else:
            stall = 0

    for data in _drain_responses(driver):
        rows.extend(_extract_posts(data, hashtag, seen_shortcodes))

    # Fallback: window global data objects
    if not rows:
        for var in ["__additionalData", "_sharedData", "__initialData"]:
            try:
                data = driver.execute_script(f"return window.{var}")
                if data:
                    rows.extend(_extract_posts(data, hashtag, seen_shortcodes))
            except Exception:
                pass

    return rows[:MAX_POSTS_PER_HASHTAG]


# ── Save ──────────────────────────────────────────────────────────────────────

def _save_posts(rows):
    os.makedirs("data", exist_ok=True)
    with open(OUTPUT_POSTS, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=POST_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"[INFO] Saved {len(rows)} posts to {OUTPUT_POSTS}")


def _save_comments(rows):
    os.makedirs("data", exist_ok=True)
    with open(OUTPUT_COMMENTS, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=COMMENT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"[INFO] Saved {len(rows)} comments to {OUTPUT_COMMENTS}")


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    username = os.environ.get("IG_USERNAME")
    password = os.environ.get("IG_PASSWORD")
    if not username or not password:
        print("Error: IG_USERNAME and IG_PASSWORD must be set in .env")
        sys.exit(1)

    driver = launch_browser()
    try:
        ensure_logged_in(driver, username, password)

        # ── Phase 1: collect posts ──────────────────────────────────────────
        all_posts = []
        seen_shortcodes = set()
        hashtag_counts = {}

        for hashtag in HASHTAGS:
            print(f"\n[INFO] Scraping #{hashtag}...")
            rows = scrape_hashtag(driver, hashtag, seen_shortcodes)
            hashtag_counts[hashtag] = len(rows)
            all_posts.extend(rows)
            print(f"  Collected {len(rows)} posts from #{hashtag}")
            if hashtag != HASHTAGS[-1]:
                time.sleep(random.uniform(12, 20))

        _save_posts(all_posts)

        # ── Cool down before Phase 2 — Phase 1 makes many requests ────────
        print("\n[INFO] Cooling down 2 min before comment scraping to reset rate limits...")
        time.sleep(120)

        # ── Filter: keep only beauty-related posts ──────────────────────────
        filtered_posts = [p for p in all_posts if is_beauty_post(p)]
        removed = len(all_posts) - len(filtered_posts)
        print(f"\n[INFO] Beauty filter: {len(filtered_posts)} kept, {removed} removed from {len(all_posts)} total")

        # ── Phase 2: fetch comments ─────────────────────────────────────────
        if all_posts:
            comment_rows, driver = fetch_comments(driver, filtered_posts)
            _save_comments(comment_rows)

        # ── Summary ─────────────────────────────────────────────────────────
        print("\n── Summary ──────────────────────────────")
        for tag, n in hashtag_counts.items():
            print(f"  #{tag}: {n} posts")
        print(f"  Total posts   : {len(all_posts)}")
        print(f"  Posts after filter: {len(filtered_posts)}")
        print(f"  Total comments: {len(comment_rows) if all_posts else 0}")

    finally:
        driver.quit()


if __name__ == "__main__":
    main()
