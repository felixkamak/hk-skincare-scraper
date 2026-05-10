"""
YesStyle skincare products scraper.

Phase 1: Collect product URLs from listing pages (SSR or Selenium fallback).
Phase 2: Fetch all product data from each detail page via JSON-LD + HTML fallback.

Detail pages are protected more aggressively than listing pages, so blocked HTTP
requests fall back to the already warmed Selenium browser.
"""
import csv
import json
import random
import re
import time
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.yesstyle.com"
CATEGORIES = {
    "face_cleanser": "https://www.yesstyle.com/en/beauty-face-cleansers/list.html/bcc.15545_bpt.46",
    "face_serum": "https://www.yesstyle.com/en/beauty-face-serums/list.html/bcc.15556_bpt.46",
    "moisturizer": "https://www.yesstyle.com/en/beauty-moisturizers/list.html/bcc.15569_bpt.46",
    "sunscreen": "https://www.yesstyle.com/en/beauty-sunscreens/list.html/bcc.15601_bpt.46",
    "toner": "https://www.yesstyle.com/en/beauty-toners/list.html/bcc.15552_bpt.46",
    "body_moisturizer": "https://www.yesstyle.com/en/beauty-body-moisturizers/list.html/bcc.15578_bpt.46",
}
OUTPUT_FILE = Path("yestyle_products.csv")
MAX_PAGES = 2

FIELDNAMES = [
    "product_name", "brand", "price_hkd", "rating",
    "review_count", "product_url", "category_tag",
    "major_ingredients", "features",
]

# ── FIX: Full browser fingerprint headers ──────────────────────────────────────
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "sec-ch-ua": '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "same-origin",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
    "Connection": "keep-alive",
}

# ── URL helpers ────────────────────────────────────────────────────────────────

def page_url(base_url, page):
    if page == 1:
        return base_url
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}pn={page}"


def _full_url(href):
    if not href:
        return ""
    return href if href.startswith("http") else BASE_URL + href


# ── FIX: Session warmup ────────────────────────────────────────────────────────

def warmup_session(session):
    """Visit homepage first to get cookies and establish a real browser session."""
    print("[INFO] Warming up session (visiting homepage)...")
    try:
        session.headers.update({"Referer": ""})
        r = session.get(BASE_URL + "/en/", timeout=20)
        r.raise_for_status()
        print(f"[INFO] Homepage loaded OK (status {r.status_code}), cookies: {len(session.cookies)} set")
        time.sleep(random.uniform(2, 4))
    except Exception as e:
        print(f"[WARN] Homepage warmup failed: {e}")


# ── Value parsers ──────────────────────────────────────────────────────────────

def _parse_price(text):
    if not text:
        return None
    cleaned = re.sub(r"[^\d.]", "", str(text).replace(",", ""))
    try:
        return float(cleaned) if cleaned else None
    except ValueError:
        return None


def _parse_rating(text):
    if not text:
        return None
    m = re.search(r"(\d+\.?\d*)", str(text))
    try:
        return float(m.group(1)) if m else None
    except ValueError:
        return None


def _parse_review_count(text):
    if not text:
        return None
    m = re.search(r"\d+", str(text).replace(",", ""))
    try:
        return int(m.group()) if m else None
    except ValueError:
        return None


# ── List page: URL extraction only ────────────────────────────────────────────

def _extract_urls_from_page(soup):
    """Return unique product detail URLs from a listing page."""
    urls = []
    seen = set()
    for a in soup.select('a[href*="pid."]'):
        href = a.get("href", "")
        if "info.html" not in href:
            continue
        url = _full_url(href)
        if url and url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


# ── SSR fetch ──────────────────────────────────────────────────────────────────

def fetch_page_ssr(session, base_url, page):
    # FIX: set Referer to BASE_URL for listing pages
    session.headers.update({"Referer": BASE_URL + "/en/"})
    try:
        r = session.get(page_url(base_url, page), timeout=20)
        r.raise_for_status()
    except Exception as e:
        print(f"  [WARN] SSR fetch failed page {page}: {e}")
        return None
    soup = BeautifulSoup(r.text, "html.parser")
    urls = _extract_urls_from_page(soup)
    return urls if urls else None


# ── Selenium fallback ──────────────────────────────────────────────────────────

