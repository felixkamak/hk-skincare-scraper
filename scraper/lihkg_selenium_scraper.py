import csv
import json
import re
import time

import undetected_chromedriver as uc

CATEGORY_ID = 40
OUTPUT_FILE = "lihkg_skincare_selenium.csv"

KEYWORDS = ["護膚", "skincare", "美容", "護膚品", "skin care"]
TIME_CUTOFF = 1704067200  # 2024-01-01 00:00:00 UTC
MAX_CATEGORY_PAGES = 30
MAX_THREAD_PAGES = 3


# ── Browser setup ─────────────────────────────────────────────────────────────

def launch_browser():
    print("[INFO] Launching undetected Chrome...")
    options = uc.ChromeOptions()
    options.add_argument("--window-size=1280,800")
    # Enable CDP performance logging so we can capture API responses the SPA makes
    options.set_capability("goog:loggingPrefs", {"performance": "ALL"})
    driver = uc.Chrome(options=options, headless=False, version_main=147)
    driver.set_script_timeout(30)
    print("[INFO] Visiting LIHKG homepage to pass Cloudflare challenge...")
    driver.get("https://lihkg.com")
    time.sleep(15)
    # Keep response bodies in CDP buffer so getResponseBody doesn't fail after a few seconds
    try:
        driver.execute_cdp_cmd("Network.enable", {
            "maxTotalBufferSize": 10000000,
            "maxResourceBufferSize": 10000000,
        })
    except Exception:
        pass
    print("[INFO] Browser ready.")
    return driver


# ── CDP response capture ───────────────────────────────────────────────────────
# get_log('performance') drains the buffer each call, so successive calls return
# only new network events since the last call.

def drain_api_responses(driver, url_fragment):
    """Return {url: parsed_json} for API responses matching url_fragment."""
    collected = {}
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
            if url_fragment not in url:
                continue
            rid = msg["params"]["requestId"]
            try:
                body = driver.execute_cdp_cmd("Network.getResponseBody", {"requestId": rid})
                raw = body.get("body", "")
                if raw:
                    collected[url] = json.loads(raw)
                else:
                    print(f"  [DEBUG] Empty body: {url}")
            except Exception as e:
                print(f"  [DEBUG] getResponseBody failed for {url}: {e}")
        except Exception:
            pass
    return collected


def scroll_for_more(driver, rounds=3, pause=3):
    """Scroll down in increments to trigger infinite-scroll API calls."""
    for _ in range(rounds):
        driver.execute_script("window.scrollBy(0, window.innerHeight * 2)")
        time.sleep(pause)


def scroll_category_container(driver):
    """Scroll the LIHKG thread-list container (overflow div, not window) to trigger next page."""
    driver.execute_script("""
        var best = null, bestH = 0;
        document.querySelectorAll('*').forEach(function(el) {
            try {
                var oy = window.getComputedStyle(el).overflowY;
                if ((oy === 'auto' || oy === 'scroll') && el.scrollHeight > el.clientHeight + 50) {
                    if (el.scrollHeight > bestH) { bestH = el.scrollHeight; best = el; }
                }
            } catch(e) {}
        });
        if (best) { best.scrollTop = best.scrollHeight; }
        window.scrollTo(0, document.documentElement.scrollHeight);
    """)


# ── Helpers ───────────────────────────────────────────────────────────────────

def is_skincare_thread(title):
    return any(kw.lower() in title.lower() for kw in KEYWORDS)


def clean_text(raw):
    return re.sub(r"<[^>]+>", "", raw or "").strip()


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    driver = launch_browser()

    try:
        # ── Step 1: collect matching thread IDs ───────────────────────────────
        print(f"[INFO] Scanning category {CATEGORY_ID} (up to {MAX_CATEGORY_PAGES} pages)...")
        matched_threads = []
        seen_ids = set()

        driver.get(f"https://lihkg.com/category/{CATEGORY_ID}")
        time.sleep(8)

        for page in range(1, MAX_CATEGORY_PAGES + 1):
            print(f"[INFO] Category page {page}...")

            responses = drain_api_responses(driver, "api_v2/thread/category")

            if not responses:
                print(f"[INFO] No API response on page {page}, stopping.")
                break

            new_ids = 0
            for _, data in responses.items():
                items = data.get("response", {}).get("items", [])
                for item in items:
                    tid = item.get("thread_id")
                    if not tid or tid in seen_ids:
                        continue
                    new_ids += 1
                    seen_ids.add(tid)
                    title = item.get("title", "")
                    if is_skincare_thread(title):
                        matched_threads.append({"thread_id": tid, "title": title})

            if new_ids == 0:
                print(f"[INFO] No new threads on page {page}, stopping.")
                break

            print(f"[INFO] Page {page} done — {new_ids} new threads, {len(matched_threads)} matched so far.")

            scroll_category_container(driver)
            time.sleep(8)

        print(f"[INFO] {len(matched_threads)} matched threads found.")

        # ── Step 2: fetch replies for each matched thread ─────────────────────
        all_rows = []
        for thread in matched_threads:
            thread_id = thread["thread_id"]
            title = thread["title"]
            thread_rows = 0

            for page_num in range(1, MAX_THREAD_PAGES + 1):
                print(f"  Thread {thread_id} page {page_num}...")
                driver.get(f"https://lihkg.com/thread/{thread_id}/page/{page_num}")
                time.sleep(5)

                responses = drain_api_responses(driver, f"api_v2/thread/{thread_id}")

                # Scroll if SPA lazy-loads replies
                if not responses:
                    scroll_for_more(driver, rounds=2, pause=3)
                    responses = drain_api_responses(driver, f"api_v2/thread/{thread_id}")

                if not responses:
                    print(f"  No reply data for thread {thread_id} page {page_num}, stopping thread.")
                    break

                for _, data in responses.items():
                    replies = data.get("response", {}).get("item_data", [])
                    for reply in replies:
                        reply_time = reply.get("reply_time", 0)
                        if reply_time < TIME_CUTOFF:
                            continue
                        text = clean_text(reply.get("msg", ""))
                        if len(text) < 10:
                            continue
                        all_rows.append({
                            "thread_id": thread_id,
                            "thread_title": title,
                            "category_id": CATEGORY_ID,
                            "reply_text": text,
                            "like_count": reply.get("like_count", 0),
                            "dislike_count": reply.get("dislike_count", 0),
                            "reply_time": reply_time,
                        })
                        thread_rows += 1

                time.sleep(2)

            print(f"  Thread {thread_id}: {thread_rows} replies")

        # ── Step 3: save CSV ──────────────────────────────────────────────────
        if all_rows:
            with open(OUTPUT_FILE, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(
                    f,
                    fieldnames=["thread_id", "thread_title", "category_id",
                                "reply_text", "like_count", "dislike_count", "reply_time"],
                )
                writer.writeheader()
                writer.writerows(all_rows)
            print(f"DONE: {len(all_rows)} replies saved to {OUTPUT_FILE}")
        else:
            print("[WARN] No replies collected.")

    finally:
        driver.quit()


if __name__ == "__main__":
    main()
