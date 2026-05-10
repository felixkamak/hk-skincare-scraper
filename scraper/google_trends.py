"""
Source 1: Google Trends HK scraper for skincare market analysis.

This script pulls interest-over-time data for the past 12 months in Hong Kong,
then saves a normalized CSV with columns:
    keyword, date, interest_score
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Iterable, List
import random
from datetime import datetime

try:
    import pandas as pd
except Exception as exc:
    raise RuntimeError(
        "Failed to import pandas. This is usually a numpy/pandas binary mismatch.\n"
        "Run:\n"
        "  python -m pip install --upgrade --force-reinstall -r requirements.txt"
    ) from exc

from pytrends.request import TrendReq


# ── CONFIG — only edit this section for each new analysis run ──────────────
GAP_REPORT_PATH = Path(r"C:\Users\admin\Desktop\Business Analyst\E-com Scraper\data result\gap_mismatch_report.csv")
OUTPUT_FILE = Path(r"C:\Users\admin\Desktop\Business Analyst\E-com Scraper\data result\google_trends_hk_gap_validation.csv")
TOP_N = 5               # number of top gap keywords to validate
MIN_DEMAND = 5          # skip keywords with demand_count below this
EXCLUDE_KEYWORDS = []   # e.g. ["spf", "salicylic_acid"] to skip noisy ones
TIMEFRAME = "today 12-m"
GEO = "HK"
# ─────────────────────────────────────────────────────────────────────────────


KEYWORD_PROXY = {
    "skincare for hormonal skin concerns": "hormonal acne",
    "benzoyl peroxide": "benzoyl peroxide",
    "skin brightening and evening out skin tone": "skin brightening",
    "targeted acne treatment for specific face zones": "spot treatment",
    "scar treatment products": "acne scar treatment",
    "retinoid products": "retinol skincare",
    "anti-redness mask": "redness relief skincare",
}

CHINESE_KEYWORD_MAP = {
    "salicylic acid": ["水楊酸"],
    "salicylic_acid": ["水楊酸"],
    "hyperpigmentation": ["暗沉", "色素沉澱"],
    "acne scar": ["痘印", "暗印"],
    "scar": ["痘印", "暗印"],
    "hormonal acne": ["荷爾蒙暗瘡"],
    "hormonal skin": ["荷爾蒙暗瘡"],
    "skincare for hormonal skin concerns": ["荷爾蒙暗瘡"],
    "skin1004": [],
    "tatcha": [],
    "benzoyl peroxide": [],
    "benzoyl_peroxide": [],
}


def load_gap_keywords() -> List[tuple]:
    df = pd.read_csv(GAP_REPORT_PATH)
    df = df[df["demand_count"] >= MIN_DEMAND]
    df = df[df["gap_type"] != "covered"]
    df = df[~df["keyword"].isin(EXCLUDE_KEYWORDS)]
    df = df.sort_values("mismatch_score", ascending=False)
    raw_keywords = df["keyword"].head(TOP_N).tolist()

    pairs = []
    seen_terms = set()

    for raw_kw in raw_keywords:
        clean_kw = raw_kw.replace("_", " ").strip()
        en_term = KEYWORD_PROXY.get(clean_kw, clean_kw)

        if en_term not in seen_terms:
            pairs.append((raw_kw, en_term))
            seen_terms.add(en_term)

        for cn_term in CHINESE_KEYWORD_MAP.get(raw_kw, []) + CHINESE_KEYWORD_MAP.get(en_term, []):
            if cn_term and cn_term not in seen_terms:
                pairs.append((raw_kw, cn_term))
                seen_terms.add(cn_term)

    print(f"[INFO] Loaded {len(pairs)} search pairs from {len(raw_keywords)} gap keywords")
    for gap_kw, term in pairs:
        print(f"  {gap_kw} -> '{term}'")
    return pairs

# Retry/rate-limit controls
MAX_RETRIES = 5
BASE_SLEEP_SECONDS = 2
REQUEST_TIMEOUT = (10, 25)  # (connect timeout, read timeout)
MAX_ROUNDS = 4
ROUND_COOLDOWN_SECONDS = 600


class GoogleTrendsRateLimitError(RuntimeError):
    """Raised when Google Trends returns HTTP 429 rate-limit responses."""


def _is_rate_limited(exc: Exception) -> bool:
    """
    Identify common rate-limit patterns from pytrends/requests stack.
    """
    message = str(exc).lower()
    return "429" in message or "too many" in message


def fetch_interest_over_time_with_retry(pytrends: TrendReq, keyword: str) -> pd.DataFrame:
    """
    Fetch interest-over-time data for one keyword with retry and backoff.

    Retries on transient failures (rate limits, network issues, API hiccups).
    """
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

            # Keep only relevant columns and normalize shape.
            result = df[[keyword]].reset_index().rename(
                columns={"date": "date", keyword: "interest_score"}
            )
            result["keyword"] = keyword
            return result[["keyword", "date", "interest_score"]]

        except Exception as exc:
            if _is_rate_limited(exc):
                raise GoogleTrendsRateLimitError(f"Rate limited for '{keyword}'") from exc

            if attempt == MAX_RETRIES:
                short_error = str(exc).splitlines()[0][:220]
                print(
                    f"[ERROR] Failed for '{keyword}' after {MAX_RETRIES} attempts: {short_error}"
                )
                raise

            sleep_seconds = BASE_SLEEP_SECONDS * attempt
            print(
                f"[WARN] Attempt {attempt}/{MAX_RETRIES} failed for '{keyword}'. "
                f"| Retrying in {sleep_seconds}s..."
            )
            time.sleep(sleep_seconds)

    raise RuntimeError(f"Unexpected retry exit for keyword: {keyword}")


def run(keywords: Iterable[tuple]) -> None:
    """
    Pull trends for all keywords, combine rows, and save as CSV.
    """
    # hl/tz config for stable locale/timezone behavior.
    pytrends = TrendReq(
        hl="en-US",
        tz=480,  # UTC+8 (Hong Kong)
        timeout=REQUEST_TIMEOUT,
        # Keep pytrends internal retries off to avoid urllib3 Retry API conflicts.
        # We already apply robust retry logic in our own wrapper function.
        retries=0,
        backoff_factor=0.2,
    )

    all_frames: List[pd.DataFrame] = []
    pending_pairs = list(keywords)

    # Retry in rounds: if rate-limited, back off globally and retry later.
    for round_num in range(1, MAX_ROUNDS + 1):
        if not pending_pairs:
            break

        print(
            f"[INFO] Round {round_num}/{MAX_ROUNDS} | "
            f"Pending keywords: {len(pending_pairs)}"
        )
        next_round_pairs = []

        for i, (gap_keyword, keyword) in enumerate(pending_pairs, start=1):
            print(f"[INFO] ({i}/{len(pending_pairs)}) Fetching keyword: {keyword}")
            try:
                frame = fetch_interest_over_time_with_retry(pytrends, keyword)
                frame["gap_keyword"] = gap_keyword
                all_frames.append(frame)
                # Add random jitter to reduce bot-like request cadence.
                time.sleep(random.uniform(15.0, 25.0))
            except GoogleTrendsRateLimitError:
                print(f"[WARN] Rate limited for '{keyword}'. Deferring to next round.")
                pytrends = TrendReq(
                    hl="en-US",
                    tz=480,  # UTC+8 (Hong Kong)
                    timeout=REQUEST_TIMEOUT,
                    retries=0,
                    backoff_factor=0.2,
                )
                next_round_pairs.append((gap_keyword, keyword))
                # If blocked, pause briefly before the next request.
                time.sleep(random.uniform(4.0, 8.0))
            except Exception:
                # Non-rate-limit failure: skip this keyword after retries.
                print(f"[ERROR] Skipping keyword due to repeated failure: {keyword}")

        pending_pairs = next_round_pairs
        if pending_pairs and round_num < MAX_ROUNDS:
            cooldown = ROUND_COOLDOWN_SECONDS * round_num
            print(
                f"[INFO] Cooling down for {cooldown}s before next round "
                f"for {len(pending_pairs)} keyword(s)."
            )
            time.sleep(cooldown)

    if pending_pairs:
        print(
            "[WARN] Some keywords could not be collected due to repeated rate limits: "
            + ", ".join(keyword for _, keyword in pending_pairs)
        )

    if not all_frames:
        raise RuntimeError("No data collected for any keyword. CSV not generated.")

    final_df = pd.concat(all_frames, ignore_index=True)
    final_df["date"] = pd.to_datetime(final_df["date"]).dt.date
    final_df = final_df[["gap_keyword", "keyword", "date", "interest_score"]]
    final_df = final_df.sort_values(["gap_keyword", "keyword", "date"]).reset_index(drop=True)
    try:
        final_df.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")
        saved_path = OUTPUT_FILE.resolve()
    except PermissionError:
        # If the default file is open (e.g., in Excel), save to a timestamped fallback.
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        fallback_file = OUTPUT_FILE.with_name(
            f"{OUTPUT_FILE.stem}_{timestamp}{OUTPUT_FILE.suffix}"
        )
        final_df.to_csv(fallback_file, index=False, encoding="utf-8-sig")
        saved_path = fallback_file.resolve()
        print(
            f"[WARN] Could not write to '{OUTPUT_FILE.name}' because it is in use. "
            f"Saved to fallback file instead: {fallback_file.name}"
        )

    print(f"[DONE] Saved {len(final_df)} rows to: {saved_path}")


if __name__ == "__main__":
    try:
        pairs = load_gap_keywords()
        run(pairs)
    except Exception as exc:
        print(f"[FATAL] Script failed: {exc}")
        raise
