import csv
import os
import sys
import time

from dotenv import load_dotenv
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

load_dotenv()

API_KEY = os.environ.get("YOUTUBE_API_KEY")

SEARCH_QUERIES = [
    "香港護膚推介 2024",
    "HK skincare routine 2024",
    "YesStyle skincare review",
    "香港美妝測評",
    "best skincare Hong Kong",
    "護膚品推介 香港",
]

MAX_VIDEOS_PER_QUERY = 8
MAX_TOTAL_VIDEOS = 60
MAX_COMMENTS_PER_VIDEO = 150

VIDEO_FIELDS = ["video_id", "title", "channel_name", "view_count", "published_at"]
COMMENT_FIELDS = ["video_id", "video_title", "comment_id", "author", "comment_text", "like_count", "published_at"]

OUTPUT_VIDEOS = os.path.join("data", "youtube_videos.csv")
OUTPUT_COMMENTS = os.path.join("data", "youtube_comments_raw.csv")


def build_service():
    return build("youtube", "v3", developerKey=API_KEY, cache_discovery=False)


def search_videos(service, query):
    """Return list of video dicts for a single query."""
    try:
        response = service.search().list(
            q=query,
            part="snippet",
            type="video",
            maxResults=MAX_VIDEOS_PER_QUERY,
            relevanceLanguage="zh",
            regionCode="HK",
            order="relevance",
        ).execute()
    except HttpError as e:
        print(f"  [WARN] Search failed for '{query}': {e}")
        return []

    video_ids = [item["id"]["videoId"] for item in response.get("items", [])]
    if not video_ids:
        return []

    # Fetch view counts and full metadata via videos endpoint
    try:
        stats_response = service.videos().list(
            part="snippet,statistics",
            id=",".join(video_ids),
        ).execute()
    except HttpError as e:
        print(f"  [WARN] Stats fetch failed for '{query}': {e}")
        return []

    videos = []
    for item in stats_response.get("items", []):
        snippet = item.get("snippet", {})
        stats = item.get("statistics", {})
        videos.append({
            "video_id": item["id"],
            "title": snippet.get("title", ""),
            "channel_name": snippet.get("channelTitle", ""),
            "view_count": stats.get("viewCount", ""),
            "published_at": snippet.get("publishedAt", ""),
        })
    return videos


def fetch_comments(service, video):
    """Return list of comment dicts for a video. Returns None on quota exceeded."""
    video_id = video["video_id"]
    video_title = video["title"]
    comments = []
    page_token = None

    while len(comments) < MAX_COMMENTS_PER_VIDEO:
        remaining = MAX_COMMENTS_PER_VIDEO - len(comments)
        fetch_count = min(100, remaining)

        try:
            kwargs = dict(
                part="snippet",
                videoId=video_id,
                order="relevance",
                textFormat="plainText",
                maxResults=fetch_count,
            )
            if page_token:
                kwargs["pageToken"] = page_token

            response = service.commentThreads().list(**kwargs).execute()

        except HttpError as e:
            reason = ""
            try:
                reason = e.error_details[0].get("reason", "")
            except Exception:
                pass

            if e.resp.status in (403, 404):
                if "quotaExceeded" in str(e) or reason == "quotaExceeded":
                    return None  # signal quota exceeded
                print(f"Comments disabled for: {video_title}")
                return comments

            print(f"  [WARN] Comment fetch error for '{video_title}': {e}")
            return comments

        for item in response.get("items", []):
            top = item["snippet"]["topLevelComment"]["snippet"]
            comments.append({
                "video_id": video_id,
                "video_title": video_title,
                "comment_id": item["id"],
                "author": top.get("authorDisplayName", ""),
                "comment_text": top.get("textDisplay", ""),
                "like_count": top.get("likeCount", 0),
                "published_at": top.get("publishedAt", ""),
            })

        page_token = response.get("nextPageToken")
        if not page_token:
            break

    return comments


def save_videos(videos):
    os.makedirs("data", exist_ok=True)
    with open(OUTPUT_VIDEOS, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=VIDEO_FIELDS)
        writer.writeheader()
        writer.writerows(videos)


def save_comments(comments):
    os.makedirs("data", exist_ok=True)
    with open(OUTPUT_COMMENTS, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=COMMENT_FIELDS)
        writer.writeheader()
        writer.writerows(comments)


def main():
    if not API_KEY:
        print("Error: YOUTUBE_API_KEY must be set in the .env file")
        sys.exit(1)

    os.makedirs("data", exist_ok=True)
    service = build_service()

    # ── Step 1: collect unique videos ────────────────────────────────────────
    print("[INFO] Searching for videos...")
    all_videos = []
    seen_ids = set()

    for query in SEARCH_QUERIES:
        if len(all_videos) >= MAX_TOTAL_VIDEOS:
            break
        print(f"  Query: {query}")
        results = search_videos(service, query)
        for video in results:
            if len(all_videos) >= MAX_TOTAL_VIDEOS:
                break
            if video["video_id"] not in seen_ids:
                seen_ids.add(video["video_id"])
                all_videos.append(video)

    print(f"[INFO] {len(all_videos)} unique videos found.")
    save_videos(all_videos)

    # ── Step 2: collect comments ──────────────────────────────────────────────
    print("\n[INFO] Collecting comments...")
    all_comments = []

    for i, video in enumerate(all_videos, 1):
        print(f"  [{i}/{len(all_videos)}] {video['title'][:60]}")
        result = fetch_comments(service, video)

        if result is None:
            save_comments(all_comments)
            print(f"\nDaily quota reached. Saved {len(all_comments)} comments.")
            save_videos(all_videos)
            sys.exit(0)

        all_comments.extend(result)
        print(f"Fetched {len(result)} comments from: {video['title'][:60]}")

        time.sleep(1)

    save_comments(all_comments)

    # ── Summary ───────────────────────────────────────────────────────────────
    print(f"\n── Summary ──────────────────────────────")
    print(f"  Total videos processed : {len(all_videos)}")
    print(f"  Total comments collected: {len(all_comments)}")
    print(f"  Videos saved to        : {OUTPUT_VIDEOS}")
    print(f"  Comments saved to      : {OUTPUT_COMMENTS}")


if __name__ == "__main__":
    main()
