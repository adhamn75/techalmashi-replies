"""Reply to YouTube comments on every live video of one channel (free, GitHub Actions, YouTube Data API).

Every run, for each of the channel's newest uploads, read the newest comment threads:
- a file request («اريده», «بدي الملف», send, link ...) under an Excel video in files_map.json gets that file's
  predefined reply (an explicit Snake request gets the Snake file);
- any other recent comment gets one short reply written by GitHub Models (replier/ai.py), or none when the
  model says SKIP (spam, links, insults, nothing to add).

Owner's rule (2026-11-14): ONE bot reply per person per video, ever (state/<ch>_pairs.json), never in a thread
where the channel already answered (including by hand), never twice in the same thread (state/<ch>_replied.json).
Caps per run and per day keep the shared 10,000-unit API quota for uploads (a reply costs 50 units).
A refused reply pauses replies for 6 hours. Kill switch: a file .replies_off in the repo root.
DRY_RUN=1 only lists what it would reply to.

Env: YT_REFRESH_TOKEN, YT_CLIENT_ID, YT_CLIENT_SECRET, YT_CHANNEL (excel|horror),
     YT_EXPECTED_CHANNEL_ID or YT_EXPECTED_HANDLE, GITHUB_TOKEN (for AI replies; without it only file replies).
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
CHANNEL = os.environ.get("YT_CHANNEL", "excel").strip() or "excel"
PREFIX = "youtube" if CHANNEL == "excel" else f"youtube_{CHANNEL}"  # keep the Excel channel's old state files
REPLIED = STATE / f"{PREFIX}_replied.json"
PAIRS = STATE / f"{PREFIX}_pairs.json"
SEEN = STATE / f"{PREFIX}_seen.json"  # threads the AI decided to skip: never asked again
DAILY = STATE / f"{PREFIX}_daily.json"
BLOCKED = STATE / f"{PREFIX}_blocked.json"
OFF = ROOT / ".replies_off"
DRY_RUN = os.environ.get("DRY_RUN") == "1"
BLOCK_HOURS = 6
GENERAL = os.environ.get("GENERAL_REPLIES", "1") == "1"  # AI replies to non-file comments
SINCE_DAYS = int(os.environ.get("REPLY_SINCE_DAYS", "10"))  # only answer comments newer than this
MAX_PER_RUN = int(os.environ.get("MAX_PER_RUN", "12"))
MAX_PER_DAY = int(os.environ.get("MAX_PER_DAY", "25"))  # per channel: 2 x 25 x 50 units = 2,500 of the shared 10,000
FRESH_DAYS = 7  # videos newer than this are read on every run; the rest only when FULL_SCAN=1 (quota)
FULL_SCAN = os.environ.get("FULL_SCAN") == "1" or os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
sys.path.insert(0, str(Path(__file__).resolve().parent))

ASK = re.compile(
    r"(?:(?:أ|ا|إ)ريد(?:ه)?|بدي|ابغى|أبي|ابي|ارسل|أرسل|ابعت|ابعث|send|i want|"
    r"file|link|الملف|ملف|الرابط|رابط|لينك|الكود|كود)"
    r"(?:\s+(?:لي|the|me|it|please|الملف|ملف|الرابط|رابط|لينك|الكود|كود|file|link|code))*",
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


def quota_quiet_delay(now: datetime) -> float:
    """Seconds remaining in the UTC quiet window, or zero outside it."""
    start = now.replace(hour=7, minute=50, second=0, microsecond=0)
    end = start.replace(hour=8, minute=45)
    return (end - now).total_seconds() if start <= now < end else 0.0


def main() -> int:
    if not os.environ.get("YT_REFRESH_TOKEN"):
        print(f"[{CHANNEL}] YouTube token not available; nothing to do.")
        return 0
    if OFF.exists():
        print(f"Replies are switched off ({OFF.name} exists).")
        return 0
    now = datetime.now(timezone.utc)
    while (delay := quota_quiet_delay(now)) > 0:
        # Only the free public scheduled single pass waits; private and manual
        # runs keep their original quiet-window behavior.
        if not (
            CHANNEL == "excel"
            and os.environ.get("GITHUB_REPOSITORY") == "adhamn75/techalmashi-replies"
            and os.environ.get("GITHUB_EVENT_NAME") == "schedule"
            and os.environ.get("ONCE") == "1"
        ):
            print("Quiet window around the 08:00 UTC quota reset: the daily uploads go first.")
            return 0
        print(f"Waiting {delay:.0f}s for the quota quiet window to end before scanning.", flush=True)
        time.sleep(delay + 1)
        now = datetime.now(timezone.utc)
        if OFF.exists():
            print(f"Replies are switched off ({OFF.name} exists).")
            return 0
    if not DRY_RUN and blocked(now):
        print(f"[{CHANNEL}] replies are paused after a refused reply (see {BLOCKED.name}).")
        return 0
    yt = client()
    expected = os.environ.get("YT_EXPECTED_CHANNEL_ID", "").strip()
    handle = os.environ.get("YT_EXPECTED_HANDLE", "").strip()
    if not expected and handle:
        items = yt.channels().list(part="id", forHandle=handle).execute().get("items", [])
        expected = items[0]["id"] if len(items) == 1 else ""
    try:
        me = authorized_channel(yt)
        if not expected or me != expected:
            raise ValueError(f"[{CHANNEL}] OAuth channel does not match the configured YouTube channel.")
        print(f"[{CHANNEL}] verified OAuth channel.")
        ups = uploads(yt, me)
    except ValueError as err:
        print(f"::error::{err}")
        return 1

    catalog = entries(now, ups) if CHANNEL == "excel" else []
    files_by_video = {e["videoId"]: e for e in catalog if e.get("reply")}
    snake = next((e for e in catalog if e.get("episode") == "ep01-snake" and e.get("reply")), None)
    replied, pairs, seen = load_set(REPLIED), load_set(PAIRS), load_set(SEEN)
    try:
        daily = json.loads(DAILY.read_text(encoding="utf-8"))
    except Exception:
        daily = {}
    today = now.strftime("%Y-%m-%d")
    used_today = daily.get(today, 0)
    since = now - timedelta(days=SINCE_DAYS)
    live = [(vid, v) for vid, v in ups.items() if not v.get("published") or v["published"] <= now]
    if not FULL_SCAN:
        fresh = now - timedelta(days=FRESH_DAYS)
        live = [(vid, v) for vid, v in live if not v.get("published") or v["published"] >= fresh]

    from ai import write_reply

    sent = 0
    budget = min(MAX_PER_RUN, MAX_PER_DAY - used_today)
    for vid, video in live:
        if budget - sent <= 0:
            break
        try:
            resp = read_threads(yt, vid)
        except Exception as err:
            if "commentsDisabled" in str(err):
                continue
            print(f"::warning::[{CHANNEL}] cannot read comments of {vid}: {str(err)[:150]}")
            continue
        for th in reversed(resp.get("items", [])):  # oldest first, so earlier viewers are answered first
            if budget - sent <= 0:
                break
            snippet = th["snippet"]
            comment = snippet["topLevelComment"]
            top = comment["snippet"]
            who = top.get("authorChannelId", {}).get("value")
            if not who or who == me or snippet.get("channelId") != me:
                continue
            if th["id"] in replied or th["id"] in seen:
                continue
            pk = pair_key(vid, who)
            if pk in pairs:
                continue
            created = parse_time(top.get("publishedAt"))
            text = top.get("textDisplay", "")
            file_entry = snake if snake and requests_snake(text) else (
                files_by_video.get(vid) if is_request(text) else None)
            if not file_entry and (not GENERAL or (created and created < since)):
                continue
            if owner_replied(yt, th, me):  # answered already (by hand or earlier): leave it
                replied.add(th["id"])
                pairs.add(pk)
                continue
            if file_entry:
                reply = file_entry["reply"]
            else:
                reply = write_reply(text, video.get("title", ""), CHANNEL)
                if reply is None:  # model not reachable now: try again next run
                    continue
                if not reply:
                    seen.add(th["id"])
                    continue
            if DRY_RUN:
                print(f"[{CHANNEL}] WOULD reply on {vid}: {reply[:80]}")
                sent += 1
                continue
            try:
                yt.comments().insert(
                    part="snippet", body={"snippet": {"parentId": comment["id"], "textOriginal": reply}}
                ).execute()
            except Exception as err:
                STATE.mkdir(exist_ok=True)
                until = (now + timedelta(hours=BLOCK_HOURS)).isoformat()
                BLOCKED.write_text(json.dumps({"until": until}) + "\n", encoding="utf-8")
                print(f"::warning::[{CHANNEL}] reply refused ({str(err)[:120]}), pausing replies for {BLOCK_HOURS} h")
                break
            replied.add(th["id"])
            pairs.add(pk)
            sent += 1
            print(f"[{CHANNEL}] replied on {vid} ({'file' if file_entry else 'comment'})")
        else:
            continue
        if BLOCKED.exists() and blocked(now):
            break

    if not DRY_RUN:
        save_set(REPLIED, replied)
        save_set(PAIRS, pairs)
        save_set(SEEN, seen)
        daily = {k: v for k, v in daily.items() if k >= (now - timedelta(days=3)).strftime("%Y-%m-%d")}
        daily[today] = used_today + sent
        DAILY.write_text(json.dumps(daily) + "\n", encoding="utf-8")
    print(f"[{CHANNEL}] done: {sent} {'would-be ' if DRY_RUN else ''}replies across {len(live)} videos "
          f"({used_today + sent}/{MAX_PER_DAY} today).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
