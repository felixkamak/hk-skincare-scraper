import csv
import json
import os
import re
import time
from urllib.parse import quote

import undetected_chromedriver as uc

KEYWORDS = ["護膚品", "精華", "防曬", "面膜", "保濕", "skincare", "serum", "sunscreen"]
OUTPUT_FILE = os.path.join("data result", "carousell.csv")
MAX_PAGES = 5

API_FRAGMENTS = ["/api/", "/graphql", "api-service", "search", "listing"]
SKIP_FRAGMENTS = ["analytics", "tracking", "gtm", "facebook", "google", "amplitude", "sentry"]


# ── Browser setup ─────────────────────────────────────────────────────────────

def launch_browser():
    print("[INFO] Launching undetected Chrome...")
    options = uc.ChromeOptions()
    options.add_argument("--window-size=1280,800")
    options.set_capability("goog:loggingPrefs", {"performance": "ALL"})
    driver = uc.Chrome(options=options, headless=False, version_main=147)
    driver.set_script_timeout(30)
    print("[INFO] Visiting Carousell homepage...")
    driver.get("https://www.carousell.com.hk")
    time.sleep(10)
    print("[INFO] Browser ready.")
    return driver


# ── CDP response capture ───────────────────────────────────────────────────────

def drain_api_responses(driver):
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
            if not any(f in url for f in API_FRAGMENTS):
                continue
            if any(f in url for f in SKIP_FRAGMENTS):
                continue
            rid = msg["params"]["requestId"]
            body = driver.execute_cdp_cmd("Network.getResponseBody", {"requestId": rid})
            raw = body.get("body", "")
            if raw:
                try:
                    collected.append((url, json.loads(raw)))
                except Exception:
                    pass
        except Exception:
            pass
    return collected


# ── Listing extraction ────────────────────────────────────────────────────────

_UI_STRINGS = {
    "買家保障", "buyer protection", "boosted", "ad", "sponsored",
    "featured", "sold", "reserved", "pre-order",
}


def _try_listing(item, keyword):
    if not isinstance(item, dict):
        return None
    title = str(item.get("title") or item.get("name") or "").strip()
    if not title or len(title) < 3 or title.lower() in _UI_STRINGS:
        return None

    p = (item.get("price") or item.get("listingPrice") or item.get("priceDetail") or
         item.get("priceDisplay") or item.get("price_display"))
    if not p:
        return None

    price = ""
    if isinstance(p, dict):
        price = str(p.get("amount") or p.get("value") or p.get("display") or
                    p.get("amountLocalised") or "")
    elif isinstance(p, (str, int, float)):
        price = str(p)

    listing_url = ""
    if item.get("url"):
        u = item["url"]
        listing_url = u if u.startswith("http") else "https://www.carousell.com.hk" + u
    elif item.get("slug"):
        listing_url = f"https://www.carousell.com.hk/p/{item['slug']}"
    elif item.get("id"):
        listing_url = f"https://www.carousell.com.hk/p/{item['id']}"

    description = str(
        item.get("description") or item.get("belowFold") or
        item.get("excerpt") or item.get("snippet") or item.get("body") or ""
    ).strip()[:300]

    return {
        "title": title,
        "price": price,
        "description": description,
        "listing_url": listing_url,
        "keyword": keyword,
    }


def extract_listings_from_data(obj, keyword, _depth=0):
    rows = []
    if _depth > 10:
        return rows
    if isinstance(obj, list):
        for item in obj:
            hit = _try_listing(item, keyword)
            if hit:
                rows.append(hit)
            else:
                rows.extend(extract_listings_from_data(item, keyword, _depth + 1))
    elif isinstance(obj, dict):
        hit = _try_listing(obj, keyword)
        if hit:
            rows.append(hit)
        else:
            for v in obj.values():
                rows.extend(extract_listings_from_data(v, keyword, _depth + 1))
    return rows


# ── __NEXT_DATA__ extraction (richer data, already on page — no extra requests) ──

