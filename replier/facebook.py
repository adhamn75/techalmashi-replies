"""Reply to comments on the Facebook page's recent posts (Graph API, free). Same rules as YouTube:
one reply per person per post, never in a thread the page already answered, AI text from replier/ai.py.

Env: FB_PAGE_TOKEN (page access token with pages_manage_engagement + pages_read_user_content), FB_PAGE_ID,
GITHUB_TOKEN, DRY_RUN. Without the token it does nothing.
"""
import hashlib
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ai import write_reply  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
REPLIED, PAIRS, SEEN = STATE / "fb_replied.json", STATE / "fb_pairs.json", STATE / "fb_seen.json"
API = "https://graph.facebook.com/v21.0"
DRY_RUN = os.environ.get("DRY_RUN") == "1"
MAX_PER_RUN = 10
SINCE_DAYS = 10


def call(path, params=None, post=False):
    params = dict(params or {}, access_token=os.environ["FB_PAGE_TOKEN"])
    data = urllib.parse.urlencode(params).encode()
    url = f"{API}/{path}" + ("" if post else "?" + data.decode())
    req = urllib.request.Request(url, data=data if post else None, method="POST" if post else "GET")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def load(p):
    try:
        return set(json.loads(p.read_text(encoding="utf-8")))
    except Exception:
        return set()


def save(p, s):
    STATE.mkdir(exist_ok=True)
    p.write_text(json.dumps(sorted(s), indent=0) + "\n", encoding="utf-8")


def main() -> int:
    page = os.environ.get("FB_PAGE_ID", "").strip()
    if not os.environ.get("FB_PAGE_TOKEN") or not page or (ROOT / ".replies_off").exists():
        return 0
    replied, pairs, seen = load(REPLIED), load(PAIRS), load(SEEN)
    since = datetime.now(timezone.utc) - timedelta(days=SINCE_DAYS)
    sent = 0
    try:
        posts = call(f"{page}/posts", {"fields": "id,message", "limit": 15}).get("data", [])
    except Exception as err:
        print(f"::warning::[facebook] cannot read posts: {str(err)[:150]}")
        return 1
    for post in posts:
        try:
            comments = call(f"{post['id']}/comments", {
                "fields": "id,message,from,created_time,comments.limit(25){from}", "filter": "toplevel",
                "order": "chronological", "limit": 50}).get("data", [])
        except Exception as err:
            print(f"::warning::[facebook] cannot read comments: {str(err)[:150]}")
            continue
        for c in comments:
            if sent >= MAX_PER_RUN:
                break
            who = (c.get("from") or {}).get("id", "")
            if not who or who == page or c["id"] in replied or c["id"] in seen:
                continue
            pk = hashlib.sha256(f"{post['id']}|{who}".encode()).hexdigest()[:16]
            if pk in pairs:
                continue
            created = datetime.strptime(c["created_time"], "%Y-%m-%dT%H:%M:%S%z")
            if created < since:
                continue
            if any((r.get("from") or {}).get("id") == page for r in c.get("comments", {}).get("data", [])):
                replied.add(c["id"]); pairs.add(pk)
                continue
            reply = write_reply(c.get("message", ""), (post.get("message") or "")[:120], "facebook")
            if reply is None:
                continue
            if not reply:
                seen.add(c["id"])
                continue
            if DRY_RUN:
                print(f"[facebook] WOULD reply: {reply[:80]}")
            else:
                try:
                    call(f"{c['id']}/comments", {"message": reply}, post=True)
                except Exception as err:
                    print(f"::warning::[facebook] reply refused: {str(err)[:150]}")
                    break
                replied.add(c["id"]); pairs.add(pk)
            sent += 1
    if not DRY_RUN:
        save(REPLIED, replied); save(PAIRS, pairs); save(SEEN, seen)
    print(f"[facebook] done: {sent} {'would-be ' if DRY_RUN else ''}replies.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
