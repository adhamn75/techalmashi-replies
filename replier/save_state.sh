#!/usr/bin/env bash
# Commit state/ (who was answered) so the next run never answers the same person twice.
git checkout -- files_map.json 2>/dev/null || true
git config user.name "replies-bot"
git config user.email "replies-bot@users.noreply.github.com"

# Keep-alive (2026-12-10): GitHub turns off the daily schedule of a public repo after 60 days without a commit.
# If nobody commented for a long time, state/ never changes, so once every 30 days write the date to
# state/heartbeat.txt. One tiny commit a month, free, and the daily reply run keeps going.
hb=state/heartbeat.txt
last=$(cat "$hb" 2>/dev/null || echo 1970-01-01)
if [ $(( ( $(date -u +%s) - $(date -u -d "$last" +%s 2>/dev/null || echo 0) ) / 86400 )) -ge 30 ]; then
  date -u +%F > "$hb"
fi

git add state
git diff --cached --quiet && exit 0
git commit -q -m "Reply state"
for i in 1 2 3; do git pull -q --rebase origin main && git push -q && exit 0; sleep 5; done
