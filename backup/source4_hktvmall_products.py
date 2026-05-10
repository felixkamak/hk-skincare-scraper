import requests
import csv
import time
import re
import json

# ── Config ─────────────────────────────────────────────────────────────────────

# The category search page (returns 200, SSR HTML with embedded store metadata)
SEARCH_URL = (
    "https://www.hktvmall.com/hktv/en/main/search"
    "?q=%3Arelevance%3Astreet%3Amain%3Acategory%3AAA16050000000"
    "&currentPage={page}&pageSize=48"
)

HKTV_BASE   = "https://www.hktvmall.com"
OUTPUT_FILE = "hktvmall_skincare_products.csv"
PAGE_DELAY  = 0.8

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept":          "text/html,application/xhtml+xml,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer":         "https://www.hktvmall.com/",
}

# Regex to pull /p/{STORE_S_SKU} hrefs from any page HTML
_PRODUCT_RE = re.compile(r'/p/([A-Z][A-Z0-9]+_S_[A-Za-z0-9_\-]+)')


# ── Session ────────────────────────────────────────────────────────────────────

def make_session():
    s = requests.Session()
    s.headers.update(HEADERS)
    return s


# ── Step 1: extract store codes from the category search page ─────────────────

def get_store_codes(session):
    """
    The skincare category page is JS-rendered (no product cards in HTML),
    but the SSR response embeds MetaTagData with brand store codes.
    We harvest those codes to build a list of store pages to crawl.
    """
    print("[INFO] Fetching category page for store codes...")
    r = session.get(SEARCH_URL.format(page=0), timeout=20)
    print(f"  Status: {r.status_code}")

    # Pull every /s/STORECODE from the HTML
    codes = list(dict.fromkeys(re.findall(r'/s/([A-Z][A-Z0-9]+)', r.text)))
    print(f"  Found {len(codes)} store codes in page metadata")
    return codes


# ── Step 2: scrape each store page for product URLs ───────────────────────────

def get_product_urls_from_store(session, store_code):
    """
    Store pages ARE server-side rendered and contain product <a href> links.
    We extract every /p/{CODE} href found.
    """
    url = f"{HKTV_BASE}/hktv/en/main/s/{store_code}"
    try:
        r = session.get(url, timeout=20)
        if r.status_code != 200:
            return []
        matches = _PRODUCT_RE.findall(r.text)
        urls = list(dict.fromkeys(
            f"{HKTV_BASE}/hktv/en/main/s/{store_code}/p/{code}"
            for code in matches
        ))
        return urls
    except Exception as e:
        print(f"  [WARN] store {store_code}: {e}")
        return []


# ── Step 3: parse product detail pages via JSON-LD ────────────────────────────

def parse_product_page(html, url):
    """
    Product detail pages are SSR and embed a JSON-LD Product schema block
    with name, brand, and offer price — no JavaScript required.
    """
    for block in re.findall(
        r'type="application/ld\+json">(.*?)</script>', html, re.DOTALL
    ):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        if data.get("@type") != "Product":
            continue

        name = data.get("name", "").strip()
        if not name:
            continue

        brand_field = data.get("brand", {})
        brand = (
            brand_field.get("name", "")
            if isinstance(brand_field, dict)
            else str(brand_field)
        ).strip()

        price = ""
        offers = data.get("offers", {})
        if isinstance(offers, dict):
            price = str(offers.get("price", "")).strip()
        elif isinstance(offers, list) and offers:
            price = str(offers[0].get("price", "")).strip()
        if not price:
            m = re.search(r'"price"\s*:\s*"?([0-9,]+\.?[0-9]*)"?', html)
            if m:
                price = m.group(1).replace(",", "")

        return {"name": name, "brand": brand, "price": price, "url": url}

    return None


def fetch_product(session, url):
    try:
        r = session.get(url, timeout=20)
        if r.status_code == 200:
            return parse_product_page(r.text, url)
    except Exception as e:
        print(f"  [WARN] {url}: {e}")
    return None


# ── Main ───────────────────────────────────────────────────────────────────────

def scrape():
    session = make_session()

    # 1. Discover store codes from the category page metadata
    store_codes = get_store_codes(session)
    if not store_codes:
        print("[WARN] No store codes found. Check network or URL.")
        return

    # 2. Collect product URLs from each store's SSR page
    print(f"\n[INFO] Crawling {len(store_codes)} store pages for product links...")
    all_product_urls = []
    seen = set()
    for i, code in enumerate(store_codes, 1):
        urls = get_product_urls_from_store(session, code)
        new  = [u for u in urls if u not in seen]
        seen.update(new)
        all_product_urls.extend(new)
        if new:
            print(f"  [{i:03d}/{len(store_codes)}] {code}: +{len(new)} products")
        time.sleep(PAGE_DELAY)

    print(f"\n[INFO] Total product URLs discovered: {len(all_product_urls)}")

    # 3. Fetch each product detail page and extract JSON-LD fields
    print("[INFO] Fetching product details...")
    all_products = []
    total = len(all_product_urls)
    for i, url in enumerate(all_product_urls, 1):
        slug = url.split("/p/")[-1][:40]
        print(f"  [{i:05d}/{total}] {slug}")
        row = fetch_product(session, url)
        if row:
            all_products.append(row)
        time.sleep(0.4)

    # 4. Save CSV
    if all_products:
        with open(OUTPUT_FILE, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=["name", "brand", "price", "url"])
            writer.writeheader()
            writer.writerows(all_products)
        print(f"\n[DONE] {len(all_products)} products saved to {OUTPUT_FILE}")
    else:
        print("\n[WARN] No products collected.")


if __name__ == "__main__":
    scrape()
