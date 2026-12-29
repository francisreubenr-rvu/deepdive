#!/bin/bash
# Report whether a built app and disk image are ready for Apple notarization, or already notarized.
# Reads local files and Apple's local tools only. It uploads nothing and changes nothing.
# Exit status: 0 notarized and stapled, 3 ready to submit, 1 not ready.
set -euo pipefail
APP="${1:?Usage: notarization_check.sh APP DMG}"; DMG="${2:?Usage: notarization_check.sh APP DMG}"
[[ -d "$APP" && -f "$DMG" ]] || { echo "Build first: ./build_native.sh --distribution" >&2; exit 1; }
problems=0
problem() { echo "NOT READY: $1" >&2; problems=$((problems+1)); }

# Every executable file needs a Developer ID signature with a secure timestamp and the hardened runtime.
signed() {
  local info; info="$(codesign -d --verbose=4 "$1" 2>&1)" || { problem "$1 is not signed."; return; }
  grep -q '^Authority=Developer ID Application: ' <<<"$info" || problem "$1 is not signed with a Developer ID Application certificate."
  grep -q '^Timestamp=' <<<"$info" || problem "$1 has no secure timestamp."
  if [[ "${2:-}" == code ]]; then
    grep -Eq '^CodeDirectory .*flags=0x[0-9a-f]+\([^)]*runtime' <<<"$info" || problem "$1 does not use the hardened runtime."
    if codesign -d --entitlements - --xml "$1" 2>/dev/null | grep -q 'com.apple.security.get-task-allow'; then problem "$1 allows debugging (get-task-allow)."; fi
  fi
}
codesign --verify --deep --strict "$APP" || problem "the app signature does not verify."
codesign --verify --strict "$DMG" || problem "the disk image signature does not verify."
count=0
while IFS= read -r -d '' file; do
  case "$(file -b "$file")" in Mach-O*) signed "$file" code; count=$((count+1));; esac
done < <(find "$APP" -type f -print0)
[[ "$count" -gt 0 ]] || problem "no executable code was found in the app."
signed "$DMG"
if [[ "$problems" -gt 0 ]]; then echo "$problems problem(s) found in $count executable files. Nothing was uploaded." >&2; exit 1; fi
echo "Signatures: $count executable files and the disk image carry a Developer ID, a secure timestamp and the hardened runtime."

if xcrun stapler validate -q "$DMG" >/dev/null 2>&1 && spctl --assess --type open --context context:primary-signature "$DMG" >/dev/null 2>&1; then
  echo "NOTARIZED: the ticket is stapled and Gatekeeper accepts the disk image."
  exit 0
fi
cat <<EOF
READY TO SUBMIT, not notarized yet. Submitting uploads the disk image to Apple, so it is left to you:
  xcrun notarytool submit "$DMG" --keychain-profile YOUR_PROFILE --wait
  xcrun stapler staple "$DMG"
  ./build_native.sh --notarization-check
EOF
exit 3
