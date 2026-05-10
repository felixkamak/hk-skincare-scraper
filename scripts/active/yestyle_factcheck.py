import random
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlencode, urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from track1_seed_matching import seed_dict


ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import scraper.yestyle_scraper as ys

DATA_RESULT_DIR = ROOT_DIR / "data result"
SUPPLY_GAP_FILE = DATA_RESULT_DIR / "track1_seed_demand.csv"
GAP_REPORT_FILE = DATA_RESULT_DIR / "gap_report.csv"
TRACK2_SEARCH_TERMS_FILE = DATA_RESULT_DIR / "track2_search_terms_final.csv"
SEARCH_RESULTS_FILE = DATA_RESULT_DIR / "yestyle_search_results.csv"
MISMATCH_REPORT_FILE = DATA_RESULT_DIR / "gap_mismatch_report.csv"

BASE_URL = "https://www.yesstyle.com"
SEARCH_URL = "https://www.yesstyle.com/en/list.html"
SEARCH_BPT = "48"
REQUESTS_MIN_PRODUCTS = 1
SELENIUM_WAIT_SECONDS = 5
MAX_SELENIUM_PAGES = 3

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xhtml;q=0.9,*/*;q=0.8",
}

TRAILING_WORDS = {"products", "product", "for", "from", "and", "in"}
BODY_PRODUCT_TERMS = {
    "body lotion", "body wash", "body cream", "body scrub", "body milk",
    "body gel", "hand cream", "hand lotion", "foot cream",
    "shower gel", "body oil", "body butter",
}

MAKEUP_PRODUCT_TERMS = {
    "concealer", "foundation", "cushion foundation", "bb cream", "cc cream",
    "loose powder", "compact powder", "blush", "contour",
}

ACCESSORY_TERMS = {
    "open ring", "stainless steel ring", "necklace", "earring",
    "bracelet", "bangle", "pendant", "modeling pack",
}

EXCLUDED_PRODUCT_TERMS = BODY_PRODUCT_TERMS | MAKEUP_PRODUCT_TERMS | ACCESSORY_TERMS

KEYWORD_PRODUCT_VALIDATORS = {
    "benzoyl_peroxide": ["benzoyl"],
    "skin1004": ["skin1004"],
    "tatcha": ["tatcha"],
}

ZERO_RESULT_TEXT = "0 \u4ef6\u5546\u54c1"
request_session = requests.Session()
request_session.headers.update(REQUEST_HEADERS)


def safe_dismiss_popups(driver):
    close_selectors = [
        "[aria-label='Close']",
        "[aria-label='close']",
        "button[class*='close']",
        "button[class*='Close']",
        "button[id*='close']",
        "[class*='modal'] button[class*='close']",
        "[class*='popup'] button[class*='close']",
        "[class*='RegionSelector'] button",
        "[class*='regionSelector'] button",
    ]
    skip_words = ("chat", "bot", "message", "messenger", "intercom", "zendesk")

    for selector in close_selectors:
        try:
            for element in driver.find_elements("css selector", selector):
                element_attrs = " ".join(
                    [
                        element.get_attribute("id") or "",
                        element.get_attribute("class") or "",
                        element.get_attribute("aria-label") or "",
                        element.get_attribute("title") or "",
                    ]
                ).lower()
                if any(word in element_attrs for word in skip_words):
                    continue
                if element.is_displayed():
                    element.click()
                    time.sleep(0.2)
        except Exception:
            pass

    try:
        driver.execute_script(
            """
            for (const selector of [
                '[id*="chat" i]', '[class*="chat" i]',
                '[id*="bot" i]', '[class*="bot" i]',
                '[id*="messenger" i]', '[class*="messenger" i]',
                '[id*="intercom" i]', '[class*="intercom" i]',
                '[id*="zendesk" i]', '[class*="zendesk" i]',
                'iframe[src*="chat" i]', 'iframe[src*="messenger" i]'
            ]) {
                document.querySelectorAll(selector).forEach((el) => {
                    el.style.display = 'none';
                    el.style.visibility = 'hidden';
                    el.style.pointerEvents = 'none';
                });
            }
            """
        )
    except Exception:
        pass


def normalize_search_text(value):
    text = str(value).strip()
    if any("\u4e00" <= char <= "\u9fff" for char in text):
        return text
    text = text.lower()
    text = re.sub(r"[-_/]+", " ", text)
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def extract_track2_search_term(need):
    words = normalize_search_text(need).split()
    filtered_words = [word for word in words if word not in TRAILING_WORDS]

    if "hormonal" in filtered_words and "skin" in filtered_words:
        hormonal_index = filtered_words.index("hormonal")
        skin_index = filtered_words.index("skin")
        if hormonal_index < skin_index:
            return " ".join(filtered_words[hormonal_index : skin_index + 1])

    return " ".join(filtered_words[:3])


def load_keywords():
    keywords = []

    supply_gap = pd.read_csv(SUPPLY_GAP_FILE)
    supply_gap.columns = [col.lstrip("﻿").strip() for col in supply_gap.columns]
    for _, row in supply_gap.iterrows():
        demand_count = row.get("total_count", 0)
        if pd.isna(demand_count) or float(demand_count) < 10:
            continue

        keyword = str(row.get("ingredient", "")).strip()
        search_term = normalize_search_text(keyword.replace("_", " "))
        if not search_term:
            continue

        keywords.append(
            {
                "keyword": keyword,
                "search_term": search_term,
                "demand_count": int(float(demand_count)),
                "source": "track1",
                "lang": "en",
            }
        )

        for term in seed_dict.get(keyword, []):
            term = str(term).strip()
            if not term:
                continue
            if not any("\u4e00" <= char <= "\u9fff" for char in term):
                continue
            keywords.append(
                {
                    "keyword": keyword,
                    "search_term": term,
                    "demand_count": int(float(demand_count)),
                    "source": "track1",
                    "lang": "cn",
                }
            )

    track2_terms = pd.read_csv(DATA_RESULT_DIR / "track2_search_terms_kept.csv")
    for _, row in track2_terms.iterrows():
        keyword = str(row.get("representative_need", "")).strip()
        demand_count = row.get("total_frequency", 0)
        if pd.isna(demand_count) or float(demand_count) < 3:
            continue

        for col in ["search_term_1", "search_term_2", "search_term_3"]:
            search_term = normalize_search_text(str(row.get(col, "") or ""))
            if not search_term:
                continue
            keywords.append(
                {
                    "keyword": keyword,
                    "search_term": search_term,
                    "demand_count": int(float(demand_count)),
                    "source": "track2",
                    "lang": "en",
                }
            )

        for col in ["search_term_cn_1", "search_term_cn_2"]:
            cn_term = str(row.get(col, "") or "").strip()
            if not cn_term:
                continue
            if not any("\u4e00" <= char <= "\u9fff" for char in cn_term):
                continue
            keywords.append(
                {
                    "keyword": keyword,
                    "search_term": cn_term,
                    "demand_count": int(float(demand_count)),
                    "source": "track2",
                    "lang": "cn",
                }
            )

    return keywords


def parse_price(text):
    match = re.search(r"(?:HK|NT|US)?\$\s*([\d,]+(?:\.\d+)?)", text)
    if not match:
        return None
    return float(match.group(1).replace(",", ""))


def parse_rating(text):
    patterns = [
        r"([\d.]+)\s*out of\s*5",
        r"rating[:\s]+([\d.]+)",
        r"([\d.]+)\s*stars?",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return float(match.group(1))
    return 0.0


def parse_review_count(text):
    matches = re.findall(r"\(([\d,]+)\)", text)
    if matches:
        return int(matches[-1].replace(",", ""))

    match = re.search(r"([\d,]+)\s*(?:reviews?|ratings?)", text, flags=re.IGNORECASE)
    if match:
        return int(match.group(1).replace(",", ""))

    return 0


def relevant_search_tokens(search_term):
    return [token for token in normalize_search_text(search_term).split() if len(token) >= 3]


def token_matches_word(token, word):
    if token == word:
        return True
    if len(token) >= 5 and len(word) >= 5:
        return token[:5] == word[:5]
    return False


def text_matches_search(text, search_term):
    normalized_text = normalize_search_text(text)
    normalized_term = normalize_search_text(search_term)
    tokens = relevant_search_tokens(search_term)

    if not normalized_text or not tokens:
        return False
    if normalized_term and normalized_term in normalized_text:
        return True

    words = set(normalized_text.split())
    if len(tokens) == 1:
        return any(token_matches_word(tokens[0], word) for word in words)
    return all(any(token_matches_word(token, word) for word in words) for token in tokens)


def product_url_from_link(link):
    href = link.get("href", "")
    if not href or "pid." not in href or "info.html" not in href:
        return ""
    return urljoin(BASE_URL, href)


def nearest_product_card(link):
    node = link
    for _ in range(7):
        if node is None:
            break
        text = node.get_text(" ", strip=True)
        product_link_count = len(node.select('a[href*="pid."][href*="info.html"]'))
        if parse_price(text) is not None and product_link_count <= 2:
            return node
        node = node.parent
    return None


def product_name_and_brand(card, product_url):
    link_texts = []
    for link in card.select('a[href*="pid."][href*="info.html"]'):
        text = link.get_text(" ", strip=True)
        if text:
            link_texts.append(text)

    lines = [line.strip() for line in card.get_text("\n", strip=True).splitlines() if line.strip()]
    non_price_lines = [line for line in lines if parse_price(line) is None]

    product_name = ""
    brand = ""

    if link_texts:
        product_name = max(link_texts, key=len)
    elif non_price_lines:
        product_name = non_price_lines[-1]

    if product_name in non_price_lines:
        index = non_price_lines.index(product_name)
        if index > 0:
            brand = non_price_lines[index - 1]

    if not product_name and product_url:
        slug = product_url.split("/info.html", 1)[0].rsplit("/", 1)[-1]
        product_name = slug.replace("-", " ").strip()

    return product_name, brand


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


def selenium_search_url(search_term):
    return f"{SEARCH_URL}?{urlencode({'q': search_term, 'bpt': SEARCH_BPT})}"


def page_indicates_zero_results(driver):
    body_text = driver.find_element("tag name", "body").text.lower()
    zero_markers = [
        ZERO_RESULT_TEXT,
        "0 item",
        "0 product",
        "no result",
        "no products found",
        "no search result",
    ]
    return any(marker.lower() in body_text for marker in zero_markers)


def selenium_has_products(driver, search_term):
    soup = BeautifulSoup(driver.page_source, "html.parser")
    return bool(parse_products_from_soup(soup, search_term))


def scroll_selenium_page(driver):
    for _ in range(3):
        driver.execute_script("window.scrollBy(0, window.innerHeight * 2)")
        time.sleep(1)


def find_next_button(driver):
    selectors = [
        "a[aria-label*='Next']",
        "button[aria-label*='Next']",
        "a[title*='Next']",
        "button[title*='Next']",
        ".pagination-next a",
        ".pagination-next button",
        "li.next a",
        "li.next button",
    ]

    for selector in selectors:
        for element in driver.find_elements("css selector", selector):
            classes = (element.get_attribute("class") or "").lower()
            aria_disabled = (element.get_attribute("aria-disabled") or "").lower()
            disabled = element.get_attribute("disabled")
            if aria_disabled == "true" or disabled or "disabled" in classes:
                continue
            if element.is_displayed() and element.is_enabled():
                return element

    xpath = (
        "//a[contains(translate(., 'NEXT', 'next'), 'next') or contains(., '>')]"
        "|//button[contains(translate(., 'NEXT', 'next'), 'next') or contains(., '>')]"
    )
    for element in driver.find_elements("xpath", xpath):
        classes = (element.get_attribute("class") or "").lower()
        aria_disabled = (element.get_attribute("aria-disabled") or "").lower()
        disabled = element.get_attribute("disabled")
        if aria_disabled == "true" or disabled or "disabled" in classes:
            continue
        if element.is_displayed() and element.is_enabled():
            return element

    return None


def click_next_page(driver):
    next_button = find_next_button(driver)
    if not next_button:
        return False

    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", next_button)
    time.sleep(0.3)
    driver.execute_script("arguments[0].click();", next_button)
    time.sleep(2)
    safe_dismiss_popups(driver)
    return True


def scrape_with_selenium(driver, search_term):
    driver.get(selenium_search_url(search_term))
    time.sleep(2)
    safe_dismiss_popups(driver)

    for _ in range(SELENIUM_WAIT_SECONDS):
        if page_indicates_zero_results(driver):
            return []
        if selenium_has_products(driver, search_term):
            break
        time.sleep(1)
    else:
        if page_indicates_zero_results(driver):
            return []
        if not selenium_has_products(driver, search_term):
            return []

    products = []
    seen = set()

    for page in range(1, MAX_SELENIUM_PAGES + 1):
        scroll_selenium_page(driver)

        if page_indicates_zero_results(driver):
            return []

        soup = BeautifulSoup(driver.page_source, "html.parser")
        for product in parse_products_from_soup(soup, search_term):
            key = product["product_url"]
            if key in seen:
                continue
            seen.add(key)
            products.append(product)

        if page >= MAX_SELENIUM_PAGES:
            break
        if not click_next_page(driver):
            break

    return products


def empty_search_results_frame():
    return pd.DataFrame(
        columns=[
            "keyword",
            "search_term",
            "source",
            "demand_count",
            "product_name",
            "brand",
            "price_hkd",
            "rating",
            "review_count",
            "product_url",
        ]
    )


def apply_product_filters(rows):
    results = rows.copy() if isinstance(rows, pd.DataFrame) else pd.DataFrame(rows)
    if results.empty:
        return results

    if "product_name" in results.columns:
        def is_excluded_product(name):
            name_lower = str(name).lower()
            return any(term in name_lower for term in EXCLUDED_PRODUCT_TERMS)
        results = results[~results["product_name"].apply(is_excluded_product)]

    if not results.empty and "keyword" in results.columns and "product_name" in results.columns:
        def passes_keyword_validator(row):
            required_tokens = KEYWORD_PRODUCT_VALIDATORS.get(str(row["keyword"]), [])
            if not required_tokens:
                return True
            name_l = str(row["product_name"]).lower()
            return any(t in name_l for t in required_tokens)
        results = results[results.apply(passes_keyword_validator, axis=1)]

    return results


def build_mismatch_report(keyword_items, result_rows):
    results = apply_product_filters(result_rows)
    if not results.empty and "product_name" in results.columns:
        def is_excluded_product(name):
            name_lower = str(name).lower()
            return any(term in name_lower for term in EXCLUDED_PRODUCT_TERMS)
        results = results[~results["product_name"].apply(is_excluded_product)]

    from collections import defaultdict
    grouped = defaultdict(list)
    for item in keyword_items:
        group_key = (item["keyword"], item["source"], item["demand_count"])
        grouped[group_key].append(item)

    def best_result_for_lang(items, lang):
        lang_items = [i for i in items if i.get("lang") == lang]
        best_products = 0
        best_term = ""
        best_avg_review = 0.0

        for item in lang_items:
            if results.empty:
                continue
            mask = (
                (results["keyword"] == item["keyword"])
                & (results["search_term"] == item["search_term"])
                & (results["source"] == item["source"])
            )
            keyword_results = results[mask]
            required_tokens = KEYWORD_PRODUCT_VALIDATORS.get(keyword, [])
            if required_tokens:
                def name_passes(name):
                    name_l = str(name).lower()
                    return any(t in name_l for t in required_tokens)
                keyword_results = keyword_results[keyword_results["product_name"].apply(name_passes)]
            products_found = len(keyword_results)
            if products_found > best_products:
                best_products = products_found
                best_term = item["search_term"]
                best_avg_review = round(float(keyword_results["review_count"].mean()), 1)

        return best_products, best_term, best_avg_review

    report_rows = []
    for (keyword, source, demand_count), items in grouped.items():
        has_cn = any(i.get("lang") == "cn" for i in items)

        en_products, en_term, en_avg_review = best_result_for_lang(items, "en")

        if has_cn:
            cn_products, cn_term, cn_avg_review = best_result_for_lang(items, "cn")
            cn_products_out = cn_products
            cn_avg_review_out = cn_avg_review
        else:
            cn_products, cn_term, cn_avg_review = None, "", None
            cn_products_out = None
            cn_avg_review_out = None

        # Overall = best of en and cn by products_found; break tie by avg_review
        cn_for_compare = cn_products if cn_products is not None else 0
        cn_review_for_compare = cn_avg_review if cn_avg_review is not None else 0.0

        if cn_for_compare > en_products:
            overall_products = cn_products
            overall_avg_review = cn_avg_review
        elif en_products > cn_for_compare:
            overall_products = en_products
            overall_avg_review = en_avg_review
        else:
            overall_products = en_products
            overall_avg_review = max(en_avg_review, cn_review_for_compare)

        # Gap classification
        variety_ok = overall_products >= max(3, demand_count * 0.05)
        traction_ok = overall_avg_review >= 30

        mismatch_score = round(
            demand_count / (min(overall_products, 10) * (overall_avg_review + 1) + 1), 4
        )

        if overall_products == 0:
            gap_type = "zero_supply"
        elif variety_ok and traction_ok:
            gap_type = "covered"
        elif not variety_ok and not traction_ok:
            gap_type = "trend_sales_mismatch"
        else:
            gap_type = "partial_gap"

        report_rows.append({
            "keyword": keyword,
            "source": source,
            "demand_count": demand_count,
            "en_products_found": en_products,
            "en_best_search_term": en_term,
            "en_avg_review": en_avg_review,
            "cn_products_found": cn_products_out,
            "cn_best_search_term": cn_term,
            "cn_avg_review": cn_avg_review_out,
            "overall_products": overall_products,
            "overall_avg_review": overall_avg_review,
            "mismatch_score": mismatch_score,
            "gap_type": gap_type,
        })

    return pd.DataFrame(report_rows).sort_values("mismatch_score", ascending=False)


def main():
    ys._dismiss_popups = safe_dismiss_popups

    keyword_items = load_keywords()
    search_items_by_term = {}
    keyword_items_by_term = {}
    for item in keyword_items:
        dedupe_key = item["search_term"].strip().lower()
        if not dedupe_key:
            continue

        keyword_items_by_term.setdefault(dedupe_key, []).append(item)
        if (
            dedupe_key not in search_items_by_term
            or item["demand_count"] > search_items_by_term[dedupe_key]["demand_count"]
        ):
            search_items_by_term[dedupe_key] = item

    search_items = list(search_items_by_term.values())
    result_rows = []
    driver = None

    test_results = {}
    test_items = search_items[:3]
    for item in test_items:
        try:
            test_results[item["search_term"]] = scrape_with_requests(item["search_term"])
        except Exception:
            test_results[item["search_term"]] = None

    use_selenium = bool(test_items) and all(
        test_results.get(item["search_term"]) is None for item in test_items
    )

    if use_selenium:
        print("[MODE] Using Selenium (browser)")
        driver = ys._get_driver()
    else:
        print("[MODE] Using requests (fast)")

    try:
        for index, item in enumerate(search_items, start=1):
            print(
                f"[{index}/{len(search_items)}] Searching YesStyle for "
                f"{item['search_term']!r}"
            )

            if use_selenium:
                products = scrape_with_selenium(driver, item["search_term"])
                sleep_seconds = random.uniform(1, 2)
            else:
                products = test_results.pop(item["search_term"], None)
                if products is None:
                    try:
                        products = scrape_with_requests(item["search_term"])
                    except Exception as exc:
                        print(f"[DEBUG path-C] exception | term={item['search_term']!r} | {exc}")
                        products = None
                products = products or []
                sleep_seconds = random.uniform(0.5, 1.5)

            print(f"  found {len(products)} products")

            if item["source"] == "track1" and not products:
                kw_key = item["keyword"]
                fallback_terms = seed_dict.get(kw_key, [])
                if len(fallback_terms) > 1:
                    fallback_term = normalize_search_text(fallback_terms[1])
                    if fallback_term:
                        try:
                            if use_selenium:
                                fb_products = scrape_with_selenium(driver, fallback_term)
                            else:
                                fb_products = scrape_with_requests(fallback_term) or []
                        except Exception:
                            fb_products = []
                        if fb_products:
                            products = fb_products
                            print(f"  fallback '{fallback_term}' found {len(products)} products")

            dedupe_key = item["search_term"].strip().lower()
            for original_item in keyword_items_by_term.get(dedupe_key, []):
                for product in products:
                    result_rows.append(
                        {
                            "keyword": original_item["keyword"],
                            "search_term": original_item["search_term"],
                            "source": original_item["source"],
                            "demand_count": original_item["demand_count"],
                            **product,
                        }
                    )

            time.sleep(sleep_seconds)
    finally:
        if driver is not None:
            driver.quit()

    filtered_results = apply_product_filters(result_rows)
    search_results = filtered_results if not filtered_results.empty else empty_search_results_frame()
    search_results.to_csv(SEARCH_RESULTS_FILE, index=False)

    mismatch_report = build_mismatch_report(keyword_items, filtered_results.to_dict("records"))
    mismatch_report.to_csv(MISMATCH_REPORT_FILE, index=False)

    print(f"Wrote {SEARCH_RESULTS_FILE}")
    print(f"Wrote {MISMATCH_REPORT_FILE}")


if __name__ == "__main__":
    main()
