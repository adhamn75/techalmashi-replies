"""Reply to file requests in YouTube comments (free, GitHub Actions, YouTube Data API).

Every run: for each video in files_map.json (its videoId, or the upload whose title matches the entry's
title), read the newest comment threads and, when a top-level comment asks for the file (اريده / بدي / الملف /
رابط / send / file ...), reply under it once with that entry's "reply" text.

One reply per person per video, ever (owner's rule, after a bug once sent 156 replies to one comment):
- a thread we answered is kept in state/youtube_replied.json;
- every (video, author) pair is kept in state/youtube_pairs.json as a short hash, so no commenter name is
  ever written to this public repository;
- threads where the channel already replied are skipped.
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
BLOCKED = STATE / "youtube_blocked.json"
OFF = ROOT / ".replies_off"
DRY_RUN = os.environ.get("DRY_RUN") == "1"
MAX_REPLIES = 30  # per run, safety cap (each reply costs 50 of the 10,000 daily quota units)
BLOCK_HOURS = 6
FRESH_DAYS = 7  # newer videos are read on every run; older ones about once an hour

ASK = re.compile(
    r"(أ|ا|إ)ريد|اريده|بد(ي|ى)|ابغ(ى|ا)|أبغ(ى|ا)|\bأبي\b|\bابي\b|ارسل|أرسل|ابعت|ابعث|الملف|ملف|رابط|لينك|"
    r"\bi\s*want\b|\bsend\b|\bfile\b|\blink\b|\bplease\b.*\b(file|link)\b",
    re.IGNORECASE,
)


def norm(s: str) -> str:
    return re.sub(r"[ً-ْـ]", "", s or "")  # drop harakat / tatweel


def norm_title(s: str) -> str:
    return re.sub(r"\s+", " ", norm(s)).strip().lower()


def is_request(text: str) -> bool:
    t = norm(re.sub(r"<[^>]+>", " ", text))
    return bool(ASK.search(t)) and len(t) < 300


def pair_key(video_id: str, who: str) -> str:
    return hashlib.sha256(f"{video_id}|{who}".encode()).hexdigest()[:16]


def load_set(path: Path) -> set:
    try:
        return set(json.loads(path.read_text(encoding="utf-8")))
    except Exception:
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
        client_id="1098334853097-svmse3o063e65tfumg0q23u3cml9mttt.apps.googleusercontent.com",
        client_secret=os.environ["YT_CLIENT_SECRET"].strip(),
        token_uri="https://oauth2.googleapis.com/token",
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def parse_time(s: str | None):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def uploads(yt) -> tuple[str, dict]:
    """The channel id and its newest 100 uploads: video id -> title and publish time (2 quota units)."""
    ch = yt.channels().list(part="id,contentDetails", mine=True).execute()["items"][0]
    playlist = ch["contentDetails"]["relatedPlaylists"]["uploads"]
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
    return ch["id"], out


def entries(now: datetime, ups: dict) -> list[dict]:
    """files_map entries whose video is live. A videoId in the map wins; otherwise the upload with the same title."""
    by_title = {norm_title(v["title"]): vid for vid, v in ups.items()}
    out, missing = [], []
    for e in json.loads(MAP.read_text(encoding="utf-8"))["files"]:
        vid = e.get("videoId") or by_title.get(norm_title(e.get("title", "")))
        if not vid:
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
    at = e.get("published")
    return bool(at and now - at < timedelta(days=FRESH_DAYS)) or now.minute < 10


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
    if s.get("totalReplyCount", 0) > len(replies):  # the API returns only some replies inline
        replies = yt.comments().list(part="snippet", parentId=thread["id"], maxResults=100).execute()["items"]
    return any(r["snippet"].get("authorChannelId", {}).get("value") == owner for r in replies)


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
    me, ups = uploads(yt)
    manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch" or os.environ.get("FORCE_ALL") == "1"
    todo = [e for e in entries(now, ups) if e.get("reply") and (manual or due(e, now))]
    replied, pairs = load_set(REPLIED), load_set(PAIRS)
    sent = 0
    for e in todo:
        try:
            resp = read_threads(yt, e["videoId"])
        except Exception as err:  # comments disabled, video removed...
            print(f"[{e['episode']}] cannot read comments: {err}")
            continue
        for th in resp.get("items", []):
            top = th["snippet"]["topLevelComment"]["snippet"]
            owner = th["snippet"]["channelId"]
            who = top.get("authorDisplayName", "?")
            key = pair_key(e["videoId"], who)
            if th["id"] in replied or key in pairs:
                continue
            if not is_request(top.get("textDisplay", "")):
                continue
            if owner_replied(yt, th, owner) or (me != owner and owner_replied(yt, th, me)):
                replied.add(th["id"])
                save_set(REPLIED, replied)
                continue
            if sent >= MAX_REPLIES:
                print("Reached the per-run cap; the rest will be answered next run.")
                return 0
            if DRY_RUN:
                print(f"[{e['episode']}] WOULD reply to a request ({len(top.get('textDisplay', ''))} chars)")
            else:
                try:
                    yt.comments().insert(
                        part="snippet", body={"snippet": {"parentId": th["id"], "textOriginal": e["reply"]}}
                    ).execute()
                except Exception as err:
                    until = (now + timedelta(hours=BLOCK_HOURS)).isoformat()
                    STATE.mkdir(exist_ok=True)
                    BLOCKED.write_text(json.dumps({"until": until, "error": str(err)[:300]}) + "\n", encoding="utf-8")
                    print(f"::warning::reply refused, pausing replies for {BLOCK_HOURS} h: {err}")
                    return 0
                replied.add(th["id"])
                pairs.add(key)
                save_set(REPLIED, replied)
                save_set(PAIRS, pairs)
                print(f"[{e['episode']}] replied to a request")
            sent += 1
    print(f"Done: {sent} {'would-be ' if DRY_RUN else ''}replies across {len(todo)} videos.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
