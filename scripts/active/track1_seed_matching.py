import re
from pathlib import Path

import pandas as pd


ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data result"
CLEAN_DEMAND_DIR = DATA_DIR / "clean" / "demand"
LEGACY_DEMAND_DIR = DATA_DIR / "demand data source"
OUTPUT_DIR = DATA_DIR

SOURCE_ORDER = ["babykingdom", "lihkg", "reddit", "youtube", "instagram"]

SOURCE_CONFIGS = [
    {
        "source": "babykingdom",
        "filename": "babykingdom_kept.csv",
        "text_columns": ["thread_title", "post_content"],
    },
    {
        "source": "lihkg",
        "filename": "lihkg_kept.csv",
        "text_columns": ["thread_title", "reply_text"],
    },
    {
        "source": "reddit",
        "filename": "reddit_kept.csv",
        "text_columns": ["text"],
    },
    {
        "source": "youtube",
        "filename": "youtube_kept.csv",
        "text_columns": ["comment_text"],
    },
]

seed_dict = {
    # Ingredients - Hydration
    "hyaluronic_acid": ["hyaluronic acid", "hyaluronic", "HA serum", "玻尿酸", "透明質酸"],
    "glycerin": ["glycerin", "glycerol", "甘油"],
    "ceramide": ["ceramide", "ceramides", "神經醯胺", "賽洛美"],
    "squalane": ["squalane", "角鯊烷"],
    "niacinamide": ["niacinamide", "nicotinamide", "vitamin b3", "菸鹼醯胺", "煙酰胺", "維B3"],
    # Ingredients - Brightening
    "vitamin_c": ["vitamin c", "ascorbic acid", "vit c", "vitc", "l-ascorbic", "維他命C", "維C", "左旋C", "抗壞血酸"],
    "tranexamic_acid": ["tranexamic acid", "tranexamic", "TXA", "氨甲環酸", "傳明酸"],
    "kojic_acid": ["kojic acid", "曲酸"],
    "arbutin": ["arbutin", "alpha arbutin", "beta arbutin", "熊果素", "熊果苷"],
    "azelaic_acid": ["azelaic acid", "壬二酸"],
    # Ingredients - Anti-aging
    "retinol": ["retinol", "retinoid", "retin-a", "tretinoin", "retinal", "bakuchiol", "視黃醇", "A醇", "維A醇", "積雪草醇"],
    "peptide": ["peptide", "peptides", "matrixyl", "argireline", "胜肽", "多肽"],
    "collagen": ["collagen", "膠原蛋白", "膠原"],
    "coenzyme_q10": ["coq10", "coenzyme q10", "ubiquinone", "輔酶Q10"],
    # Ingredients - Acne/Exfoliation
    "salicylic_acid": ["salicylic acid", "BHA", "水楊酸"],
    "aha": ["aha", "glycolic acid", "lactic acid", "mandelic acid", "AHA", "果酸", "甘醇酸", "杏仁酸", "乳酸"],
    "benzoyl_peroxide": ["benzoyl peroxide", "BP", "BPO", "過氧化苯甲醯"],
    "centella": ["centella", "cica", "madecassoside", "centella asiatica", "積雪草", "雷公根", "CICA"],
    "tea_tree": ["tea tree", "melaleuca", "茶樹"],
    # Sunscreen
    "zinc_oxide": ["zinc oxide", "zno", "氧化鋅"],
    # Skin concerns
    "hyperpigmentation": [
        "hyperpigmentation",
        "dark spot",
        "melasma",
        "pigmentation",
        "uneven skin tone",
    ],
    "dryness": ["dry skin", "dryness", "dehydrated", "flaky", "tight skin", "乾燥", "乾皮", "缺水", "脫皮"],
    "scar": [
        "scar",
        "acne scar",
        "post-acne",
        "PIH",
        "PIE",
        "痘疤",
        "痘印",
        "痘坑",
        "凹凸洞",
        "色素沉澱後遺症",
    ],
    "hormonal_skin": [
        "hormonal skin",
        "hormonal acne",
        "hormonal breakout",
        "period skin",
        "荷爾蒙肌",
        "荷爾蒙暗瘡",
        "生理期皮膚",
        "生理期暗瘡",
        "激素肌膚",
        "月經皮膚",
    ],
    # Product characteristics
    "fragrance_free": ["fragrance free", "fragrance-free", "unscented", "no fragrance", "無香", "無香精", "無香料"],
    "reef_safe": ["reef safe", "reef-safe", "ocean friendly"],
    "non_comedogenic": ["non-comedogenic", "non comedogenic", "wont clog pores", "不堵塞毛孔", "不致粉刺"],
    "clean_beauty": ["clean beauty", "natural ingredients", "organic", "vegan", "cruelty free", "純素", "天然成分"],
    # Brands
    "cosrx": ["cosrx"],
    "laneige": ["laneige", "蘭芝"],
    "innisfree": ["innisfree"],
    "anua": ["anua"],
    "skin1004": ["skin1004"],
    "numbuzin": ["numbuzin"],
    "tatcha": ["tatcha"],
    "hada_labo": ["hada labo", "hadabo", "肌研"],
}


