#!/bin/bash
set -e
IN="${1:?usage: sign_apk.sh unsigned.apk out.apk}"
OUT="${2:?usage: sign_apk.sh unsigned.apk out.apk}"
: "${KEYSTORE:?set KEYSTORE=my-release.jks}"
: "${KS_PASS:?set KS_PASS}"
: "${KEY_PASS:?set KEY_PASS}"
: "${KEY_ALIAS:?set KEY_ALIAS}"
TMP="${OUT}.aligned.apk"
zipalign -p -f 4 "$IN" "$TMP"
apksigner sign --ks "$KEYSTORE" --ks-pass "pass:$KS_PASS" --key-pass "pass:$KEY_PASS" \
  --ks-key-alias "$KEY_ALIAS" --out "$OUT" "$TMP"
rm -f "$TMP"
