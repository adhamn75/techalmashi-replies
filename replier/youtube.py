"""Reply to file requests in YouTube comments (free, GitHub Actions, YouTube Data API).

Every run: for each video in files_map.json (its videoId, or the upload whose title matches the entry's
title), read the newest comment threads and, when a top-level comment asks for the file (اريده / بدي / الملف /
رابط / send / file ...), reply under it once with that entry's "reply" text.

One reply per YouTube author across the channel. The bot checks existing channel replies on the
threads it reads and keeps hashed author IDs, including authors answered manually on those threads.
A refused reply pauses replies for 6 hours (state/youtube_blocked.json): each refused call still costs quota.
Kill switch: create a file named .replies_off in the repo root. DRY_RUN=1 only lists what it would reply to.

Env: YT_REFRESH_TOKEN, YT_CLIENT_SECRET.
"""
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAP = ROOT / "files_map.json"
STATE = ROOT / "state"
REPLIED = STATE / "youtube_replied.json"
PAIRS = STATE / "youtube_pairs.json"
AUTHORS = STATE / "youtube_authors.json"
BLOCKED = STATE / "youtube_blocked.json"
OFF = ROOT / ".replies_off"
DRY_RUN = os.environ.get("DRY_RUN") == "1"
BLOCK_HOURS = 6
FRESH_DAYS = 7  # newer videos are read on every run; older ones about once an hour

ASK = re.compile(
    r"(?:(?:أ|ا|إ)ريد(?:ه)?|بدي|ابغى|أبي|ابي|ارسل|أرسل|ابعت|ابعث|send|i want|"
    r"file|link|الملف|ملف|الرابط|رابط|لينك|الكود|كود)"
    r"(?:\s+(?:لي|the|me|please|الملف|ملف|الرابط|رابط|لينك|الكود|كود|file|link|code))*",
    re.IGNORECASE,
)


def norm(s: str) -> str:
    return re.sub(r"[ً-ْـ]", "", s or "")  # drop harakat / tatweel


def norm_title(s: str) -> str:
    return re.sub(r"\s+", " ", norm(s)).strip().lower()


def is_request(text: str) -> bool:
    t = norm(re.sub(r"<[^>]+>", " ", text))
    return bool(ASK.fullmatch(re.sub(r"\s+", " ", t).strip(" \t!?؟.،")))


def requests_snake(text: str) -> bool:
    text = re.sub(r"\s+", " ", norm(text)).strip(" \t!?؟.،").lower()
    match = re.fullmatch(r"(.*?)\s*(?:snake|سنيك|(?:لعبة )?الثعبان)", text)
    if not match:
        return False
    prefix = re.sub(r"\s+(?:تبع|لعبة|for|of|the)$", "", match[1].strip()).strip()
    return not prefix or is_request(prefix)


def pair_key(video_id: str, who: str) -> str:
    return hashlib.sha256(f"{video_id}|{who}".encode()).hexdigest()[:16]


def author_key(author_id: str) -> str:
    return hashlib.sha256(author_id.encode()).hexdigest()