_driver = None
_detail_http_blocked = False
_PRODUCT_LINK_QUERY = "return document.querySelectorAll('a[href*=\"pid.\"]').length"
_PRODUCT_DETAIL_READY_QUERY = """
return document.querySelector('script[type="application/ld+json"]')
    || document.querySelector('h1')
    || document.title;
"""


def _dismiss_popups(driver):
    from selenium.webdriver.common.by import By
    selectors = [
        "[aria-label='Close']", "[aria-label='close']",
        "button[class*='close']", "button[class*='Close']",
        "button[id*='close']",
        "[class*='modal'] button[class*='close']",
        "[class*='popup'] button[class*='close']",
        "[class*='RegionSelector'] button",
        "[class*='regionSelector'] button",
        "[class*='overlay']",
    ]
    for selector in selectors:
        try:
            for el in driver.find_elements(By.CSS_SELECTOR, selector):
                if el.is_displayed():
                    el.click()
                    time.sleep(0.4)
        except Exception:
            pass


def _get_driver():
    global _driver
    if _driver is not None:
        return _driver
    try:
        import undetected_chromedriver as uc
    except ImportError:
        raise RuntimeError(
            "undetected_chromedriver not installed. Run: pip install undetected-chromedriver"
        )
    print("[INFO] Launching undetected Chrome (Selenium fallback)...")

    def chrome_options():
        options = uc.ChromeOptions()
        options.add_argument("--window-size=1280,900")
        options.add_argument("--lang=en-US")
        return options

    try:
        _driver = uc.Chrome(options=chrome_options(), headless=False, version_main=147)
    except Exception:
        _driver = uc.Chrome(options=chrome_options(), headless=False)
    _driver.set_script_timeout(30)
    print("[INFO] Visiting YesStyle homepage to establish session...")
    _driver.get(BASE_URL + "/en/")
    time.sleep(10)
    _dismiss_popups(_driver)
    time.sleep(2)
    print("[INFO] Browser ready.")
    return _driver


def fetch_page_selenium(base_url, page):
    driver = _get_driver()
    url = page_url(base_url, page)
    print(f"  [Selenium] Loading page {page}...")
    driver.get(url)
    time.sleep(3)
    _dismiss_popups(driver)
    for _ in range(30):
        time.sleep(1)
        try:
            if driver.execute_script(_PRODUCT_LINK_QUERY) > 0:
                break
        except Exception:
            pass
    else:
        print(f"  [WARN] No product links (pid.) found after 30s on page {page}")
    for _ in range(4):
        driver.execute_script("window.scrollBy(0, window.innerHeight * 2)")
        time.sleep(1.5)
    soup = BeautifulSoup(driver.page_source, "html.parser")
    return _extract_urls_from_page(soup)


def sync_session_cookies_from_driver(session):
    """Copy browser cookies into requests.Session after Selenium passes protection."""
    if _driver is None:
        return
    for cookie in _driver.get_cookies():
        domain = cookie.get("domain", ".yesstyle.com")
        session.cookies.set(cookie["name"], cookie.get("value", ""), domain=domain)


# ── Product detail fetch ───────────────────────────────────────────────────────

_SECTION_HEADING_RE = re.compile(
    r"^(Major Ingredients|Features|Benefits|How to use|How to Use|"
    r"Skin Type|About the Brand|About brand|Description|Directions|Details|Related Tags)",
    re.IGNORECASE,
)


def _text_after_heading(full_text, keyword):
    """Return text between a heading containing keyword and the next section heading."""
    lines = full_text.splitlines()
    collecting = False
    collected = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if keyword.lower() in stripped.lower() and len(stripped) < 80:
            collecting = True
            continue
        if collecting:
            if _SECTION_HEADING_RE.match(stripped) and keyword.lower() not in stripped.lower():
                break
            collected.append(stripped)
    return " ".join(collected).strip()


