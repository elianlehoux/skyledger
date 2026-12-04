#!/usr/bin/env bash
# Render the social preview card with headless Chrome (macOS path; pass another with CHROME=).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
chrome=${CHROME:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
"$chrome" --headless=new --disable-gpu --hide-scrollbars --window-size=1200,630 \
  --virtual-time-budget=5000 --screenshot="$root/site/social.png" "file://$here/card.html"
cp "$root/site/social.png" "$root/docs/img/social.png"
