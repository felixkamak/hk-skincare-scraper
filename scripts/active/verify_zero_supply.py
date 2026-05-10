import sys, time, random, re
from pathlib import Path
from urllib.parse import urljoin
import pandas as pd
import requests
from bs4 import BeautifulSoup


ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


seed_dict = {
    "hyaluronic_acid": ["hyaluronic acid", "hyaluronic", "HA serum"],
    "glycerin": ["glycerin", "glycerol"],
    "ceramide": ["ceramide", "ceramides"],
    "squalane": ["squalane"],
    "niacinamide": ["niacinamide", "nicotinamide", "vitamin b3"],
    "vitamin_c": ["vitamin c", "ascorbic acid", "vit c"],
    "tranexamic_acid": ["tranexamic acid", "tranexamic"],
    "kojic_acid": ["kojic acid"],
    "arbutin": ["arbutin", "alpha arbutin"],
    "azelaic_acid": ["azelaic acid"],
    "retinol": ["retinol", "retinoid", "bakuchiol"],
    "peptide": ["peptide", "peptides", "matrixyl"],
    "collagen": ["collagen"],
    "coenzyme_q10": ["coq10", "coenzyme q10"],
    "salicylic_acid": ["salicylic acid", "BHA"],
    "aha": ["aha", "glycolic acid", "lactic acid"],
    "benzoyl_peroxide": ["benzoyl peroxide", "BPO"],
    "centella": ["centella", "cica", "madecassoside"],
    "tea_tree": ["tea tree"],
    "spf": ["spf", "sunscreen", "sunblock"],
    "zinc_oxide": ["zinc oxide"],
    "acne": ["acne", "pimple", "breakout"],
    "hyperpigmentation": ["hyperpigmentation", "dark spot", "melasma"],
    "pore": ["pore", "pores"],
    "sensitivity": ["sensitive skin", "redness", "rosacea"],
    "dryness": ["dry skin", "dryness", "dehydrated"],
    "oiliness": ["oily skin", "oiliness", "sebum"],
    "anti_aging": ["anti-aging", "wrinkle", "fine line"],
    "brightening": ["brightening", "radiance", "glow"],
    "scar": ["scar", "acne scar", "PIH"],
    "fragrance_free": ["fragrance free", "fragrance-free", "unscented"],
    "reef_safe": ["reef safe"],
    "non_comedogenic": ["non-comedogenic", "non comedogenic"],
    "clean_beauty": ["clean beauty", "natural ingredients", "vegan"],
    "barrier": ["skin barrier", "moisture barrier", "barrier repair"],
    "cosrx": ["cosrx"],
    "laneige": ["laneige"],
    "innisfree": ["innisfree"],
    "anua": ["anua"],
    "skin1004": ["skin1004"],
    "numbuzin": ["numbuzin"],
    "tatcha": ["tatcha"],
    "hada_labo": ["hada labo"],
}