def parse_product_detail_soup(soup):
    result = {
        "product_name": "", "brand": "", "price_hkd": None,
        "rating": None, "review_count": None,
        "major_ingredients": "", "features": "",
    }

    # ── JSON-LD: most reliable for name / brand / price / rating / reviews ─
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        if data.get("@type") == "Product":
            result["product_name"] = str(data.get("name") or "").strip()
            brand_field = data.get("brand", {})
            result["brand"] = (
                brand_field.get("name", "") if isinstance(brand_field, dict) else str(brand_field)
            ).strip()
            offers = data.get("offers", {})
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            if isinstance(offers, dict):
                result["price_hkd"] = _parse_price(str(offers.get("price", "")))
            agg = data.get("aggregateRating") or {}
            if agg:
                result["rating"] = _parse_rating(str(agg.get("ratingValue", "")))
                result["review_count"] = _parse_review_count(
                    str(agg.get("reviewCount", agg.get("ratingCount", "")))
                )
            break

    # ── HTML fallbacks for any field still missing ─────────────────────────
    if not result["product_name"]:
        h1 = soup.find("h1")
        if h1:
            result["product_name"] = h1.get_text(strip=True)
        else:
            title_tag = soup.find("title")
            if title_tag:
                result["product_name"] = title_tag.get_text(strip=True).split("|")[0].strip()

    if not result["brand"]:
        for sel in ["a[href*='bab.']", "[class*='brand'] a", "[itemprop='brand']"]:
            el = soup.select_one(sel)
            if el and el.get_text(strip=True):
                result["brand"] = el.get_text(strip=True)
                break

    if not result["price_hkd"]:
        for node in soup.find_all(string=re.compile(r"HK\$|\$\s*\d")):
            price = _parse_price(str(node))
            if price and price > 0:
                result["price_hkd"] = price
                break

    if not result["rating"]:
        for sel in ["[aria-label*='rating']", "[aria-label*='stars']", "[class*='rating']"]:
            el = soup.select_one(sel)
            if el:
                rating = _parse_rating(el.get("aria-label") or el.get_text())
                if rating:
                    result["rating"] = rating
                    break

    if not result["review_count"]:
        for sel in ["[class*='review-count']", "[class*='reviewCount']", "[class*='review']"]:
            el = soup.select_one(sel)
            if el:
                rc = _parse_review_count(el.get_text())
                if rc:
                    result["review_count"] = rc
                    break

    # ── Major Ingredients ──────────────────────────────────────────────────
    full_text = soup.get_text(separator="\n")
    raw_ingredients = _text_after_heading(full_text, "Major Ingredients")
    disclaimer = "Ingredients subject to change"
    if disclaimer in raw_ingredients:
        raw_ingredients = raw_ingredients[:raw_ingredients.index(disclaimer)].strip()
    result["major_ingredients"] = raw_ingredients

    # ── Features: prefer li elements within the Features section ──────────
    features = ""
    features_heading_tag = None
    for tag in soup.find_all(["h2", "h3", "h4", "dt", "strong", "b", "p", "span"]):
        txt = (tag.get_text() or "").strip()
        if len(txt) < 60 and (txt.lower() == "features" or txt.lower().startswith("features")):
            features_heading_tag = tag
            break
    if features_heading_tag:
        container = features_heading_tag.parent
        items = container.find_all("li") if container else []
        if not items:
            sib = features_heading_tag.find_next_sibling()
            while sib:
                items = sib.find_all("li")
                if items:
                    break
                sib = sib.find_next_sibling()
        if items:
            features = " | ".join(li.get_text(strip=True) for li in items if li.get_text(strip=True))
    if not features:
        raw_features = _text_after_heading(full_text, "Features")
        features = raw_features[:1000] if raw_features else ""
    result["features"] = features

    return result


def fetch_product_detail_selenium(session, url):
    driver = _get_driver()
    print(f"  [Selenium] Fetching detail: {url}")
    driver.get(url)
    _dismiss_popups(driver)

    for _ in range(35):
        time.sleep(1)
        try:
            ready_value = driver.execute_script(_PRODUCT_DETAIL_READY_QUERY)
            title = driver.title or ""
            if ready_value and "Just a moment" not in title:
                break
        except Exception:
            pass
    else:
        print(f"  [WARN] Detail page did not become ready in Selenium: {url}")

    try:
        driver.execute_script("window.scrollBy(0, window.innerHeight)")
        time.sleep(1)
    except Exception:
        pass

    sync_session_cookies_from_driver(session)
    soup = BeautifulSoup(driver.page_source, "html.parser")
    return parse_product_detail_soup(soup)


