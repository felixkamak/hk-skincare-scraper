"""
Source 2: Reddit scraper using Reddit public JSON API (no PRAW).

Scrapes search results for skincare content from:
    - r/AsianBeauty
    - r/HongKong

Output CSV columns:
    source, date, text, url
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd
import requests
from requests import Response


BASE_URL = "https://www.reddit.com"
SEARCH_QUERIES = [
    "skincare",
    "moisturizer",
    "serum",
    "sunscreen",
    "toner",
    "skin routine",
    "Korean skincare",
    "Japanese skincare",
    "holy grail",
]
SUBREDDITS = ["AsianBeauty", "SkincareAddiction"]
OUTPUT_FILE = Path("reddit_hk_skincare_posts_comments.csv")
OUTPUT_COLUMNS = ["source", "date", "text", "url"]

# Pagination + limits
PAGE_LIMIT = 100
MAX_PAGES_PER_SUBREDDIT = 10

# Rate-limit + retry controls
MAX_RETRIES = 5
BASE_BACKOFF_SECONDS = 2
MIN_REQUEST_GAP_SECONDS = 1.2


def to_iso_utc(timestamp: float) -> str:
    """Convert unix timestamp to UTC ISO format string."""
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def clean_text(text: str) -> str:
    """Normalize text for CSV output."""
    return " ".join((text or "").split()).strip()


class RedditJsonClient:
    """Small client wrapper for public Reddit JSON API with backoff."""

    def __init__(self) -> None:
        self.session = requests.Session()
        # Custom UA is important; default UA is commonly blocked.
        self.session.headers.update(
            {
                "User-Agent": "HKSkincareGapAnalysis/1.0 (public-json-scraper)",
                "Accept": "application/json",
            }
        )
        self._last_request_ts = 0.0

    def _respect_min_gap(self) -> None:
        elapsed = time.time() - self._last_request_ts
        wait_seconds = MIN_REQUEST_GAP_SECONDS - elapsed
        if wait_seconds > 0:
            time.sleep(wait_seconds)

    def _request_with_retry(self, path: str, params: Dict[str, str]) -> dict:
        url = f"{BASE_URL}{path}"
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                self._respect_min_gap()
                response = self.session.get(url, params=params, timeout=(10, 30))
                self._last_request_ts = time.time()
                self._handle_response_errors(response, attempt)
                return response.json()
            except Exception as exc:
                if attempt == MAX_RETRIES:
                    print(f"[ERROR] Request failed after {MAX_RETRIES} attempts: {url} | {exc}")
                    raise
                sleep_seconds = BASE_BACKOFF_SECONDS * attempt
                print(
                    f"[WARN] Request failed (attempt {attempt}/{MAX_RETRIES}) for {url}: {exc}. "
                    f"Retrying in {sleep_seconds}s..."
                )
                time.sleep(sleep_seconds)
        raise RuntimeError("Unexpected retry loop exit.")

    def _handle_response_errors(self, response: Response, attempt: int) -> None:
        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After")
            if retry_after and retry_after.isdigit():
                sleep_seconds = int(retry_after)
            else:
                sleep_seconds = BASE_BACKOFF_SECONDS * attempt + 2
            print(f"[WARN] Rate limited (429). Sleeping for {sleep_seconds}s...")
            time.sleep(sleep_seconds)
            raise RuntimeError("Rate limited by Reddit API")

        if response.status_code >= 500:
            raise RuntimeError(f"Reddit server error: {response.status_code}")
        if response.status_code >= 400:
            raise RuntimeError(f"Reddit client error: {response.status_code} {response.text[:200]}")

    def fetch_search_page(self, subreddit: str, query: str, after: Optional[str]) -> dict:
        params = {
            "q": query,
            "limit": str(PAGE_LIMIT),
            "sort": "new",
            "restrict_sr": "1",
            "raw_json": "1",
            "t": "year",
        }
        if after:
            params["after"] = after
        return self._request_with_retry(f"/r/{subreddit}/search.json", params)


def parse_post(post_data: dict, subreddit: str) -> dict:
    title = clean_text(post_data.get("title", ""))
    selftext = clean_text(post_data.get("selftext", ""))
    text = f"[POST] {title}" if not selftext else f"[POST] {title} || {selftext}"
    permalink = post_data.get("permalink", "")
    url = f"{BASE_URL}{permalink}" if permalink else post_data.get("url", "")

    return {
        "source": f"reddit_r/{subreddit}",
        "date": to_iso_utc(float(post_data.get("created_utc", 0))),
        "text": text,
        "url": url,
    }


def scrape_subreddit(client: RedditJsonClient, subreddit: str) -> List[dict]:
    print(f"[INFO] Scraping r/{subreddit} using public JSON API...")
    rows: List[dict] = []

    for query in SEARCH_QUERIES:
        print(f"[INFO] Searching r/{subreddit} for query: {query}")
        after: Optional[str] = None

        for page in range(1, MAX_PAGES_PER_SUBREDDIT + 1):
            try:
                payload = client.fetch_search_page(
                    subreddit=subreddit,
                    query=query,
                    after=after,
                )
            except Exception as exc:
                print(
                    f"[ERROR] Stopping query '{query}' in r/{subreddit} at page {page} "
                    f"due to repeated errors: {exc}"
                )
                break

            data = payload.get("data", {})
            children = data.get("children", [])
            if not children:
                print(f"[INFO] No more results for query '{query}' in r/{subreddit} at page {page}.")
                break

            for item in children:
                post_data = item.get("data", {})
                try:
                    rows.append(parse_post(post_data, subreddit))
                except Exception as exc:
                    print(f"[WARN] Skipping one post due to parse error: {exc}")

            after = data.get("after")
            print(
                f"[INFO] r/{subreddit} query '{query}' page {page}: "
                f"collected {len(children)} posts."
            )
            if not after:
                print(f"[INFO] Reached end of pagination for query '{query}' in r/{subreddit}.")
                break

    return rows


def save_rows(rows: List[dict]) -> Path:
    if not rows:
        raise RuntimeError("No Reddit records collected. CSV not generated.")

    df = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
    df["date"] = pd.to_datetime(df["date"], errors="coerce", utc=True)
    df = df.dropna(subset=["date", "text", "url"]).copy()
    df["date"] = df["date"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    df = df.drop_duplicates(subset=["url"]).sort_values(["source", "date"])
    try:
        df.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")
        return OUTPUT_FILE.resolve()
    except PermissionError:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        fallback_file = OUTPUT_FILE.with_name(
            f"{OUTPUT_FILE.stem}_{timestamp}{OUTPUT_FILE.suffix}"
        )
        df.to_csv(fallback_file, index=False, encoding="utf-8-sig")
        print(
            f"[WARN] Could not write to '{OUTPUT_FILE.name}' because it is in use. "
            f"Saved to fallback file instead: {fallback_file.name}"
        )
        return fallback_file.resolve()


def run() -> None:
    client = RedditJsonClient()
    all_rows: List[dict] = []

    for subreddit in SUBREDDITS:
        subreddit_rows = scrape_subreddit(client, subreddit)
        all_rows.extend(subreddit_rows)
        print(f"[INFO] Collected {len(subreddit_rows)} rows from r/{subreddit}.")

    saved_path = save_rows(all_rows)
    print(f"[DONE] Saved {len(all_rows)} raw rows to: {saved_path}")


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        print(f"[FATAL] Script failed: {exc}")
        raise