def extract_from_next_data(driver, keyword):
    """Read window.__NEXT_DATA__ embedded in the search page for full listing data."""
    try:
        next_data = driver.execute_script("return window.__NEXT_DATA__")
        if next_data:
            return extract_listings_from_data(next_data, keyword)
    except Exception:
        pass
    return []


# ── DOM fallback ──────────────────────────────────────────────────────────────

_DOM_SKIP = {"買家保障", "buyer protection", "boosted", "ad", "sponsored", "sold", "reserved"}


def extract_listings_from_dom(driver, keyword):
    rows = []
    try:
        links = driver.execute_script("""
            return Array.from(document.querySelectorAll('a[href*="/p/"]')).map(function(a) {
                var pTags = Array.from(a.querySelectorAll('p, span, h2, h3'));
                var skip = ['買家保障','Buyer Protection','Boosted'];
                var titleEl = pTags.find(function(el) {
                    var t = el.innerText.trim();
                    return t.length > 3 && !skip.includes(t);
                });
                var descEl = pTags.find(function(el) {
                    var t = el.innerText.trim();
                    return t.length > 20 && titleEl && el !== titleEl;
                });
                return {
                    href: a.href,
                    text: a.innerText,
                    titleHint: titleEl ? titleEl.innerText.trim() : '',
                    descHint: descEl ? descEl.innerText.trim() : '',
                };
            });
        """)
        seen = set()
        for link in (links or []):
            href = link.get("href", "")
            if not href or href in seen:
                continue
            seen.add(href)
            lines = [l.strip() for l in (link.get("text") or "").split("\n") if l.strip()]
            title = link.get("titleHint", "")
            if not title or title.lower() in _DOM_SKIP:
                title = next((l for l in lines if l.lower() not in _DOM_SKIP and len(l) > 3), "")
            if not title:
                continue
            price = next((l for l in lines if "HK$" in l or "$" in l), "")
            description = link.get("descHint", "")[:300]
            rows.append({
                "title": title,
                "price": price,
                "description": description,
                "listing_url": href,
                "keyword": keyword,
            })
    except Exception as e:
        print(f"  [WARN] DOM extraction error: {e}")
    return rows


def scroll_for_more(driver, rounds=3, pause=2):
    for _ in range(rounds):
        driver.execute_script("window.scrollBy(0, window.innerHeight * 2)")
        time.sleep(pause)


# ── Description helpers ────────────────────────────────────────────────────────

def _clean_url(url):
    """Strip tracking query params, keep only the clean listing path."""
    return url.split("?")[0].rstrip("/") + "/"


def _find_desc_in_obj(obj, depth=0):
    """Recursively search __NEXT_DATA__ (Python dict) for the listing description."""
    if depth > 20 or not obj:
        return ""
    if isinstance(obj, list):
        if obj and isinstance(obj[0], str):
            parts = [x for x in obj if isinstance(x, str) and len(x) > 5]
            if parts:
                return "\n".join(parts)
        for item in obj:
            r = _find_desc_in_obj(item, depth + 1)
            if r:
                return r
        return ""
    if not isinstance(obj, dict):
        return ""
    for key in ("description", "belowFold", "listingDescription", "body"):
        v = obj.get(key)
        if isinstance(v, str) and len(v) > 10:
            return re.sub(r"<[^>]+>", " ", v).strip()
        if isinstance(v, list):
            parts = [x for x in v if isinstance(x, str) and len(x) > 5]
            if parts:
                return "\n".join(parts)
    for v in obj.values():
        r = _find_desc_in_obj(v, depth + 1)
        if r:
            return r
    return ""