def fetch_product_detail(session, url, referer_url=None, force_selenium=False):
    global _detail_http_blocked

    if force_selenium:
        return fetch_product_detail_selenium(session, url)

    session.headers.update({
        "Referer": referer_url if referer_url else BASE_URL + "/en/",
        "sec-fetch-site": "same-origin",
    })

    try:
        r = session.get(url, timeout=20)
        if r.status_code != 200:
            print(f"  [WARN] HTTP {r.status_code} for {url}; retrying with Selenium")
            _detail_http_blocked = True
            return fetch_product_detail_selenium(session, url)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
    except Exception as e:
        print(f"  [ERROR] Request failed for {url}: {e}; retrying with Selenium")
        _detail_http_blocked = True
        return fetch_product_detail_selenium(session, url)

    title = (soup.find("title").get_text(" ", strip=True) if soup.find("title") else "")
    if "Just a moment" in title or "Cloudflare" in soup.get_text(" ", strip=True)[:1000]:
        print(f"  [WARN] Block page detected for {url}; retrying with Selenium")
        _detail_http_blocked = True
        return fetch_product_detail_selenium(session, url)

    detail = parse_product_detail_soup(soup)
    if not detail.get("product_name"):
        print(f"  [WARN] No name in HTTP HTML for {url}; retrying with Selenium")
        _detail_http_blocked = True
        return fetch_product_detail_selenium(session, url)

    return detail


# ── Output ─────────────────────────────────────────────────────────────────────

def save(rows):
    if not rows:
        print("[WARN] No products collected.")
        return
    target = OUTPUT_FILE
    try:
        with open(target, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
            writer.writeheader()
            writer.writerows(rows)
        print(f"[DONE] {len(rows)} products saved to {target}")
    except PermissionError:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = OUTPUT_FILE.with_name(f"yestyle_products_{ts}.csv")
        with open(target, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
            writer.writeheader()
            writer.writerows(rows)
        print(f"[DONE] {len(rows)} products saved to fallback {target}")


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    session = requests.Session()
    session.headers.update(HEADERS)

    # FIX: warm up session before any scraping
    warmup_session(session)

    all_urls = []  # list of (url, category_tag, referer_url)
    seen_urls = set()

    # Phase 1: collect product URLs from listing pages
    for category_tag, base_url in CATEGORIES.items():
        print(f"\n[INFO] Category: {category_tag}")
        use_selenium = False

        for page in range(1, MAX_PAGES + 1):
            print(f"[INFO] Page {page}...")

            if use_selenium:
                urls = fetch_page_selenium(base_url, page)
            else:
                urls = fetch_page_ssr(session, base_url, page)
                if urls is None:
                    print("[INFO] No product URLs in SSR HTML — switching to Selenium.")
                    use_selenium = True
                    urls = fetch_page_selenium(base_url, page)

            if not urls:
                print(f"[INFO] No products on page {page} — stopping.")
                break

            added = 0
            listing_referer = page_url(base_url, page)  # FIX: track which listing page we came from
            for url in urls:
                if url not in seen_urls:
                    seen_urls.add(url)
                    all_urls.append((url, category_tag, listing_referer))
                    added += 1

            print(f"  +{added} new products (total: {len(all_urls)})")
            time.sleep(random.uniform(2, 4))

    # Phase 2: fetch all data from product detail pages
    print(f"\n[INFO] Fetching details for {len(all_urls)} products...")
    all_rows = []
    for i, (url, category_tag, referer_url) in enumerate(all_urls, 1):
        # FIX: pass referer_url so each detail request looks like it came from the listing page
        detail = fetch_product_detail(
            session,
            url,
            referer_url=referer_url,
            force_selenium=_detail_http_blocked,
        )
        if not detail.get("product_name"):
            print(f"  [SKIP] No name found: {url}")
            continue
        row = {
            "product_name": detail["product_name"],
            "brand": detail["brand"],
            "price_hkd": detail["price_hkd"],
            "rating": detail["rating"],
            "review_count": detail["review_count"],
            "product_url": url,
            "category_tag": category_tag,
            "major_ingredients": detail["major_ingredients"],
            "features": detail["features"],
        }
        all_rows.append(row)
        if i % 20 == 0:
            print(f"  [{i}/{len(all_urls)}] details fetched")
        time.sleep(random.uniform(1.5, 3))

    if _driver:
        try:
            _driver.quit()
        except Exception:
            pass

    save(all_rows)


if __name__ == "__main__":
    main()
