"""
Instagram Phase 1: Scrape posts from hashtags and save to CSV.
Run: python instagram_post_scraper.py

After this finishes:
  1. Delete .instagram_cookies.json
  2. Run instagram_comment_scraper.py
"""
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
    from selenium import webdriver
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.action_chains import ActionChains
    from selenium.webdriver.common.keys import Keys
    from selenium.common.exceptions import TimeoutException, WebDriverException
    from selenium.webdriver.firefox.options import Options as FirefoxOptions
except ImportError:
    print("Error: Run: pip install selenium")
    sys.exit(1)

try:
    import undetected_chromedriver as uc
except ImportError:
    uc = None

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
IG_BROWSER = os.environ.get("IG_BROWSER", "chrome").strip().lower()

OUTPUT_POSTS = os.path.join("data", "instagram_posts_raw.csv")
COOKIES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".instagram_cookies.json")

POST_FIELDS = [
    "post_url", "shortcode", "date_posted", "caption",
    "hashtags_in_caption", "likes_count", "comments_count",
    "is_video", "username", "hashtag_scraped",
]

LOGIN_URL  = "https://www.instagram.com/accounts/login/"
IG_HOME    = "https://www.instagram.com"
API_FRAGS  = ["/graphql/query", "/api/v1/tags", "/api/v1/feed/tag", "sections", "fbsearch"]
SKIP_FRAGS = ["analytics", "logging", "ads_manager", "pixel", "banzai"]
POST_LINK_RE = re.compile(r"instagram\.com/(p|reel)/([^/?#]+)/?|/(p|reel)/([^/?#]+)/?")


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


def _shortcode_from_url(url):
    if not url:
        return ""
    match = POST_LINK_RE.search(url)
    if not match:
        return ""
    return match.group(2) or match.group(4) or ""


# ── Browser ───────────────────────────────────────────────────────────────────

def launch_browser():
    print(f"[INFO] Launching browser ({IG_BROWSER})...")
    if IG_BROWSER == "firefox":
        options = FirefoxOptions()
        options.set_preference("intl.accept_languages", "en-US,en")
        options.set_preference("dom.webdriver.enabled", False)
        driver = webdriver.Firefox(options=options)
        driver.set_window_size(1440, 900)
        driver.set_script_timeout(30)
        return driver

    if uc is None:
        print("Error: Run: pip install undetected-chromedriver or set IG_BROWSER=firefox")
        sys.exit(1)

    def chrome_options():
        options = uc.ChromeOptions()
        options.add_argument("--window-size=1440,900")
        options.add_argument("--lang=en-US")
        options.set_capability("goog:loggingPrefs", {"performance": "ALL"})
        return options

    try:
        driver = uc.Chrome(options=chrome_options(), headless=False, version_main=147)
    except Exception:
        driver = uc.Chrome(options=chrome_options(), headless=False)
    driver.set_script_timeout(30)
    return driver


def _is_logged_in(driver):
    try:
        url = driver.current_url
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
    if os.path.exists(COOKIES_FILE):
        print("[INFO] Loading saved cookies...")
        _load_cookies(driver)
        if _is_logged_in(driver):
            print("[INFO] Logged in via saved cookies.")
            return
        print("[WARN] Saved cookies expired.")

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


def _post_row_from_link(href, hashtag):
    shortcode = _shortcode_from_url(href)
    if not shortcode:
        return None
    is_reel = "/reel/" in href
    return {
        "post_url": f"https://www.instagram.com/{'reel' if is_reel else 'p'}/{shortcode}/",
        "shortcode": shortcode,
        "date_posted": "",
        "caption": "",
        "hashtags_in_caption": "",
        "likes_count": 0,
        "comments_count": 0,
        "is_video": is_reel,
        "username": "",
        "hashtag_scraped": hashtag,
    }


def _extract_posts_from_dom(driver, hashtag, seen):
    try:
        hrefs = driver.execute_script("""
            var out = [];
            var anchors = document.querySelectorAll('a[href*="/p/"], a[href*="/reel/"]');
            for (var i = 0; i < anchors.length; i++) {
                var href = anchors[i].href || anchors[i].getAttribute('href') || '';
                if (href) out.push(href);
            }
            return Array.from(new Set(out));
        """)
    except Exception:
        return []

    rows = []
    for href in hrefs:
        row = _post_row_from_link(href, hashtag)
        if row and row["shortcode"] not in seen:
            seen.add(row["shortcode"])
            rows.append(row)
    return rows


def _post_link_count(driver):
    try:
        return int(driver.execute_script(
            "return document.querySelectorAll('a[href*=\"/p/\"], a[href*=\"/reel/\"]').length"
        ))
    except Exception:
        return 0


