import os
import shutil
from pathlib import Path


ROOT = Path.cwd()

DO_NOT_MOVE = {".env", "requirements.txt", "README.md", "organize_folder.py"}

ACTIVE_SCRIPTS = {
    "filter_instagram.py",
    "track2_unmet_needs.py",
    "clean_unmet_needs.py",
    "supply_matching.py",
}

ARCHIVE_MARKERS = ("old", "v1", "v2", "v3", "backup", "draft", "temp", "copy", "bak")

FOLDERS = {
    "scripts_active": ROOT / "scripts" / "active",
    "scripts_archive": ROOT / "scripts" / "archive",
    "data_demand": ROOT / "data" / "demand",
    "data_supply": ROOT / "data" / "supply",
    "data_output": ROOT / "data" / "output",
    "data_reference": ROOT / "data" / "reference",
    "other": ROOT / "other",
}


def has_marker(name, markers):
    lowered = name.lower()
    return any(marker in lowered for marker in markers)


def is_pytest_file(name):
    lowered = name.lower()
    return lowered.startswith("test_") and lowered.endswith(".py")


def is_result_csv(name):
    lowered = name.lower()
    result_markers = (
        "output",
        "result",
        "processed",
        "clean",
        "merged",
        "cluster",
        "report",
        "summary",
        "final",
    )
    return lowered.endswith(".csv") and has_marker(lowered, result_markers)


def classify_file(path):
    name = path.name
    lowered = name.lower()

    if lowered.endswith(".py"):
        if name in ACTIVE_SCRIPTS:
            return FOLDERS["scripts_active"]
        if has_marker(lowered, ARCHIVE_MARKERS):
            return FOLDERS["scripts_archive"]
        if "test" in lowered and not is_pytest_file(lowered):
            return FOLDERS["scripts_archive"]
        return FOLDERS["scripts_active"]

    if lowered.endswith(".csv"):
        if (
            lowered.startswith("reddit_")
            or lowered.startswith("lihkg_")
            or lowered.startswith("youtube_")
            or lowered.startswith("babykingdom")
            or lowered in {"instagram_posts_raw.csv", "instagram_comments_raw.csv", "instagram_kept.csv"}
        ):
            return FOLDERS["data_demand"]

        if lowered == "yestyle_products.csv" or lowered.startswith("hktvmall"):
            return FOLDERS["data_supply"]

        if (
            lowered == "seed_demand.csv"
            or lowered == "supply_gap.csv"
            or lowered.startswith("unmet_needs")
            or lowered.startswith("clean_needs")
            or lowered == "instagram_removed.csv"
            or lowered.startswith("filter_report")
            or is_result_csv(lowered)
        ):
            return FOLDERS["data_output"]

        if "trends" in lowered or "pytrends" in lowered:
            return FOLDERS["data_reference"]

        return FOLDERS["other"]

    if lowered.endswith(".xlsx") or lowered.endswith(".json"):
        return FOLDERS["data_reference"]

    return FOLDERS["other"]


def unique_destination(destination):
    if not destination.exists():
        return destination

    stem = destination.stem
    suffix = destination.suffix
    candidate = destination.with_name(f"{stem}_dup{suffix}")
    counter = 2

    while candidate.exists():
        candidate = destination.with_name(f"{stem}_dup{counter}{suffix}")
        counter += 1

    return candidate


def create_folder(path, created_folders):
    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)
        created_folders.add(path)


def print_tree(root):
    print("\nResulting folder tree:")
    for current_root, dirs, files in os.walk(root):
        dirs.sort()
        files.sort()

        current_path = Path(current_root)
        depth = len(current_path.relative_to(root).parts)
        indent = "  " * depth
        print(f"{indent}{current_path.name}/")

        file_indent = "  " * (depth + 1)
        for file_name in files:
            print(f"{file_indent}{file_name}")


def main():
    moved_count = 0
    created_folders = set()

    for path in sorted(ROOT.iterdir(), key=lambda item: item.name.lower()):
        if not path.is_file():
            continue

        if path.name in DO_NOT_MOVE:
            continue

        destination_folder = classify_file(path)
        create_folder(destination_folder, created_folders)

        destination = unique_destination(destination_folder / path.name)
        original_path = path.resolve()
        new_path = destination.resolve()

        shutil.move(str(path), str(destination))
        moved_count += 1
        print(f"MOVED: {original_path} \u2192 {new_path}")

    print("\nSummary:")
    print(f"total files moved: {moved_count}")
    print(f"folders created: {len(created_folders)}")

    print_tree(ROOT)


if __name__ == "__main__":
    main()
