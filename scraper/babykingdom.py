import csv
import os
import random
import re
import time

import requests
from bs4 import BeautifulSoup

MAX_PAGES = 100
THREAD_MAX_PAGES = 3
BASE_URL = "https://www.baby-kingdom.com"
FORUM_URL = "https://www.baby-kingdom.com/forum.php?mod=forumdisplay&fid=8&page={page}"
THREAD_URL = "https://www.baby-kingdom.com/forum.php?mod=viewthread&tid={tid}&extra=page%3D{page_num}"
OUTPUT_FILE = os.path.join("data result", "babykingdom.csv")

KEYWORDS = [
    "護膚", "保濕", "精華", "防曬", "面膜", "美白", "去斑", "去暗瘡",
    "洗面", "爽膚水", "乳液", "眼霜", "底霜", "護膚品",
    "skincare", "serum", "moisturizer", "sunscreen", "toner",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
}


def is_skincare(title):
    title_lower = title.lower()
    return any(kw.lower() in title_lower for kw in KEYWORDS)


def get_soup(session, url):
    r = session.get(url, timeout=20)
    r.raise_for_status()
    return BeautifulSoup(r.text, "html.parser")


def parse_tid(href):
    m = re.search(r'tid=(\d+)', href or "")
    return m.group(1) if m else ""


def scrape_thread_list(session, page):
    url = FORUM_URL.format(page=page)
    try:
        r = session.get(url, timeout=20)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
    except Exception as e:
        print(f"[WARN] List page {page} failed: {e}")
        return []

    threads = []
    seen = set()

    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"]
        if "mod=viewthread" not in href and "tid=" not in href:
            continue
        tid = parse_tid(href)
        if not tid or tid in seen:
            continue
        title = a_tag.get_text(strip=True)
        if not title or len(title) < 4:
            continue
        if not is_skincare(title):
            continue
        seen.add(tid)

        if not href.startswith("http"):
            href = BASE_URL + "/" + href.lstrip("/")

        # try to find reply/view counts from ancestor row
        reply_count = ""
        view_count = ""
        row = a_tag.find_parent("tr") or a_tag.find_parent("tbody")
        if row:
            nums = row.find_all(string=re.compile(r'^\d+$'))
            digits = [n.strip() for n in nums if n.strip().isdigit()]
            if len(digits) >= 1:
                reply_count = digits[0]
            if len(digits) >= 2:
                view_count = digits[1]

        threads.append({
            "tid": tid,
            "thread_title": title,
            "thread_url": href,
            "reply_count": reply_count,
            "view_count": view_count,
        })

    return threads


def scrape_thread_posts(session, thread):
    tid = thread["tid"]
    rows = []
    seen_content = set()
    thread_view_count = ""
    thread_reply_count = ""

    for page_num in range(1, THREAD_MAX_PAGES + 1):
        url = THREAD_URL.format(tid=tid, page_num=page_num) if tid else thread["thread_url"]
        try:
            r = session.get(url, timeout=20)
            r.raise_for_status()
            soup = BeautifulSoup(r.text, "html.parser")
        except Exception as e:
            print(f"[WARN] Thread {tid} page {page_num} failed: {e}")
            break

        # Extract view/reply counts from thread header on first page
        if page_num == 1:
            page_text = soup.get_text()
            vm = re.search(r'查看[：:]\s*([\d,]+)', page_text)
            rm = re.search(r'回覆[：:]\s*([\d,]+)', page_text)
            if vm:
                thread_view_count = vm.group(1).replace(",", "")
            if rm:
                thread_reply_count = rm.group(1).replace(",", "")

        # Discuz! wraps each post in an element with id="post_XXXXXX"
        post_containers = soup.find_all(id=re.compile(r'^post_\d+'))

        # Fallback: any tr/div that wraps a post content cell
        if not post_containers:
            post_containers = soup.select("div[id^='pid'], tr[id^='pid'], div.post, tr.post")

        if not post_containers:
            break

        for container in post_containers:
            # Date: check title attribute first (Discuz! stores absolute date there for relative display)
            post_date = ""
            for em in container.find_all("em"):
                title_attr = em.get("title", "")
                if re.search(r'\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{4}', title_attr):
                    post_date = title_attr.strip()
                    break
                txt = em.get_text(strip=True)
                if re.search(r'\d{4}-\d{2}-\d{2}|\d{4}/\d{2}/\d{2}|\d{1,2}/\d{1,2}/\d{4}', txt):
                    post_date = txt
                    break
            if not post_date:
                for span in container.find_all("span"):
                    title_attr = span.get("title", "")
                    if re.search(r'\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{4}', title_attr):
                        post_date = title_attr.strip()
                        break
                    txt = span.get_text(strip=True)
                    if re.search(r'\d{4}-\d{2}-\d{2}|\d{4}/\d{2}/\d{2}|\d{1,2}/\d{1,2}/\d{4}', txt):
                        post_date = txt
                        break

            # Content: td.t_f is standard Discuz!; fall back to largest text block
            content_tag = (
                container.select_one("td.t_f")
                or container.select_one("div.t_fsz")
                or container.select_one("div[id^='postmessage_']")
                or container.select_one("td.postbody")
            )
            if not content_tag:
                candidates = [c for c in container.find_all(["td", "div"]) if len(c.get_text(strip=True)) > 20]
                if candidates:
                    content_tag = max(candidates, key=lambda c: len(c.get_text(strip=True)))

            if not content_tag:
                continue

            for ignore in content_tag.select("div.quote, blockquote, script, style, div.pstatus"):
                ignore.decompose()

            text = re.sub(r'\s+', ' ', content_tag.get_text(separator=" ")).strip()
            if len(text) < 5:
                continue
            if text in seen_content:
                continue
            seen_content.add(text)

            rows.append({
                "tid": thread["tid"],
                "thread_title": thread["thread_title"],
                "thread_url": thread["thread_url"],
                "reply_count": thread_reply_count,
                "view_count": thread_view_count,
                "post_date": post_date,
                "post_content": text,
            })

        time.sleep(random.uniform(1.5, 3.0))

    return rows


def main():
    os.makedirs("data result", exist_ok=True)
    session = requests.Session()
    session.headers.update(HEADERS)

    all_threads = []
    seen_tids = set()

    for page in range(1, MAX_PAGES + 1):
        print(f"Scraping list page {page}/{MAX_PAGES}")
        threads = scrape_thread_list(session, page)
        for t in threads:
            if t["tid"] not in seen_tids:
                seen_tids.add(t["tid"])
                all_threads.append(t)
        time.sleep(random.uniform(1.5, 3.0))

    print(f"[INFO] {len(all_threads)} skincare threads found.")

    all_rows = []
    for thread in all_threads:
        print(f"Scraping thread: {thread['thread_title']}")
        posts = scrape_thread_posts(session, thread)
        all_rows.extend(posts)

    if all_rows:
        with open(OUTPUT_FILE, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=["tid", "thread_title", "thread_url", "reply_count",
                            "view_count", "post_date", "post_content"],
            )
            writer.writeheader()
            writer.writerows(all_rows)
        print(f"[DONE] {len(all_rows)} posts saved to {OUTPUT_FILE}")
    else:
        print("[WARN] No posts collected.")


if __name__ == "__main__":
    main()
