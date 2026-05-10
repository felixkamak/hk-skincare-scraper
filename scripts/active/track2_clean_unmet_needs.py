import sys
from collections import Counter
from pathlib import Path

import pandas as pd
from sklearn.metrics.pairwise import cosine_similarity
from sklearn.feature_extraction.text import TfidfVectorizer


NOISE_KEYWORDS = [
    "laser",
    "clinic",
    "salon",
    "injection",
    "botox",
    "filler",
    "foundation",
    "setting spray",
    "long-lasting makeup",
    "oil-free makeup",
    "supplement",
    "whitening supplement",
    "collagen drink",
    "hair removal",
    "full-body",
    "body wash",
    "body whitening",
    "routine_order",
    "medical consultation",
    "clinical grade",
    "beauty device",
    "LED mask",
    "double chin",
    "glow primer",
    "spf primer",
    "lightweight foundation",
    "lightweight concealer",
    "product reviews and feedback",
    "amazon",
    "waiting area",
    "perfume shopping",
    "comfortable",
]

SKINCARE_WHITELIST = [
    "serum", "cream", "moistur", "cleanser", "toner", "sunscreen", "spf",
    "mask", "essence", "treatment", "exfoliat", "brightening", "brightening",
    "acne", "pore", "oil", "hydrat", "anti-aging", "retinol", "retinoid",
    "vitamin", "niacinamide", "ceramide", "acid", "scar", "pigment",
    "skin", "skincare", "rosacea", "eczema", "barrier", "eye cream",
    "lip", "ingredient", "formulation", "texture", "sensitivity", "concern",
    "spf", "sunblock", "uv", "whitening", "glow", "radiance", "firming",
    "collagen", "peptide", "centella", "blackhead", "pimple", "blemish",
    "sebum", "wrinkle", "fine line", "dark spot", "cleansing", "lotion",
    "gel", "mist", "spray", "patch", "ampoule", "booster", "primer spf",
    "精華", "護膚",
]

EXPLICIT_DROP_LIST = [
    "body moisturizer",
    "affordable eczema-friendly shampoo",
    "easier to use hair growth serum packaging",
    "skincare for teeth whitening",
    "effective cellulite treatment products",
    "location of skincare stores",
    "consistent ingredient listing",
    "hygienic product formulation",
]

INPUT_FILE = "track2_unmet_needs_v3.csv"
OUTPUT_FILE = "track2_clean_needs.csv"
DATA_RESULT_DIR = Path(__file__).resolve().parents[2] / "data result"
MODEL_NAME = "paraphrase-multilingual-MiniLM-L12-v2"
SIMILARITY_THRESHOLD = 0.65


def load_sentence_transformer():
    try:
        from sentence_transformers import SentenceTransformer
    except Exception as exc:
        print(
            "Warning: could not load sentence-transformers, so the script will use "
            "a local TF-IDF fallback for near-duplicate matching.\n\n"
            "For the requested multilingual sentence embedding model, fix your "
            "PyTorch/transformers install with:\n"
            "python -m pip install --upgrade --force-reinstall torch torchvision "
            "sentence-transformers transformers scikit-learn pandas\n\n"
            f"Original sentence-transformers error: {type(exc).__name__}: {exc}\n"
        )
        return None

    return SentenceTransformer(MODEL_NAME)


def encode_needs(needs):
    model = load_sentence_transformer()
    if model is not None:
        return model.encode(needs, normalize_embeddings=True, show_progress_bar=True), "sentence-transformers"

    vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), lowercase=True)
    return vectorizer.fit_transform(needs), "tfidf-fallback"


def split_values(value):
    if pd.isna(value):
        return set()

    text = str(value).strip()
    if not text:
        return set()

    parts = []
    for chunk in text.replace("|", ",").replace(";", ",").split(","):
        item = chunk.strip()
        if item:
            parts.append(item)

    return set(parts)


def most_common_category(values):
    clean_values = [str(value).strip() for value in values if not pd.isna(value) and str(value).strip()]
    if not clean_values:
        return ""

    return Counter(clean_values).most_common(1)[0][0]