def _page_says_no_results(driver):
    try:
        text = driver.execute_script("return document.body ? document.body.innerText : ''") or ""
    except Exception:
        return False
    markers = [
        "No results",
        "No Results",
        "\u627e\u4e0d\u5230\u7b26\u5408\u6b64\u641c\u5c0b\u689d\u4ef6\u7684\u5167\u5bb9",
        "\u67e5\u7121\u7d50\u679c",
    ]
    return any(marker in text for marker in markers)


def _wait_for_hashtag_posts(driver, seconds=25):
    for _ in range(seconds):
        if _post_link_count(driver) > 0:
            return True
        if _page_says_no_results(driver):
            return False
        time.sleep(1)
    return _post_link_count(driver) > 0


def _safe_execute_script(driver, script, *args, default=None):
    try:
        return driver.execute_script(script, *args)
    except (TimeoutException, WebDriverException) as e:
        print(f"  [WARN] Chrome command timed out/failed; continuing: {type(e).__name__}")
        return default
    except Exception as e:
        print(f"  [WARN] Chrome command failed; continuing: {type(e).__name__}")
        return default


def _scroll_state(driver):
    state = _safe_execute_script(driver, """
        var doc = document.scrollingElement || document.documentElement || document.body;
        return {
            top: window.scrollY || doc.scrollTop || 0,
            height: Math.max(
                doc.scrollHeight || 0,
                document.body ? document.body.scrollHeight || 0 : 0,
                document.documentElement ? document.documentElement.scrollHeight || 0 : 0
            ),
            client: window.innerHeight || doc.clientHeight || 0,
            links: document.querySelectorAll('a[href*="/p/"], a[href*="/reel/"]').length,
            tag: doc.tagName || 'window'
        };
    """, default=None)
    return state or {"top": 0, "height": 0, "client": 0, "links": 0, "tag": "unknown"}


def _instagram_scroll(driver, stuck=False):
    amount = random.randint(850, 1250)
    if stuck:
        amount = random.randint(350, 700)
        try:
            ActionChains(driver).scroll_by_amount(0, -450).perform()
            time.sleep(random.uniform(0.4, 0.8))
        except Exception:
            pass

    try:
        ActionChains(driver).scroll_by_amount(0, amount).perform()
    except Exception:
        try:
            body = driver.find_element(By.TAG_NAME, "body")
            body.send_keys(Keys.PAGE_DOWN)
        except Exception:
            pass

    ok = _safe_execute_script(driver, """
        var amount = arguments[0];
        var doc = document.scrollingElement || document.documentElement || document.body;
        window.scrollBy(0, amount);
        if (doc) {
            doc.scrollTop = (doc.scrollTop || 0) + amount;
        }
        return true;
    """, amount, default=False)
    return bool(ok)


# ── Hashtag scraper ───────────────────────────────────────────────────────────

def scrape_hashtag(driver, hashtag, seen_shortcodes):
    rows = []
    local_seen = set()
    target_urls = [
        f"https://www.instagram.com/explore/search/keyword/?q={hashtag}",
        f"https://www.instagram.com/explore/search/keyword/?q=%23{hashtag}",
        f"https://www.instagram.com/explore/tags/{hashtag}/",
        f"https://www.instagram.com/explore/tags/{hashtag}/?hl=en",
    ]
    print(f"  Navigating to #{hashtag}...")

    reached = False
    for attempt in range(3):
        target_url = target_urls[attempt % len(target_urls)]
        driver.get(target_url)
        time.sleep(5)
        current = driver.current_url
        hashtag_lower = hashtag.lower()
        looks_like_target = (
            f"/tags/{hashtag_lower}" in current.lower()
            or f"q={hashtag_lower}" in current.lower()
            or f"q=%23{hashtag_lower}" in current.lower()
            or f"q=%2523{hashtag_lower}" in current.lower()
        )
        if looks_like_target and _wait_for_hashtag_posts(driver):
            print(f"  [OK] On hashtag page: {current}")
            reached = True
            break
        if looks_like_target and _page_says_no_results(driver):
            print(f"  [WARN] Instagram showed no results at {current}")
        else:
            print(f"  [WARN] No posts rendered at {current}")
        print(f"  [WARN] Redirected to {current}, retrying ({attempt+1}/3)...")
        time.sleep(random.uniform(3, 6))

    if not reached:
        print(f"  [ERROR] Could not reach #{hashtag} page after 3 attempts. Skipping.")
        return []

    for _ in range(20):
        time.sleep(1)
        try:
            if _post_link_count(driver) > 0:
                break
        except Exception:
            pass

    for data in _drain_responses(driver):
        rows.extend(_extract_posts(data, hashtag, local_seen))
    rows.extend(_extract_posts_from_dom(driver, hashtag, local_seen))

    stall = 0
    last_state = _scroll_state(driver)
    for step in range(90):
        scrolled = _instagram_scroll(driver, stuck=stall >= 3)
        time.sleep(random.uniform(2.5, 4))
        prev_len = len(rows)
        for data in _drain_responses(driver):
            rows.extend(_extract_posts(data, hashtag, local_seen))
        rows.extend(_extract_posts_from_dom(driver, hashtag, local_seen))
        if len(rows) >= MAX_POSTS_PER_HASHTAG:
            break
        current_state = _scroll_state(driver)
        moved = (
            current_state.get("top") != last_state.get("top")
            or current_state.get("height") != last_state.get("height")
            or current_state.get("links") != last_state.get("links")
        )
        if step and step % 10 == 0:
            print(
                f"  [scroll] step={step} rows={len(rows)} links={current_state.get('links')} "
                f"top={int(current_state.get('top') or 0)} height={int(current_state.get('height') or 0)}"
            )
        if not scrolled:
            stall += 1
            if stall >= 5:
                print("  [WARN] Chrome scroll commands are timing out repeatedly; stopping this hashtag.")
                break
        elif len(rows) == prev_len and not moved:
            stall += 1
            if stall >= 25:
                break
        else:
            stall = 0
            last_state = current_state

    for data in _drain_responses(driver):
        rows.extend(_extract_posts(data, hashtag, local_seen))
    rows.extend(_extract_posts_from_dom(driver, hashtag, local_seen))

    if not rows:
        for var in ["__additionalData", "_sharedData", "__initialData"]:
            try:
                data = driver.execute_script(f"return window.{var}")
                if data:
                    rows.extend(_extract_posts(data, hashtag, local_seen))
            except Exception:
                pass

    for row in rows:
        seen_shortcodes.add(row["shortcode"])

    return rows[:MAX_POSTS_PER_HASHTAG]


