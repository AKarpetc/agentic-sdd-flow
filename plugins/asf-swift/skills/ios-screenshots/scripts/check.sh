#!/bin/bash
# Checks store screenshots before upload: check.sh <png> ...
# Prints size and alpha per file; exits 1 when a file has an alpha channel or a size App Store Connect does not take.
set -uo pipefail
ALLOWED="1320x2868 2868x1320 1284x2778 2778x1284 1242x2688 2688x1242 2064x2752 2752x2064 2048x2732 2732x2048"
STATUS=0
for f in "$@"; do
  w=$(sips -g pixelWidth "$f" 2>/dev/null | awk '/pixelWidth/ {print $2}')
  h=$(sips -g pixelHeight "$f" 2>/dev/null | awk '/pixelHeight/ {print $2}')
  a=$(sips -g hasAlpha "$f" 2>/dev/null | awk '/hasAlpha/ {print $2}')
  verdict=ok
  case " $ALLOWED " in *" ${w}x${h} "*) ;; *) verdict="size not accepted"; STATUS=1 ;; esac
  [ "$a" = yes ] && { verdict="has alpha"; STATUS=1; }
  echo "$f ${w}x${h} alpha=$a $verdict"
done
exit $STATUS
