from __future__ import annotations

import random
import time
from pathlib import Path

import pandas as pd
from pytrends import exceptions as pytrends_exceptions
from pytrends.request import TrendReq


ROOT_DIR = Path(__file__).resolve().parents[2]
OUTPUT_FILE = ROOT_DIR / "data result" / "google_trends_chinese.csv"
TIMEFRAME = "today 12-m"
GEO = "HK"
SLEEP_BETWEEN_REQUESTS_SECONDS = 8
MAX_RETRIES = 5
RETRY_BASE_SLEEP_SECONDS = 2
MAX_ROUNDS = 4
ROUND_COOLDOWN_SECONDS = 60
REQUEST_TIMEOUT = (10, 25)

SEARCH_PAIRS = [
    ("salicylic_acid", "水楊酸"),
    ("hyperpigmentation", "色斑"),
    ("hyperpigmentation", "暗沉"),
    ("scar", "痘印"),
    ("hormonal_skin", "荷爾蒙肌膚"),
]


class GoogleTrendsRateLimitError(RuntimeError):
    """Raised when Google Trends returns rate-limit responses."""


def _is_rate_limited(exc: Exception) -> bool:
    message = str(exc).lower()
    return "429" in message or "too many" in message


def save_output(all_frames) -> None:
    if not all_frames:
        output = pd.DataFrame(columns=["gap_keyword", "keyword", "date", "interest_score", "language"])
    else:
        output = pd.concat(all_frames, ignore_index=True)
        output["date"] = pd.to_datetime(output["date"]).dt.date
        output = output[["gap_keyword", "keyword", "date", "interest_score", "language"]]
        output = output.sort_values(["gap_keyword", "keyword", "date"]).reset_index(drop=True)
    output.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")


def fetch_interest_over_time_with_retry(pytrends: TrendReq, keyword: str) -> pd.DataFrame:
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            pytrends.build_payload(kw_list=[keyword], timeframe=TIMEFRAME, geo=GEO)
            df = pytrends.interest_over_time()
            if "isPartial" in df.columns:
                df = df[df["isPartial"] == False].copy()
            if df.empty or keyword not in df.columns:
                return pd.DataFrame(columns=["keyword", "date", "interest_score"])
            result = df[[keyword]].reset_index().rename(columns={keyword: "interest_score"})
            result["keyword"] = keyword
            return result[["keyword", "date", "interest_score"]]
        except Exception as exc:
            if _is_rate_limited(exc) or isinstance(exc, pytrends_exceptions.TooManyRequestsError):
                if attempt == MAX_RETRIES:
                    raise GoogleTrendsRateLimitError(f"Rate limited for '{keyword}'") from exc
                sleep_seconds = RETRY_BASE_SLEEP_SECONDS * attempt
                print(f"[WARN] 429 for '{keyword}'. Retry {attempt}/{MAX_RETRIES} in {sleep_seconds}s...")
                time.sleep(sleep_seconds)
                continue

            if attempt == MAX_RETRIES:
                short_error = str(exc).splitlines()[0][:220]
                print(f"[ERROR] Failed for '{keyword}' after {MAX_RETRIES} attempts: {short_error}")
                raise
            sleep_seconds = RETRY_BASE_SLEEP_SECONDS * attempt
            print(f"[WARN] Attempt {attempt}/{MAX_RETRIES} failed for '{keyword}'. Retrying in {sleep_seconds}s...")
            time.sleep(sleep_seconds)

    return pd.DataFrame(columns=["keyword", "date", "interest_score"])


def run() -> None:
    pytrends = TrendReq(
        hl="zh-HK",
        tz=480,
        timeout=REQUEST_TIMEOUT,
        retries=0,
        backoff_factor=0.2,
    )
    all_frames = []
    pending_pairs = list(SEARCH_PAIRS)

    for round_num in range(1, MAX_ROUNDS + 1):
        if not pending_pairs:
            break

        print(f"[INFO] Round {round_num}/{MAX_ROUNDS} | Pending: {len(pending_pairs)}")
        next_round_pairs = []

        for idx, (gap_keyword, keyword) in enumerate(pending_pairs):
            try:
                frame = fetch_interest_over_time_with_retry(pytrends, keyword)
                if not frame.empty:
                    frame["gap_keyword"] = gap_keyword
                    frame["language"] = "zh"
                    all_frames.append(frame)
                    save_output(all_frames)
            except GoogleTrendsRateLimitError:
                print(f"[WARN] Rate limited for '{keyword}' in round {round_num}. Deferring.")
                next_round_pairs.append((gap_keyword, keyword))
            except Exception as exc:
                print(f"[WARN] Failed to fetch '{keyword}': {exc}")

            if idx < len(pending_pairs) - 1:
                sleep_seconds = random.uniform(
                    SLEEP_BETWEEN_REQUESTS_SECONDS,
                    SLEEP_BETWEEN_REQUESTS_SECONDS + 10,
                )
                time.sleep(sleep_seconds)

        pending_pairs = next_round_pairs
        if pending_pairs and round_num < MAX_ROUNDS:
            print(f"[INFO] Cooling down {ROUND_COOLDOWN_SECONDS}s before next round...")
            time.sleep(ROUND_COOLDOWN_SECONDS)

    save_output(all_frames)
    row_count = 0 if not all_frames else sum(len(f) for f in all_frames)
    print(f"[DONE] Saved {row_count} rows to: {OUTPUT_FILE}")


if __name__ == "__main__":
    run()