def load_set(path: Path) -> set:
    try:
        return set(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return set()


def save_set(path: Path, items: set) -> None:
    STATE.mkdir(exist_ok=True)
    path.write_text(json.dumps(sorted(items), ensure_ascii=False, indent=0) + "\n", encoding="utf-8")


def client():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        client_id=os.environ["YT_CLIENT_ID"].strip(),
        client_secret=os.environ["YT_CLIENT_SECRET"].strip(),
        token_uri="https://oauth2.googleapis.com/token",
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def parse_time(s: str | None):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def authorized_channel(yt) -> str:
    response = yt.channels().list(part="id", mine=True).execute()
    channels = response.get("items", [])
    if len(channels) != 1:
        raise ValueError("YouTube OAuth did not resolve to one channel. Check the selected channel account.")
    return channels[0]["id"]


def uploads(yt, channel_id: str) -> dict:
    """Return the newest 100 uploads for the verified channel."""
    channels = yt.channels().list(part="contentDetails", id=channel_id).execute().get("items", [])
    if len(channels) != 1:
        raise ValueError("YouTube did not return upload details for the verified channel.")
    playlist = channels[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    out, token = {}, None
    for _ in range(2):
        r = yt.playlistItems().list(
            part="snippet,contentDetails", playlistId=playlist, maxResults=50, pageToken=token).execute()
        for i in r.get("items", []):
            out[i["contentDetails"]["videoId"]] = {
                "title": i["snippet"].get("title", ""),
                "published": parse_time(i["contentDetails"].get("videoPublishedAt") or i["snippet"].get("publishedAt")),
            }
        token = r.get("nextPageToken")
        if not token:
            break
    return out


def entries(now: datetime, ups: dict) -> list[dict]:
    """files_map entries whose video is live. A videoId in the map wins; otherwise the upload with the same title."""
    by_title = {norm_title(v["title"]): vid for vid, v in ups.items()}
    out, missing = [], []
    for e in json.loads(MAP.read_text(encoding="utf-8"))["files"]:
        vid = e.get("videoId") or by_title.get(norm_title(e.get("title", "")))
        if not vid or vid not in ups:
            missing.append(e.get("episode"))
            continue
        pub = ups.get(vid, {}).get("published")
        if pub and pub > now:  # scheduled, not live yet
            continue
        out.append({**e, "videoId": vid, "published": pub})
    if missing:
        print(f"No video found yet for: {', '.join(map(str, missing))}")
    return out


def due(e: dict, now: datetime) -> bool:
    # GitHub runs this schedule only a few times a day, so the old "older videos only in the first 10 minutes
    # of the hour" rule meant videos older than a week were never read. Reading a video costs 1 quota unit,
    # so every live video is read on every run.
    return True


def read_threads(yt, video_id: str) -> dict:
    """Newest comment threads. YouTube sometimes answers a good request with a passing 400 "processingFailure"."""
    req = yt.commentThreads().list(
        part="snippet,replies", videoId=video_id, order="time", maxResults=50, textFormat="plainText")
    try:
        return req.execute()
    except Exception as err:
        if "processingFailure" not in str(err):
            raise
        time.sleep(3)
        return req.execute()


def owner_replied(yt, thread, owner: str) -> bool:
    s = thread["snippet"]
    if s["topLevelComment"]["snippet"].get("authorChannelId", {}).get("value") == owner:
        return True
    replies = thread.get("replies", {}).get("comments", [])
    def from_owner(items):
        return any(r["snippet"].get("authorChannelId", {}).get("value") == owner for r in items)

    if from_owner(replies):
        return True
    if s.get("totalReplyCount", 0) <= len(replies):
        return False
    parent_id = s["topLevelComment"]["id"]
    token = None
    while True:
        page = yt.comments().list(
            part="snippet", parentId=parent_id, maxResults=100, pageToken=token,
        ).execute()
        if from_owner(page["items"]):
            return True
        token = page.get("nextPageToken")
        if not token:
            return False


def blocked(now: datetime) -> bool:
    try:
        until = parse_time(json.loads(BLOCKED.read_text(encoding="utf-8"))["until"])
        return bool(until and until > now)
    except Exception:
        return False


def main() -> int:
    if not os.environ.get("YT_REFRESH_TOKEN"):
        print("YouTube token not available; nothing to do.")
        return 0
    if OFF.exists():
        print(f"Replies are switched off ({OFF.name} exists).")
        return 0
    now = datetime.now(timezone.utc)
    if not DRY_RUN and blocked(now):
        print("Replies are paused after a refused reply (see state/youtube_blocked.json).")
        return 0
    yt = client()
    expected_channel = os.environ.get("YT_EXPECTED_CHANNEL_ID", "").strip()
    if not expected_channel:
        channels = yt.channels().list(part="id", forHandle="@tech3almashi").execute().get("items", [])
        expected_channel = channels[0]["id"] if len(channels) == 1 else ""
    try:
        me = authorized_channel(yt)
        if not expected_channel or me != expected_channel:
            raise ValueError("OAuth channel does not match the configured YouTube channel.")
        print("Verified OAuth channel matches @tech3almashi.")
        ups = uploads(yt, me)
    except ValueError as err:
        print(f"::error::{err}")
        return 1
    manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch" or os.environ.get("FORCE_ALL") == "1"
    catalog = entries(now, ups)
    todo = [e for e in catalog if e.get("reply") and (manual or due(e, now))]
    replied, pairs = load_set(REPLIED), load_set(PAIRS)
    authors = load_set(AUTHORS)
    snake = next((e for e in catalog if e.get("episode") == "ep01-snake" and e.get("reply")), None)
    candidates = []
    for e in todo:
        try:
            resp = read_threads(yt, e["videoId"])
        except Exception as err:
            if "commentsDisabled" in str(err):
                # comments are turned off on this video: nothing to answer there, keep going with the others
                print(f"::warning::[{e['episode']}] comments are disabled on this video, skipping it")
                continue
            print(f"[{e['episode']}] cannot read comments: {err}")
            return 1
        for th in resp.get("items", []):
            snippet = th["snippet"]
            comment = snippet["topLevelComment"]
            top = comment["snippet"]
            who = top.get("authorChannelId", {}).get("value")
            if not who or who == me or snippet.get("channelId") != me:
                continue
            key = author_key(who)
            if key in authors:
                continue
            display_name = top.get("authorDisplayName")
            legacy_match = display_name and any(
                pair_key(item["videoId"], display_name) in pairs for item in catalog
            )
            if th["id"] in replied or legacy_match or owner_replied(yt, th, me):
                authors.add(key)
            else:
                request = top.get("textDisplay", "")
                target = snake if requests_snake(request) else e if is_request(request) else None
                if target:
                    candidates.append((target, comment["id"], key))

    if not DRY_RUN:
        save_set(AUTHORS, authors)
    sent = 0
    for e, parent_id, key in candidates:
        if key in authors:
            continue
        if DRY_RUN:
            print(f"[{e['episode']}] WOULD send the configured reply")
        else:
            try:
                yt.comments().insert(
                    part="snippet", body={"snippet": {"parentId": parent_id, "textOriginal": e["reply"]}}
                ).execute()
            except Exception:
                until = (now + timedelta(hours=BLOCK_HOURS)).isoformat()
                STATE.mkdir(exist_ok=True)
                BLOCKED.write_text(json.dumps({"until": until}) + "\\n", encoding="utf-8")
                print(f"::warning::reply refused, pausing replies for {BLOCK_HOURS} h")
                return 1
            save_set(AUTHORS, authors | {key})
            print(f"[{e['episode']}] replied to a request")
        authors.add(key)
        sent += 1
    print(f"Done: {sent} {'would-be ' if DRY_RUN else ''}replies across {len(todo)} videos.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
