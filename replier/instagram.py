"""Reply to file requests under Instagram reels (free, GitHub Actions, Instagram API with Facebook Login).
Public repository: logs and state never contain usernames or comment text (pairs are stored as short hashes).

Every run: read the newest reels of the account, read each reel's top-level comments, and when a comment asks
for the file (اريده / بدي / الملف / رابط / send / file ...) reply once with the matching file link.
Which file: the reel's caption is matched against the keywords in IG_KEYWORDS (game names); with no match the
reply gives the page that lists every free file.

Same guards as scripts/auto_reply.py (owner's rule 2026-11-14: one reply per person per video, ever):
- a comment id we answered is kept in state/ig_replied.json, and so is every (media id, username) as a hash;
- comments by the account itself and comments that already have a reply from the account are skipped;
- kill switch: a file `.replies_off` in the repo root, or DRY_RUN=1 to only list.
Env: IG_ACCESS_TOKEN (Page access token), IG_USER_ID.
"""
import hashlib
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAP = ROOT / "files_map.json"
LOG = ROOT / "state" / "ig_replied.json"
DRY_RUN = os.environ.get("DRY_RUN") == "1"
API = "https://graph.facebook.com/v27.0"
MAX_REPLIES = 20
PAGE = "https://github.com/adhamn75/techalmashi-downloads/tree/main/files"
RAW = "https://raw.githubusercontent.com/adhamn75/techalmashi-downloads/main/"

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
ASK = re.compile(
    r"(أ|ا|إ)ريد|اريده|بد(ي|ى)|ابغ(ى|ا)|أبغ(ى|ا)|\bأبي\b|\bابي\b|ارسل|أرسل|ابعت|ابعث|الملف|ملف|رابط|لينك|"
    r"\bi\s*want\b|\bsend\b|\bfile\b|\blink\b|\bplease\b.*\b(file|link)\b",
    re.IGNORECASE,
)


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
    except Exception:
        return {"comments": [], "pairs": []}


def reply_text(caption, files):
    cap = (caption or "").lower()
    for word, ep in IG_KEYWORDS.items():
        if word in cap and ep in files:
            f = files[ep]
            url = f.get("download_url") or f"{RAW}{f['file']}"
            return f"تفضّل 💚 حمّل الملف المطلوب من هنا:\n{url}\nافتحه بـ Excel واضغط Enable Content. خلّيك ذكي!"
    return f"تفضّل 💚 كل الملفات المجانية هنا:\n{PAGE}\nافتح الملف بـ Excel واضغط Enable Content. خلّيك ذكي!"


def main():
    if (ROOT / ".replies_off").exists():
        print("Kill switch .replies_off present: no replies.")
        return 0
    me = os.environ["IG_USER_ID"]
    files = {e["episode"]: e for e in json.loads(MAP.read_text(encoding="utf-8"))["files"]}
    log = load_log()
    done_c, done_p = set(log["comments"]), set(log["pairs"])
    sent = 0
    media = call(f"{me}/media", {"fields": "id,caption,permalink", "limit": 25}).get("data", [])
    for m in media:
        # only Excel reels have a file; family/horror reels get no reply
        if not any(w in (m.get("caption") or "").lower() for w in ("excel", "اكسل", "إكسل")):
            continue
        comments = call(f"{m['id']}/comments", {"fields": "id,text,username,from,replies{username}", "limit": 50}).get("data", [])
        for c in comments:
            user = c.get("username") or (c.get("from") or {}).get("username") or ""
            if c["id"] in done_c or pair_key(m["id"], user) in done_p:
                continue
            if not ASK.search(c.get("text") or ""):
                continue
            own = [r for r in (c.get("replies") or {}).get("data", []) if r.get("username") == (os.environ.get("IG_USERNAME") or "tech3almashi")]
            if user == (os.environ.get("IG_USERNAME") or "tech3almashi") or own:
                done_c.add(c["id"])
                continue
            text = reply_text(m.get("caption"), files)
            print(f"{'[dry] ' if DRY_RUN else ''}reply to a request on {m.get('permalink')}")
            if DRY_RUN or sent >= MAX_REPLIES:
                continue
            call(f"{c['id']}/replies", {"message": text}, post=True)
            done_c.add(c["id"])
            done_p.add(pair_key(m["id"], user))
            sent += 1
    if not DRY_RUN:
        LOG.parent.mkdir(exist_ok=True)
        LOG.write_text(json.dumps({"comments": sorted(done_c), "pairs": sorted(done_p)}, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"replies sent: {sent}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
