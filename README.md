# techalmashi-replies

**Since 2026-12-10:** the bot answers comments on every live video of BOTH YouTube channels (tech3almashi and
Horror shorts, incl. «دفتر الجارة») and, when its secrets exist, the Facebook page. File requests still get the
file link; any other recent comment gets one short reply written by GitHub Models (free, `replier/ai.py`), or none
for spam/links/insults. One reply per person per video, never in a thread the channel already answered by hand.
A run stays up ~5.5 h and checks every 20 min (GitHub dropped most of the old 30-min crons). Caps: 12 replies per
pass, 25 per channel per day, quiet 07:50–08:45 UTC so the daily uploads get the quota first.
Horror shorts is answered by the private repo (`horror_replies.yml`, once a day) with this repo's `replier/youtube.py`: its token only opens with the private repo's client secret. Since 2026-12-10 the scheduled run here is one pass a day (21:37 Beirut).
Instagram stays in the private repo; TikTok has no public API to reply to comments.

Automatic replies for the free Excel files of the **تك عالماشي** channel, on YouTube and Instagram.
When someone comments that they want the file («اريده», «بدي الملف», "send"…), the bot replies once, under that
comment, with the download link. The files themselves live in
[techalmashi-downloads](https://github.com/adhamn75/techalmashi-downloads).

- Free: public repository, GitHub-hosted runners, free YouTube/Instagram APIs.
- YouTube sends at most one automatic reply per author channel ID across the configured videos. It skips authors with an existing channel reply found in the threads it scans. The newest 50 threads per scanned video are checked per run. Instagram applies the same per-account rule separately, scanning up to 50 comments per eligible post among the 25 most recent posts.
- Both platforms use the predefined reply for the matching file. A short file request uses the current video's reply, and an explicit Snake request uses the Snake reply. Ambiguous text is skipped. Instagram skips captions that cannot be matched to exactly one file. No AI service is called.
- Reply tracking in `state/` stores hashes for authors and retains the old reply history for compatibility.
- This repository holds no videos, no source code of the channel and no keys. Keys are Actions secrets.
- Kill switch: add a file named `.replies_off` to the repository root and nothing is posted.
- Test without posting: Actions > "Replies to file requests" > Run workflow > tick *dry_run*.

`files_map.json`: one entry per Excel video (`videoId` optional: an entry without it is matched to the upload with the same title).
