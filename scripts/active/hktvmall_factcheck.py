"""
HKTVmall supply fact-check: same keyword pipeline and gap report as yestyle_factcheck,
using the same scraping approach as scraper/hktvmall_products.py:

  - GET /hktv/en/main/search with Hybris q = keyword + skincare category facet
  - Extract /p/{STORE}_S_* codes from HTML via hktvmall_products._PRODUCT_RE
  - Fetch each product page with hktvmall_products.fetch_product (JSON-LD)

Outputs:
  - data result/hktvmall_search_results.csv
  - data result/hktvmall_gap_mismatch_report.csv

Optional env:
  HKTV_FACTCHECK_MAX_TERMS — cap deduped searches (positive int).
  HKTV_FACTCHECK_MAX_PAGES — listing pages per keyword (default 3).
  HKTV_FACTCHECK_FETCH_DETAIL_CAP — max JSON-LD detail fetches per keyword (default 48; use 0 for no limit).
"""

from __future__ import annotations

import os
import random
import sys
import time
from pathlib import Path

import pandas as pd
import requests

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from track1_seed_matching import seed_dict

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

SCRAPER_DIR = ROOT_DIR / "scraper"
if str(SCRAPER_DIR) not in sys.path:
    sys.path.insert(0, str(SCRAPER_DIR))

import hktvmall_products as hp

import yestyle_factcheck as yfc


DATA_RESULT_DIR = ROOT_DIR / "data result"
SEARCH_RESULTS_FILE = DATA_RESULT_DIR / "hktvmall_search_results.csv"
MISMATCH_REPORT_FILE = DATA_RESULT_DIR / "hktvmall_gap_mismatch_report.csv"

MAIN_SEARCH_URL = f"{hp.HKTV_BASE}/hktv/en/main/search"

# Same category facet as scraper/hktvmall_products.py SEARCH_URL (AA16050000000 skincare)
LISTING_QUERY_SUFFIX = ":relevance:street:main:category:AA16050000000"

PAGE_SIZE = 48
DEFAULT_MAX_PAGES = 3
DETAIL_DELAY_SEC = 0.4
LISTING_DELAY_SEC = hp.PAGE_DELAY


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        return default


