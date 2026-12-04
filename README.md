# techalmashi-replies

Automatic replies for the free Excel files of the **تك عالماشي** channel, on YouTube and Instagram.
When someone comments that they want the file («اريده», «بدي الملف», "send"…), the bot replies once, under that
comment, with the download link. The files themselves live in
[techalmashi-downloads](https://github.com/adhamn75/techalmashi-downloads).

- Free: public repository, GitHub-hosted runners, free YouTube/Instagram APIs.
- One reply per person per video, ever. Replies are logged in `state/` as short hashes only, never names or comment text.
- This repository holds no videos, no source code of the channel and no keys. Keys are Actions secrets.
- Kill switch: add a file named `.replies_off` to the repository root and nothing is posted.
- Test without posting: Actions > "Replies to file requests" > Run workflow > tick *dry_run*.

`files_map.json`: one entry per Excel video (`videoId` optional: an entry without it is matched to the upload with the same title).
