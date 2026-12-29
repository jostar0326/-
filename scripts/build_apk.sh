#!/bin/bash
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/android"
mkdir -p "$ROOT/dist"
python3 tools/pack.py "$ROOT/dist/MHRise-Mod-Studio-unsigned.apk"
if [ -n "$KEYSTORE" ]; then
  : "${KS_PASS:?请设置 KS_PASS}"
  : "${KEY_PASS:?请设置 KEY_PASS}"
  : "${KEY_ALIAS:?请设置 KEY_ALIAS}"
  : "${ZIPALIGN:=zipalign}"
  : "${APKSIGNER:=apksigner}"
  "$ZIPALIGN" -p -f 4 "$ROOT/dist/MHRise-Mod-Studio-unsigned.apk" "$ROOT/dist/MHRise-Mod-Studio-aligned.apk"
  "$APKSIGNER" sign --ks "$KEYSTORE" --ks-pass "pass:$KS_PASS" --key-pass "pass:$KEY_PASS" \
    --ks-key-alias "$KEY_ALIAS" --out "$ROOT/dist/MHRise-Mod-Studio.apk" \
    "$ROOT/dist/MHRise-Mod-Studio-aligned.apk"
fi