def fetch_descriptions_by_navigation(driver, rows):
    """
    Navigate to each listing page and extract description from the HTML meta tag.
    Carousell server-renders <meta name="description"> with the full listing text,
    so it's available within ~1s of page load — no need to wait for React.
    window.stop() aborts the rest of the page load as soon as the tag is found.
    """
    missing = [r for r in rows if not r.get("description") and r.get("listing_url")]
    total = len(missing)
    if total == 0:
        return

    est_min = max(1, total * 2 // 60)
    print(f"[INFO] Fetching descriptions via meta tag ({total} pages, ~{est_min} min est.)...")

    fetched = 0
    for i, row in enumerate(missing, 1):
        url = _clean_url(row["listing_url"])
        try:
            driver.get(url)
            desc = None
            for _ in range(14):  # poll up to 7s for the meta tag
                try:
                    desc = driver.execute_script("""
                        var m = document.querySelector('meta[name="description"]');
                        if (!m) return null;
                        var c = m.getAttribute('content') || '';
                        // Strip "在 HK,HK 購買 {title}. " marketplace prefix
                        var dot = c.indexOf('. ');
                        return dot > 0 ? c.substring(dot + 2) : c;
                    """)
                except Exception:
                    pass
                if desc and len(desc) > 10:
                    break
                time.sleep(0.5)
            if desc and len(desc) > 10:
                try:
                    driver.execute_script("window.stop()")
                except Exception:
                    pass
                row["description"] = desc[:500]
                fetched += 1
        except Exception:
            pass
        if i % 50 == 0:
            print(f"  [{i}/{total}] processed, {fetched} with descriptions")
        time.sleep(0.5)

    print(f"  Done: {fetched}/{total} descriptions fetched.")


# ── Per-keyword scraper ───────────────────────────────────────────────────────

def scrape_keyword(driver, keyword):
    rows = []
    seen_urls = set()
    encoded = quote(keyword)

    for page in range(1, MAX_PAGES + 1):
        print(f"  [{keyword}] page {page}...")
        driver.get(f"https://www.carousell.com.hk/search/{encoded}/?page={page}")
        # Poll until listing links appear in the DOM (React renders async)
        for _ in range(20):
            time.sleep(1)
            try:
                if driver.execute_script(
                    "return document.querySelectorAll('a[href*=\"/p/\"]').length"
                ) > 0:
                    break
            except Exception:
                pass
        else:
            print(f"  [WARN] [{keyword}] page {page}: no links after 20s — {driver.current_url[:70]}")
        scroll_for_more(driver, rounds=3, pause=2)

        # Priority 1: __NEXT_DATA__ (has descriptions + full data, already on page)
        page_rows = extract_from_next_data(driver, keyword)

        # Priority 2: CDP-intercepted API responses
        if not page_rows:
            api_responses = drain_api_responses(driver)
            for _, data in api_responses:
                page_rows.extend(extract_listings_from_data(data, keyword))
        else:
            drain_api_responses(driver)  # drain to keep buffer clear

        # Priority 3: DOM
        if not page_rows:
            print(f"  [INFO] Falling back to DOM extraction...")
            page_rows = extract_listings_from_dom(driver, keyword)

        added = 0
        for row in page_rows:
            if row["listing_url"] not in seen_urls:
                seen_urls.add(row["listing_url"])
                rows.append(row)
                added += 1

        print(f"  [{keyword}] page {page}: {added} new listings")

        if not page_rows:
            print(f"  [{keyword}] No listings, stopping.")
            break

        time.sleep(2)

    return rows


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    os.makedirs("data result", exist_ok=True)
    driver = launch_browser()

    try:
        all_rows = []
        seen_urls = set()

        for keyword in KEYWORDS:
            print(f"\n[INFO] Searching: {keyword}")
            rows = scrape_keyword(driver, keyword)
            for row in rows:
                if row["listing_url"] not in seen_urls:
                    seen_urls.add(row["listing_url"])
                    all_rows.append(row)

        print(f"\nTotal listings found: {len(all_rows)}")

        fetch_descriptions_by_navigation(driver, all_rows)

        if all_rows:
            with open(OUTPUT_FILE, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(
                    f,
                    fieldnames=["title", "price", "description", "listing_url", "keyword"],
                )
                writer.writeheader()
                writer.writerows(all_rows)
            print(f"Saved to {OUTPUT_FILE}")
        else:
            print("[WARN] No listings collected.")

    finally:
        driver.quit()


if __name__ == "__main__":
    main()