def _env_int_allow_zero(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        v = int(raw)
        return max(0, v)
    except ValueError:
        return default


def _sanitize_term_for_query(term: str) -> str:
    return term.strip().replace('"', " ").strip()


def _listing_q(search_term: str) -> str:
    inner = _sanitize_term_for_query(search_term)
    return f'"{inner}"{LISTING_QUERY_SUFFIX}'


def _factcheck_row_from_hp(parsed: dict | None) -> dict | None:
    if not parsed or not parsed.get("name"):
        return None
    price_raw = str(parsed.get("price") or "").strip()
    try:
        price_hkd = float(price_raw.replace(",", "")) if price_raw else 0.0
    except ValueError:
        price_hkd = 0.0
    return {
        "product_name": str(parsed["name"]).strip(),
        "brand": str(parsed.get("brand") or "").strip(),
        "price_hkd": price_hkd,
        "rating": 0.0,
        "review_count": 0,
        "product_url": str(parsed.get("url") or "").strip(),
    }


def scrape_hktvmall_search(session: requests.Session, search_term: str) -> list[dict]:
    """
    Keyword-restricted listing on main/search + per-product JSON-LD (products scraper).
    """
    max_pages = _env_int("HKTV_FACTCHECK_MAX_PAGES", DEFAULT_MAX_PAGES)
    detail_cap = _env_int_allow_zero("HKTV_FACTCHECK_FETCH_DETAIL_CAP", 48)
    unlimited_details = detail_cap == 0

    aggregated: list[dict] = []
    seen_urls: set[str] = set()
    detail_fetches = 0

    for page_idx in range(max_pages):
        params = {
            "q": _listing_q(search_term),
            "currentPage": str(page_idx),
            "pageSize": str(PAGE_SIZE),
        }
        try:
            response = session.get(MAIN_SEARCH_URL, params=params, timeout=20)
        except requests.RequestException as exc:
            print(
                f"[HKTV] main/search request failed (page {page_idx}) "
                f"{search_term!r}: {exc}",
                flush=True,
            )
            break

        if response.status_code != 200:
            print(
                f"[HKTV] main/search HTTP {response.status_code} (page {page_idx}) "
                f"{search_term!r}",
                flush=True,
            )
            break

        codes = hp._PRODUCT_RE.findall(response.text)
        if not codes:
            break

        page_urls: list[str] = []
        for code in codes:
            store = code.split("_S_", 1)[0]
            url = f"{hp.HKTV_BASE}/hktv/en/main/s/{store}/p/{code}"
            if url not in seen_urls:
                seen_urls.add(url)
                page_urls.append(url)

        for url in page_urls:
            if not unlimited_details and detail_fetches >= detail_cap:
                return aggregated
            row_hp = hp.fetch_product(session, url)
            detail_fetches += 1
            row = _factcheck_row_from_hp(row_hp)
            if row and row.get("product_url"):
                aggregated.append(row)
            time.sleep(DETAIL_DELAY_SEC)

        time.sleep(LISTING_DELAY_SEC)

        if len(codes) < PAGE_SIZE:
            break

    return aggregated


def empty_search_results_frame() -> pd.DataFrame:
    return yfc.empty_search_results_frame()


def main() -> None:
    DATA_RESULT_DIR.mkdir(parents=True, exist_ok=True)

    keyword_items = yfc.load_keywords()
    search_items_by_term: dict[str, dict] = {}
    keyword_items_by_term: dict[str, list[dict]] = {}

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

    max_terms_raw = os.environ.get("HKTV_FACTCHECK_MAX_TERMS", "").strip()
    if max_terms_raw:
        try:
            cap = max(1, int(max_terms_raw))
            search_items = search_items[:cap]
            print(
                f"[HKTV] HKTV_FACTCHECK_MAX_TERMS={cap}: "
                f"processing {len(search_items)} deduped search term(s).",
                flush=True,
            )
        except ValueError:
            print(
                f"[HKTV] Ignoring invalid HKTV_FACTCHECK_MAX_TERMS={max_terms_raw!r}.",
                flush=True,
            )

    result_rows: list[dict] = []

    session = hp.make_session()

    try:
        if not search_items:
            print("[HKTV] No search terms after filtering; writing empty outputs.", flush=True)

        for index, item in enumerate(search_items, start=1):
            term = item["search_term"]
            print(
                f"[{index}/{len(search_items)}] Searching HKTVmall for {term!r}",
                flush=True,
            )
            products = scrape_hktvmall_search(session, term)
            print(f"  found {len(products)} products", flush=True)

            if item["source"] == "track1" and not products:
                kw_key = item["keyword"]
                fallback_terms = seed_dict.get(kw_key, [])
                if len(fallback_terms) > 1:
                    fallback_term = yfc.normalize_search_text(fallback_terms[1])
                    if fallback_term:
                        fb_products = scrape_hktvmall_search(session, fallback_term)
                        if fb_products:
                            products = fb_products
                            print(
                                f"  fallback {fallback_term!r} found {len(products)} products",
                                flush=True,
                            )

            dedupe_key = term.strip().lower()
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

            time.sleep(random.uniform(0.6, 1.4))
    finally:
        session.close()

    filtered_results = yfc.apply_product_filters(result_rows)
    search_results = (
        filtered_results if not filtered_results.empty else empty_search_results_frame()
    )

    try:
        search_results.to_csv(SEARCH_RESULTS_FILE, index=False, encoding="utf-8-sig")
        mismatch_report = yfc.build_mismatch_report(
            keyword_items, filtered_results.to_dict("records")
        )
        mismatch_report.to_csv(MISMATCH_REPORT_FILE, index=False, encoding="utf-8-sig")
    except OSError as exc:
        print(f"[HKTV] Failed to write CSV outputs: {exc}", flush=True)
        raise

    print(f"Wrote {SEARCH_RESULTS_FILE}", flush=True)
    print(f"Wrote {MISMATCH_REPORT_FILE}", flush=True)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(
            encoding="utf-8",
            errors="replace",
            line_buffering=True,
        )
    except (AttributeError, OSError, ValueError, TypeError):
        try:
            sys.stdout.reconfigure(line_buffering=True)
        except (AttributeError, OSError):
            pass
    main()
