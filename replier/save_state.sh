#!/usr/bin/env bash
# Commit state/ (who was answered) so the next run never answers the same person twice.
git checkout -- files_map.json 2>/dev/null || true
git config user.name "replies-bot"
git config user.email "replies-bot@users.noreply.github.com"
git add state
git diff --cached --quiet && exit 0
git commit -q -m "Reply state"
for i in 1 2 3; do git pull -q --rebase origin main && git push -q && exit 0; sleep 5; done