def resolve_input_path(filename):
    clean_path = CLEAN_DEMAND_DIR / filename
    if clean_path.exists():
        return clean_path
    data_path = DATA_DIR / filename
    if data_path.exists():
        return data_path
    return clean_path


def read_source_csv(path):
    return pd.read_csv(path, encoding="utf-8-sig", encoding_errors="replace")


def combine_text_columns(df, columns):
    available = [col for col in columns if col in df.columns]
    if not available:
        return pd.Series([""] * len(df), index=df.index)
    return df[available].fillna("").astype(str).agg(" ".join, axis=1)


def strip_carousell_boilerplate(text):
    text = "" if pd.isna(text) else str(text)
    text = re.sub(r"於[^中]{0,30}中找到最棒的交易！私訊購買！", "", text)
    text = text.replace("私訊購買", "")
    text = text.replace("找到最棒的交易", "")
    return text


def load_instagram():
    kept_path = CLEAN_DEMAND_DIR / "instagram_kept.csv"
    if not kept_path.exists():
        kept_path = LEGACY_DEMAND_DIR / "instagram_kept.csv"

    df = read_source_csv(kept_path)

    text_col = "text" if "text" in df.columns else df.columns[0]
    source_df = pd.DataFrame(
        {
            "source": "instagram",
            "combined_text": df[text_col].fillna("").astype(str),
        }
    )
    source_df = source_df[source_df["combined_text"].str.strip() != ""]
    return source_df


def load_consumer_text():
    frames = []

    for config in SOURCE_CONFIGS:
        source = config["source"]
        path = resolve_input_path(config["filename"])

        try:
            df = read_source_csv(path)
        except Exception as exc:
            print(f"Warning: failed to load {config['filename']}: {exc}")
            continue

        combined_text = combine_text_columns(df, config["text_columns"])
        if source == "reddit":
            combined_text = combined_text.str.replace(
                r'^\[POST\] .+? \|\| ', '', regex=True
            ).str.strip()
        if source == "carousell":
            combined_text = combined_text.apply(strip_carousell_boilerplate)

        source_df = pd.DataFrame(
            {
                "source": source,
                "combined_text": combined_text.fillna("").astype(str),
            }
        )
        source_df = source_df[source_df["combined_text"].str.strip() != ""]
        frames.append(source_df)

    try:
        frames.append(load_instagram())
    except Exception as exc:
        print(f"Warning: failed to load instagram: {exc}")

    if not frames:
        return pd.DataFrame(columns=["source", "combined_text"])

    return pd.concat(frames, ignore_index=True)


def contains_cjk(text):
    return any("\u4e00" <= char <= "\u9fff" for char in text)


def term_count(text, term):
    if not term:
        return 0
    if contains_cjk(term):
        return text.count(term)
    return text.lower().count(term.lower())


def count_seed_mentions(df):
    rows = []

    for ingredient, terms in seed_dict.items():
        row = {"ingredient": ingredient}
        total_count = 0

        for source in SOURCE_ORDER:
            source_texts = df.loc[df["source"] == source, "combined_text"]
            source_count = 0
            for text in source_texts:
                source_count += sum(term_count(text, term) for term in terms)
            row[f"{source}_count"] = source_count
            total_count += source_count

        row["total_count"] = total_count
        rows.append(row)

    output_columns = [
        "ingredient",
        "total_count",
        "babykingdom_count",
        "lihkg_count",
        "reddit_count",
        "youtube_count",
        "instagram_count",
    ]
    result = pd.DataFrame(rows)
    result = result[output_columns].sort_values("total_count", ascending=False)
    return result


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    df = load_consumer_text()
    result = count_seed_mentions(df)
    output_path = OUTPUT_DIR / "track1_seed_demand.csv"
    result.to_csv(output_path, index=False, encoding="utf-8-sig")

    print("Top 20 seed demand terms:")
    for _, row in result.head(20).iterrows():
        print(f"{row['ingredient']}: {row['total_count']}")
    print(f"Saved to: {output_path}")


if __name__ == "__main__":
    main()