BASE_URL = "https://www.yesstyle.com"
SEARCH_URL = "https://www.yesstyle.com/en/list.html"
SEARCH_BPT = "48"
REQUESTS_MIN_PRODUCTS = 1

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xhtml;q=0.9,*/*;q=0.8",
}

request_session = requests.Session()
request_session.headers.update(REQUEST_HEADERS)


def normalize_search_text(value):
    text = str(value).strip().lower()
    text = re.sub(r"[-_/]+", " ", text)
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def parse_price(text):
    match = re.search(r"(?:HK|NT|US)?\$\s*([\d,]+(?:\.\d+)?)", text)
    if not match:
        return None
    return float(match.group(1).replace(",", ""))


def parse_products_from_soup(soup, search_term):
    products = []
    seen = set()

    # Scope to the search-results grid only (excludes navbar promos and other sections)
    grid = soup.select_one("[class*='listImageGrid']")
    if grid is None:
        page_title = soup.title.string.strip() if soup.title and soup.title.string else "NO TITLE"
        all_classes = list({
            cls
            for tag in soup.find_all(True)
            for cls in (tag.get("class") or [])
            if "list" in cls.lower() or "grid" in cls.lower() or "product" in cls.lower()
        })
        print(f"[DEBUG parse] listImageGrid NOT FOUND | search_term={search_term!r} | page_title={page_title!r}")
        print(f"[DEBUG parse] candidate classes: {sorted(all_classes)[:20]}")
        return products

    for card in grid.select("a[href*='pid.'][href*='info.html']"):
        href = card.get("href", "")
        if not href or "pid." not in href or "info.html" not in href:
            continue
        product_url = urljoin(BASE_URL, href)
        if product_url in seen:
            continue

        card_text = card.get_text(" ", strip=True)

        # Brand and product name from the itemTitle element ("BRAND - Product Name")
        brand = ""
        product_name = ""
        title_el = card.select_one("[class*='itemTitle']")
        if title_el:
            title_text = title_el.get_text(" ", strip=True)
            if " - " in title_text:
                brand, _, product_name = title_text.partition(" - ")
                brand = brand.strip()
                product_name = product_name.strip()
            else:
                product_name = title_text.strip()
        if not product_name:
            slug = href.split("/info.html", 1)[0].rsplit("/", 1)[-1]
            product_name = slug.replace("-", " ").strip()

        # Current/sale price from the itemPrice element
        price = None
        price_el = card.select_one("[class*='itemPrice']")
        if price_el:
            price = parse_price(price_el.get_text(" ", strip=True))
        if price is None:
            price = parse_price(card_text)
        if price is None:
            continue

        # Review count from the dedicated review-count element (plain number, no keyword)
        review_count = 0
        review_el = card.select_one("[class*='newReviewCount']")
        if review_el:
            m = re.search(r"([\d,]+)", review_el.get_text(" ", strip=True))
            if m:
                review_count = int(m.group(1).replace(",", ""))

        # Rating from the colored star-fill width (90 px = 5 stars)
        rating = 0.0
        colored_el = card.select_one("[class*='colored']")
        if colored_el:
            style = colored_el.get("style", "")
            m = re.search(r"width:(\d+(?:\.\d+)?)px", style)
            if m:
                rating = round(min(5.0, float(m.group(1)) / 90.0 * 5), 1)

        seen.add(product_url)
        products.append(
            {
                "product_name": product_name,
                "brand": brand,
                "price_hkd": price,
                "rating": rating,
                "review_count": review_count,
                "product_url": product_url,
            }
        )

    return products


def scrape_with_requests(search_term):
    response = request_session.get(
        SEARCH_URL,
        params={"q": search_term, "bpt": SEARCH_BPT},
        timeout=10,
    )
    response.raise_for_status()

    response_text_lower = response.text.lower()
    zero_result_markers = [
        "0 件商品",
        "no results found",
        "no search result",
        "no products found",
    ]
    matched_marker = next((m for m in zero_result_markers if m.lower() in response_text_lower), None)
    if matched_marker:
        print(f"[DEBUG path-A] marker={matched_marker!r} term={search_term!r} status={response.status_code} len={len(response.text)}")
        return []

    soup = BeautifulSoup(response.text, "html.parser")

    # totalCount is embedded in a script JSON block by the SSR layer
    for sc in soup.find_all("script"):
        content = sc.string or ""
        m = re.search(r'"totalCount"\s*:\s*(\d+)', content)
        if m:
            total = int(m.group(1))
            print(f"[DEBUG path-B] totalCount={total} term={search_term!r}")
            if total == 0:
                return []
            break
    else:
        print(f"[DEBUG path-B] totalCount key not found in page scripts | term={search_term!r} | status={response.status_code}")

    products = parse_products_from_soup(soup, search_term)

    if not products or len(products) < REQUESTS_MIN_PRODUCTS:
        print(f"[DEBUG requests] 0 products parsed for {search_term!r} (page had content but parser found nothing)")
        return None

    print(f"[DEBUG requests] OK: {len(products)} products for {search_term!r}")
    return products


ZERO_KEYWORDS = {
    "skin1004": ["skin1004", "skin 1004", "skin1004 serum", "skin1004 centella"],
    "benzoyl_peroxide": ["benzoyl peroxide", "BPO", "bpo acne", "acne spot treatment"],
    "tatcha": ["tatcha", "tatcha rice wash", "tatcha dewy skin"],
}


for keyword, terms in ZERO_KEYWORDS.items():
    print(f"\n=== {keyword} ===")
    best_term = ""
    best_count = 0

    for term in terms:
        products = scrape_with_requests(term) or []
        product_count = len(products)
        print(f"term={term!r} products_found={product_count}")

        if product_count > 0:
            for product in products[:3]:
                print(f"  - {product['brand']} | {product['product_name']}")

        if product_count > best_count:
            best_term = term
            best_count = product_count

        time.sleep(random.uniform(1, 2))

    if best_count == 0:
        print(f"CONFIRMED ZERO: no products found across all {len(terms)} terms")
    else:
        print(f"SUPPLY FOUND: best term was '{best_term}' with {best_count} products")
