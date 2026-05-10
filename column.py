from pathlib import Path

import pandas as pd


ROOT_DIR = Path(__file__).resolve().parent
CANDIDATE_PATHS = [
    ROOT_DIR / "track2_unmet_needs_v3.csv",
    ROOT_DIR / "data result" / "track2_unmet_needs_v3.csv",
]


def main() -> None:
    csv_path = next((path for path in CANDIDATE_PATHS if path.exists()), None)
    if csv_path is None:
        raise FileNotFoundError(
            "Cannot find track2_unmet_needs_v3.csv in expected locations:\n"
            f"- {CANDIDATE_PATHS[0]}\n"
            f"- {CANDIDATE_PATHS[1]}"
        )

    df = pd.read_csv(csv_path, encoding="utf-8-sig")

    available_text_cols = [col for col in ("need", "keyword") if col in df.columns]
    if not available_text_cols:
        raise ValueError("Input CSV must contain at least one of: 'need', 'keyword'.")
    source_col = None
    for candidate in ("source", "sources"):
        if candidate in df.columns:
            source_col = candidate
            break
    if source_col is None:
        raise ValueError("Input CSV is missing required column: 'source' or 'sources'.")

    mask = pd.Series(False, index=df.index)
    for col in available_text_cols:
        mask = mask | df[col].fillna("").astype(str).str.contains("hormonal", case=False, na=False)

    filtered = df.loc[mask].copy()

    source_values = (
        filtered[source_col]
        .fillna("unknown")
        .astype(str)
        .str.split(",")
        .explode()
        .str.strip()
        .replace("", "unknown")
    )

    result = (
        source_values.value_counts()
        .rename_axis("source")
        .reset_index(name="count")
        .sort_values(["count", "source"], ascending=[False, True])
        .reset_index(drop=True)
    )

    print(result.to_string(index=False))


if __name__ == "__main__":
    main()