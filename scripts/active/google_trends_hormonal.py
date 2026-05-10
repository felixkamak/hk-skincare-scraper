"""
Google Trends HK scraper for hormonal skincare terms.

Fetches interest-over-time data for the last 12 months in Hong Kong,
querying each keyword individually to avoid cross-keyword normalization.
Outputs one CSV with columns:
    keyword, date, interest_score
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import List

import pandas as pd
from pytrends.request import TrendReq


OUTPUT_FILE = Path(
    r"C:\Users\admin\Desktop\Business Analyst\E-com Scraper\data result\google_trends_hormonal.csv"
)
TIMEFRAME = "today 12-m"
GEO = "HK"
KEYWORDS = [
    "hormonal acne",
    "hormonal skin",
    "hormonal breakout",
    "hormonal skincare",
]
SLEEP_BETWEEN_REQUESTS_SECONDS = 60
MAX_RETRIES = 4
RETRY_BASE_SLEEP_SECONDS = 20
MAX_ROUNDS = 3
ROUND_COOLDOWN_SECONDS = 120


class GoogleTrendsRateLimitError(RuntimeError):
    """Raised when Google Trends responds with rate limiting."""


def _is_rate_limited(exc: Exception) -> bool:
    message = str(exc).lower()
    return "429" in message or "too many requests" in message


def fetch_interest_over_time(pytrends: TrendReq, keyword: str) -> pd.DataFrame:
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            pytrends.build_payload(
                kw_list=[keyword],
                timeframe=TIMEFRAME,
                geo=GEO,
            )
            df = pytrends.interest_over_time()

            if df.empty or keyword not in df.columns:
                raise ValueError(f"No trend data returned for keyword: {keyword}")

            result = df[[keyword]].reset_index().rename(columns={keyword: "interest_score"})
            result["keyword"] = keyword
            return result[["keyword", "date", "interest_score"]]

        except Exception as exc:
            if _is_rate_limited(exc):
                if attempt == MAX_RETRIES:
                    raise GoogleTrendsRateLimitError(
                        f"Rate limited after {MAX_RETRIES} retries for '{keyword}'"
                    ) from exc
                retry_sleep = RETRY_BASE_SLEEP_SECONDS * attempt
                print(
                    f"[WARN] Rate limited for '{keyword}' on attempt {attempt}/{MAX_RETRIES}. "
                    f"Retrying in {retry_sleep}s..."
                )
                time.sleep(retry_sleep)
                continue

            if attempt == MAX_RETRIES:
                raise
            retry_sleep = 5 * attempt
            print(
                f"[WARN] Transient error for '{keyword}' on attempt {attempt}/{MAX_RETRIES}. "
                f"Retrying in {retry_sleep}s..."
            )
            time.sleep(retry_sleep)

    raise RuntimeError(f"Unexpected retry exit for keyword: {keyword}")


def run() -> None:
    pytrends = TrendReq(
        hl="en-US",
        tz=480,  # UTC+8 (Hong Kong)
    )

    all_frames: List[pd.DataFrame] = []
    pending_keywords = list(KEYWORDS)

    for round_num in range(1, MAX_ROUNDS + 1):
        if not pending_keywords:
            break

        print(
            f"[INFO] Round {round_num}/{MAX_ROUNDS} | "
            f"Pending keywords: {len(pending_keywords)}"
        )
        next_round_keywords: List[str] = []

        for idx, keyword in enumerate(pending_keywords):
            print(f"[INFO] Fetching ({idx + 1}/{len(pending_keywords)}): {keyword}")
            try:
                frame = fetch_interest_over_time(pytrends, keyword)
                all_frames.append(frame)
            except GoogleTrendsRateLimitError:
                print(f"[WARN] Deferring '{keyword}' to next round due to 429 rate limit.")
                next_round_keywords.append(keyword)
            except Exception as exc:
                print(f"[ERROR] Skipping '{keyword}' after repeated failure: {exc}")

            if idx < len(pending_keywords) - 1:
                print(
                    f"[INFO] Sleeping {SLEEP_BETWEEN_REQUESTS_SECONDS}s before next request..."
                )
                time.sleep(SLEEP_BETWEEN_REQUESTS_SECONDS)

        pending_keywords = next_round_keywords
        if pending_keywords and round_num < MAX_ROUNDS:
            print(
                f"[INFO] Cooling down {ROUND_COOLDOWN_SECONDS}s before next round for "
                f"{len(pending_keywords)} keyword(s)."
            )
            time.sleep(ROUND_COOLDOWN_SECONDS)

    if pending_keywords:
        print(
            "[WARN] Some keywords still failed due to repeated rate limits: "
            + ", ".join(pending_keywords)
        )

    if not all_frames:
        raise RuntimeError("No data collected for any keyword. CSV not generated.")

    final_df = pd.concat(all_frames, ignore_index=True)
    final_df["date"] = pd.to_datetime(final_df["date"]).dt.date
    final_df = final_df.sort_values(["keyword", "date"]).reset_index(drop=True)
    final_df.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")
    print(f"[DONE] Saved {len(final_df)} rows to: {OUTPUT_FILE}")


if __name__ == "__main__":
    run()
