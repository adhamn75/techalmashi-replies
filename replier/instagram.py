"""Send predefined file replies to Instagram comments, at most once per viewer."""
import hashlib
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from youtube import is_request, requests_snake

ROOT = Path(__file__).resolve().parent.parent
MAP = ROOT / "files_map.json"
LOG = ROOT / "state" / "ig_replied.json"
DRY_RUN = os.environ.get("DRY_RUN") == "1"
API = "https://graph.facebook.com/v27.0"
MAX_REPLIES = 20

# words in the reel caption (lower-case) -> files_map "episode" id
IG_KEYWORDS = {
    "snake": "ep01-snake", "الثعبان": "ep01-snake",
    "cube": "ep02-cube", "مكعب": "ep02-cube", "مكعّب": "ep02-cube",
    "tetris": "ep03-tetris", "تتريس": "ep03-tetris",
    "maze": "ep04-maze3d", "متاهة": "ep04-maze3d",
    "mandelbrot": "ep05-mandelbrot", "ماندلبروت": "ep05-mandelbrot",
    "flappy": "ep06-flappy",
    "pacman": "ep07-pacman", "pac-man": "ep07-pacman", "باك مان": "ep07-pacman",
    "invaders": "ep08-invaders", "غزاة": "ep08-invaders",
    "breakout": "ep09-breakout", "تحطيم": "ep09-breakout", "الطوب": "ep09-breakout",
    "minesweeper": "ep10-minesweeper", "الألغام": "ep10-minesweeper", "الالغام": "ep10-minesweeper",
    "2048": "ep11-2048",
    "platformer": "ep12-platformer", "منصات": "ep12-platformer", "منصّات": "ep12-platformer",
    "racing": "ep13-racing", "سباق": "ep13-racing",
    "tic tac toe": "ep14-xo", "tictactoe": "ep14-xo", "إكس أو": "ep14-xo", "اكس او": "ep14-xo",
    "pong": "ep15-pong",
    "sudoku": "ep16-sudoku", "سودوكو": "ep16-sudoku",
    "connect4": "ep17-connect4", "connect 4": "ep17-connect4", "أربعة في صف": "ep17-connect4",
}

def call(path, params=None, post=False):
    params = dict(params or {})
    params["access_token"] = os.environ["IG_ACCESS_TOKEN"]
    data = urllib.parse.urlencode(params)
    url = f"{API}/{path}"
    req = urllib.request.Request(url, data=data.encode()) if post else urllib.request.Request(f"{url}?{data}")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def pair_key(media_id, user):
    return hashlib.sha256(f"{media_id}|{user}".encode()).hexdigest()[:16]


def load_log():
    try:
        return json.loads(LOG.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"comments": [], "pairs": []}


def episode_for_caption(caption):
    episodes = {
        episode for word, episode in IG_KEYWORDS.items()
        if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", (caption or "").lower())
    }
    return next(iter(episodes)) if len(episodes) == 1 else None


def owner_replied(comment, owner_name, owner_id):
    def matches(reply):
        author = reply.get("from") or {}
        return str(author.get("id")) == owner_id or (
            reply.get("username") or author.get("username") or ""
        ).lower() == owner_name

    page = comment.get("replies") or {}
    while True:
        if any(matches(reply) for reply in page.get("data", [])):
            return True
        paging = page.get("paging", {})
        if not paging.get("next"):
            return False
        cursor = paging.get("cursors", {}).get("after")
        if not cursor:
            raise RuntimeError("Instagram reply pagination did not provide a cursor")
        page = call(f"{comment['id']}/replies", {"fields": "username,from", "after": cursor})


def save_log(comments, pairs, authors):
    LOG.parent.mkdir(exist_ok=True)
    temp = LOG.with_suffix(".tmp")
    temp.write_text(json.dumps({
        "comments": sorted(comments), "pairs": sorted(pairs), "authors": sorted(authors),
    }) + "\n", encoding="utf-8")
    temp.replace(LOG)


def main():
    if (ROOT / ".replies_off").exists():
        print("Kill switch .replies_off present: no replies.")
        return 0
    me = os.environ["IG_USER_ID"]
    owner_name = call(me, {"fields": "username"})["username"].lower()
    files = {e["episode"]: e["reply"] for e in json.loads(MAP.read_text(encoding="utf-8"))["files"] if e.get("reply")}
    log = load_log()
    done_c, done_p, authors = set(log["comments"]), set(log["pairs"]), set(log.get("authors", []))
    media = call(f"{me}/media", {"fields": "id,caption", "limit": 25}).get("data", [])
    eligible = [(m["id"], episode_for_caption(m.get("caption"))) for m in media]
    eligible = [(mid, episode) for mid, episode in eligible if episode in files]
    candidates = []
    for mid, episode in eligible:
        comments = call(f"{mid}/comments", {
            "fields": "id,text,username,from,replies{username,from}", "limit": 50,
        }).get("data", [])
        for c in comments:
            author = c.get("from") or {}
            user = c.get("username") or author.get("username") or ""
            author_id = author.get("id")
            if not author_id or str(author_id) == me or user.lower() == owner_name:
                continue
            key = hashlib.sha256(str(author_id).encode()).hexdigest()
            if key in authors:
                continue
            known = c["id"] in done_c or (user and any(pair_key(vid, user) in done_p for vid, _ in eligible))
            if known or owner_replied(c, owner_name, me):
                authors.add(key)
                continue
            request = c.get("text") or ""
            target = "ep01-snake" if requests_snake(request) else episode if is_request(request) else None
            if target in files:
                candidates.append((c["id"], key, target))
    if not DRY_RUN:
        save_log(done_c, done_p, authors)
    sent = 0
    for comment_id, key, target in candidates:
        if key in authors:
            continue
        if sent >= MAX_REPLIES:
            break
        if not DRY_RUN:
            call(f"{comment_id}/replies", {"message": files[target]}, post=True)
            done_c.add(comment_id)
            save_log(done_c, done_p, authors | {key})
        print(f"[{target}] {'would reply' if DRY_RUN else 'replied'}")
        authors.add(key)
        sent += 1
    print(f"{sent} {'planned' if DRY_RUN else 'sent'} replies")
    return 0


if __name__ == "__main__":
    sys.exit(main())