# ── Save ──────────────────────────────────────────────────────────────────────

def _save_posts(rows):
    os.makedirs("data", exist_ok=True)
    with open(OUTPUT_POSTS, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=POST_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"[INFO] Saved {len(rows)} posts to {OUTPUT_POSTS}")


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

        print("\n── Summary ──────────────────────────────")
        for tag, n in hashtag_counts.items():
            print(f"  #{tag}: {n} posts")
        print(f"  Total posts: {len(all_posts)}")
        print(f"\n[NEXT] Delete .instagram_cookies.json, then run: python instagram_comment_scraper.py")

    finally:
        driver.quit()


def smoke_test_chrome_hashtag():
    driver = launch_browser()
    try:
        if os.path.exists(COOKIES_FILE):
            print("[SMOKE] Loading saved cookies...")
            _load_cookies(driver)
            print(f"[SMOKE] logged_in={_is_logged_in(driver)}")
        driver.get(f"https://www.instagram.com/explore/search/keyword/?q={HASHTAGS[0]}")
        time.sleep(8)
        print(f"[SMOKE] browser={IG_BROWSER}")
        print(f"[SMOKE] current_url={driver.current_url}")
        print(f"[SMOKE] post_links={_post_link_count(driver)}")
        print(f"[SMOKE] no_results={_page_says_no_results(driver)}")
    finally:
        driver.quit()


def smoke_test_chrome_scroll():
    driver = launch_browser()
    try:
        if os.path.exists(COOKIES_FILE):
            print("[SMOKE] Loading saved cookies...")
            _load_cookies(driver)
            print(f"[SMOKE] logged_in={_is_logged_in(driver)}")
        driver.get(f"https://www.instagram.com/explore/search/keyword/?q={HASHTAGS[0]}")
        if not _wait_for_hashtag_posts(driver, seconds=30):
            print(f"[SMOKE] no posts rendered at {driver.current_url}")
            print(f"[SMOKE] no_results={_page_says_no_results(driver)}")
            return
        for i in range(6):
            before = _scroll_state(driver)
            _instagram_scroll(driver, stuck=i > 0 and i % 4 == 0)
            time.sleep(3)
            after = _scroll_state(driver)
            print(
                f"[SMOKE_SCROLL] {i + 1}: links {before.get('links')} -> {after.get('links')}, "
                f"top {int(before.get('top') or 0)} -> {int(after.get('top') or 0)}, "
                f"height {int(before.get('height') or 0)} -> {int(after.get('height') or 0)}"
            )
        print(f"[SMOKE] final_url={driver.current_url}")
    finally:
        driver.quit()


if __name__ == "__main__":
    if "--smoke-scroll" in sys.argv:
        smoke_test_chrome_scroll()
    elif "--smoke-test" in sys.argv:
        smoke_test_chrome_hashtag()
    else:
        main()
