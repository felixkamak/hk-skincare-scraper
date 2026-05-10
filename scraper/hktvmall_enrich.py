import csv
import json
import re
import time

import requests

INPUT_FILE = "hktvmall_skincare_products.csv"
OUTPUT_FILE = "hktvmall_skincare_enriched_v2.csv"
OUTPUT_FIELDS = ["name", "brand", "price", "url", "description", "rating", "review_count", "sales", "category"]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.hktvmall.com/",
}


def fetch_product(session, url):
    try:
        r = session.get(url, timeout=20)
        if r.status_code != 200:
            print(f"  [WARN] {url}: status {r.status_code}")
            return None
        html = r.text

        m = re.search(r'var productData = (\{.+?\});', html, re.DOTALL)
        if not m:
            return None

        try:
            data = json.loads(m.group(1))
        except json.JSONDecodeError:
            return None

        name = data.get('name', '').strip()
        if not name:
            return None

        brand = data.get('brandName', '').strip()

        price_data = data.get('price', {})
        price = str(price_data.get('value', '')) if isinstance(price_data, dict) else ''

        raw_summary = data.get('summary', '') or ''
        description = re.sub(r'<[^>]+>', '', raw_summary).strip()[:500]

        rating = str(data.get('averageRating', ''))
        review_count = str(data.get('numberOfReviews', ''))
        sales = data.get('salesNumberString', '')
        category = data.get('primaryCatName', '')

        return {
            'name': name,
            'brand': brand,
            'price': price,
            'url': url,
            'description': description,
            'rating': rating,
            'review_count': review_count,
            'sales': sales,
            'category': category,
        }
    except Exception as e:
        print(f"  [WARN] {url}: {e}")
        return None


def main():
    session = requests.Session()
    session.headers.update(HEADERS)

    with open(INPUT_FILE, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        products = list(reader)

    total = len(products)
    print(f"[INFO] Loaded {total} products from {INPUT_FILE}")

    enriched = []
    hits = 0
    sales_hits = 0
    for i, row in enumerate(products, 1):
        result = fetch_product(session, row["url"])
        if result is None:
            result = {
                "name": row["name"], "brand": row["brand"], "price": row["price"],
                "url": row["url"], "description": "", "rating": "",
                "review_count": "", "sales": "", "category": "",
            }
        if result["rating"] not in ("", "0", "0.0", "None"):
            hits += 1
        if result["sales"] not in ("", "None"):
            sales_hits += 1
        enriched.append(result)
        if i % 50 == 0:
            print(f"Progress: {i}/{total} | rating hits: {hits} | sales hits: {sales_hits}")
        time.sleep(0.5)

    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(enriched)

    print(f"DONE: {total} products enriched → {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
