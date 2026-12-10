#!/usr/bin/env bash
# One pass every 20 minutes for ~5.5 hours (or one pass when ONCE=1). Every 18th pass (~6 h) reads all videos.
set -u
decrypt() {  # $1 = encrypted refresh token (openssl, key = YT_CLIENT_SECRET)
  printf '%s' "$1" | openssl enc -d -aes-256-cbc -pbkdf2 -a -A -pass env:YT_CLIENT_SECRET 2>/dev/null
}
EXCEL_TOKEN="${YT_REFRESH_TOKEN_EXCEL:-}"
[ -z "$EXCEL_TOKEN" ] && [ -n "${YT_TOKEN_ENC:-}" ] && EXCEL_TOKEN=$(decrypt "$YT_TOKEN_ENC")
HORROR_TOKEN=""
[ -n "${YT_TOKEN_ENC_HORROR:-}" ] && HORROR_TOKEN=$(decrypt "$YT_TOKEN_ENC_HORROR")
[ -n "$EXCEL_TOKEN" ] && echo "::add-mask::$EXCEL_TOKEN"
[ -n "$HORROR_TOKEN" ] && echo "::add-mask::$HORROR_TOKEN"
[ -z "$HORROR_TOKEN" ] && echo "::notice::Horror channel skipped: add the secret YT_TOKEN_ENC_HORROR (contents of youtube_token_horror.enc)."

passes=16; [ "${ONCE:-0}" = "1" ] && passes=1
for i in $(seq 0 $((passes - 1))); do
  full=0; { [ $((i % 18)) -eq 0 ]; } && full=1
  [ -f files_map.json ] && curl -fsSL https://raw.githubusercontent.com/adhamn75/techalmashi-downloads/main/files_map.json -o /tmp/map.json \
    && python -c "import json; new=json.load(open('/tmp/map.json',encoding='utf-8'))['files']; old=json.load(open('files_map.json',encoding='utf-8'))['files']; assert len(new)>=len(old) and all(e.get('download_url') for e in new)" 2>/dev/null \
    && cp /tmp/map.json files_map.json
  [ -n "$EXCEL_TOKEN" ] && YT_CHANNEL=excel YT_REFRESH_TOKEN="$EXCEL_TOKEN" FULL_SCAN=$full python replier/youtube.py
  [ -n "$HORROR_TOKEN" ] && YT_CHANNEL=horror YT_REFRESH_TOKEN="$HORROR_TOKEN" YT_EXPECTED_CHANNEL_ID="" \
    YT_EXPECTED_HANDLE="$YT_HORROR_HANDLE" FULL_SCAN=$full python replier/youtube.py
  [ -n "${FB_PAGE_TOKEN:-}" ] && python replier/facebook.py
  [ "${DRY_RUN:-1}" = "0" ] && bash replier/save_state.sh
  [ $i -lt $((passes - 1)) ] && sleep 1200
done
exit 0
