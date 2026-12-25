#!/bin/sh
# SVG → PNG (2배). headless Chrome 사용, 창은 뜨지 않음
cd "$(dirname "$0")"
CH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
for f in "$@"; do
  w=$(sed -n 's/^<svg[^>]* width="\([0-9]*\)".*/\1/p' "$f"); h=$(sed -n 's/^<svg[^>]* height="\([0-9]*\)".*/\1/p' "$f")
  "$CH" --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor=2 --window-size="$w,$h" \
    --screenshot="../media/${f%.svg}.png" "file://$PWD/$f" >/dev/null 2>&1
  echo "${f%.svg}.png ${w}x${h}"
done