def main():
    input_path = DATA_RESULT_DIR / INPUT_FILE
    output_path = DATA_RESULT_DIR / OUTPUT_FILE

    if not input_path.exists():
        print(f"Input file not found: {input_path}")
        sys.exit(1)

    df = pd.read_csv(input_path)
    original_rows = len(df)

    required_columns = {
        "need",
        "category",
        "frequency",
        "confidence",
        "sample_quote",
        "sources",
        "languages",
    }
    missing_columns = required_columns - set(df.columns)
    if missing_columns:
        print(f"Missing required columns: {', '.join(sorted(missing_columns))}")
        sys.exit(1)

    df["need"] = df["need"].fillna("").astype(str).str.strip()
    df["frequency"] = pd.to_numeric(df["frequency"], errors="coerce").fillna(0).astype(int)

    noise_pattern = "|".join(NOISE_KEYWORDS)
    filtered_df = df[~df["need"].str.contains(noise_pattern, case=False, na=False, regex=True)].copy()
    filtered_df = filtered_df[filtered_df["need"] != ""].copy()
    after_noise_filter = len(filtered_df)

    # Drop low-confidence singletons (noise from LLM)
    filtered_df = filtered_df[
        ~((filtered_df["confidence"] == "low") & (filtered_df["frequency"] == 1))
    ].copy()

    # Drop invalid category
    filtered_df = filtered_df[filtered_df["category"] != "routine_order"].copy()

    after_quality_filter = len(filtered_df)

    if filtered_df.empty:
        output_df = pd.DataFrame(
            columns=[
                "representative_need",
                "category",
                "total_frequency",
                "member_count",
                "all_sources",
                "all_languages",
                "sample_quote",
                "member_needs",
            ]
        )
        output_df.to_csv(output_path, index=False, encoding="utf-8-sig")
        print(f"Original rows: {original_rows}")
        print(f"After noise filter: {after_noise_filter}")
        print("After merging: 0 clusters")
        print("Top 10 clusters by frequency:")
        print("(none)")
        return

    needs = filtered_df["need"].tolist()
    embeddings, embedding_method = encode_needs(needs)

    sorted_indices = sorted(
        range(len(filtered_df)),
        key=lambda index: (-int(filtered_df.iloc[index]["frequency"]), filtered_df.iloc[index]["need"]),
    )

    clusters = []
    assigned = set()

    for index in sorted_indices:
        if index in assigned:
            continue

        embedding = embeddings[index:index + 1]
        assigned_cluster = None

        for cluster in clusters:
            similarity = cosine_similarity(embedding, cluster["centroid"])[0][0]
            if similarity >= SIMILARITY_THRESHOLD:
                assigned_cluster = cluster
                break

        if assigned_cluster is None:
            assigned_cluster = {
                "representative_index": index,
                "centroid": embedding,
                "member_indices": [],
            }
            clusters.append(assigned_cluster)

        assigned_cluster["member_indices"].append(index)
        assigned.add(index)

    rows = []
    for cluster in clusters:
        member_indices = cluster["member_indices"]
        members = filtered_df.iloc[member_indices]
        representative = filtered_df.iloc[cluster["representative_index"]]

        all_sources = set()
        for value in members["sources"]:
            all_sources.update(split_values(value))

        all_languages = set()
        for value in members["languages"]:
            all_languages.update(split_values(value))

        rows.append(
            {
                "representative_need": representative["need"],
                "category": most_common_category(members["category"]),
                "total_frequency": int(members["frequency"].sum()),
                "member_count": len(members),
                "all_sources": ", ".join(sorted(all_sources)),
                "all_languages": ", ".join(sorted(all_languages)),
                "sample_quote": "" if pd.isna(representative["sample_quote"]) else representative["sample_quote"],
                "member_needs": " | ".join(members["need"].tolist()),
            }
        )

    output_df = pd.DataFrame(rows)
    # Post-clustering noise filter: drop clusters whose representative need is noisy
    post_noise_pattern = "|".join(NOISE_KEYWORDS)
    before_post_filter = len(output_df)
    output_df = output_df[
        ~output_df["representative_need"].str.contains(post_noise_pattern, case=False, na=False, regex=True)
    ].copy()
    after_noise_filter_post = len(output_df)

    # Post-clustering whitelist filter: keep only clusters that contain at least one skincare term
    whitelist_pattern = "|".join(SKINCARE_WHITELIST)
    output_df = output_df[
        output_df["representative_need"].str.contains(whitelist_pattern, case=False, na=False, regex=True)
    ].copy()
    after_post_filter = len(output_df)

    # Explicit drop list: hard-drop specific known noise needs
    output_df = output_df[
        ~output_df["representative_need"].str.lower().isin(
            [item.lower() for item in EXPLICIT_DROP_LIST]
        )
    ].copy()
    after_explicit_drop = len(output_df)
    output_df = output_df.sort_values(
        by=["total_frequency", "member_count", "representative_need"],
        ascending=[False, False, True],
    )
    output_df.to_csv(output_path, index=False, encoding="utf-8-sig")

    print(f"Original rows: {original_rows}")
    print(f"After noise filter: {after_noise_filter}")
    print(f"After quality filter (low-conf singletons + invalid category): {after_quality_filter}")
    print(f"After clustering: {before_post_filter} clusters")
    print(f"After post-cluster noise filter: {after_noise_filter_post} clusters")
    print(f"After whitelist filter: {after_post_filter} clusters")
    print(f"After explicit drop list: {after_explicit_drop} clusters")
    print(f"Embedding method: {embedding_method}")
    print("Top 10 clusters by frequency:")
    print(output_df[["representative_need", "total_frequency", "member_count"]].head(10).to_string(index=False))


if __name__ == "__main__":
    main()
