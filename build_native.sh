#!/bin/bash
# Native build for the current architecture. No installation, publishing, keys or live research.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
MODE="${1:-release}"
case "$MODE" in release|--distribution|--app-only|--check-backend|--smoke|--fetch-runtime|--notarization-check) ;; *) echo "Usage: ./build_native.sh [--fetch-runtime|--app-only|--check-backend|--smoke|--distribution|--notarization-check]" >&2; exit 2;; esac
if [ "$(uname -s)" != Darwin ]; then echo "Requires macOS, Swift/Xcode command line tools and a GUI session for --smoke." >&2; exit 2; fi
OUT="$ROOT/build"
if [[ "$MODE" == --fetch-runtime ]]; then
  python3 "$ROOT/native/bundle_runtime.py" --cache "$OUT/runtime-cache" --fetch
  exec python3 "$ROOT/native/bundle_opencode.py" --cache "$OUT/runtime-cache" --fetch
fi
if [[ "$MODE" == --notarization-check ]]; then
  exec /bin/bash "$ROOT/native/notarization_check.sh" "$OUT/DeepDive.app" "$OUT/DeepDive.dmg"
fi
if [[ "$MODE" == --distribution ]]; then python3 "$ROOT/native/distribution_asset_audit.py" --source "$ROOT" --mode public; fi
mkdir -p "$OUT"
TMP="$(mktemp -d "$OUT/.native-XXXXXXXX")" || exit 1
trap 'rm -rf -- "$TMP"' EXIT
ARCH="$(uname -m)"
APP="$TMP/DeepDive.app"
RES="$APP/Contents/Resources"; BIN="$APP/Contents/MacOS"
mkdir -p "$RES/backend" "$BIN"
install -m 644 "$ROOT/native/Info.plist" "$APP/Contents/Info.plist"
python3 "$ROOT/native/bundle_runtime.py" --cache "$OUT/runtime-cache" --dest "$RES/Runtime" --arch "$ARCH"
DEFINES=()
if [[ "$MODE" == --smoke ]]; then
  DEFINES=(-D FIELDWORK_SMOKE)
  /usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier in.francisreuben.fieldwork.native-fixture" "$APP/Contents/Info.plist"
  /usr/libexec/PlistBuddy -c "Set :CFBundleDisplayName DeepDive QA" "$APP/Contents/Info.plist"
  cat > "$RES/backend/workbench.py" <<'PY'
import http.server, os, pathlib, signal, threading
from urllib.parse import urlsplit
root=pathlib.Path(os.environ['DEEPDIVE_DATA_DIR'])
assert root.name == 'isolated-smoke'
class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        body=b'<html><title>Native</title><body><h1 id="fixture">DeepDive native fixture</h1><p><a id="source" target="_blank" href="https://example.org/">Source</a></p><p><a id="export" href="/api/example">Export</a></p></body></html>'
        self.send_response(200); self.send_header('Content-Type','text/html'); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
srv=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
def stop(sig,frame):
    (root/'sigterm-ok').write_text('ok')
    threading.Thread(target=srv.shutdown,daemon=True).start()
signal.signal(signal.SIGTERM,stop)
(root/'port').write_text(str(srv.server_port))
(root/'engine-pid').write_text(str(os.getpid()))
print('FIELDWORK_READY '+str(srv.server_port),flush=True)
srv.serve_forever();srv.server_close()
PY
else
  python3 "$ROOT/native/bundle_resources.py" "$ROOT/backend" "$RES/backend"
  python3 "$ROOT/native/bundle_opencode.py" --cache "$OUT/runtime-cache" --dest "$RES/OpenCode" --arch "$ARCH"
fi
# macOS Bash 3.2 complains about an empty array under nounset.
if [[ "$MODE" == --smoke ]]; then
  xcrun swiftc -swift-version 5 -O -target "$ARCH-apple-macos13.0" "${DEFINES[@]}" "$ROOT/native/App.swift" -o "$BIN/DeepDive"
else
  xcrun swiftc -swift-version 5 -O -target "$ARCH-apple-macos13.0" "$ROOT/native/App.swift" -o "$BIN/DeepDive"
fi
xcrun swift "$ROOT/native/Icon.swift" "$TMP/icon.png"
SET="$TMP/DeepDive.iconset"; mkdir -p "$SET"
for sz in 16 32 128 256 512; do
  sips -z "$sz" "$sz" "$TMP/icon.png" --out "$SET/icon_${sz}x${sz}.png" >/dev/null
  sips -z "$((sz*2))" "$((sz*2))" "$TMP/icon.png" --out "$SET/icon_${sz}x${sz}@2x.png" >/dev/null
done
iconutil -c icns -o "$RES/DeepDive.icns" "$SET"
SIGN="-"; SIGNLABEL="ad-hoc (local use only)"
if [[ "$MODE" != --fetch-runtime ]]; then
  if IDENTITIES="$(security find-identity -v -p codesigning 2>/dev/null)"; then
    IDENT="$(printf '%s\n' "$IDENTITIES" | awk '/"Developer ID Application: /{print $2;exit}')"
    [[ -n "$IDENT" ]] || IDENT="$(printf '%s\n' "$IDENTITIES" | awk '/"Apple Development: /{print $2;exit}')"
    if [[ -n "$IDENT" ]]; then
       SIGN="$IDENT"
       SIGNLABEL="$(printf '%s\n' "$IDENTITIES" | awk -v id="$IDENT" '$2==id {split($0,p,"\"");print p[2];exit}')"
    fi
  fi
fi
STAMP=--timestamp=none
if [[ "$MODE" == --distribution ]]; then
  if [[ "$SIGNLABEL" != "Developer ID Application: "* ]]; then echo "Distribution requires a valid existing Developer ID Application identity; no upload performed." >&2; exit 1; fi
  STAMP=--timestamp
fi
# Sign every bundled native Mach-O before sealing the outer app. Don't recursively sign
# unknown inputs. All executables/libraries are from the pinned runtime file manifest.
while IFS= read -r -d '' binary; do
  if [[ "$SIGN" == "-" ]]; then
    # Ad-hoc signature has no Team ID, so macOS cannot use same-team library
    # validation for CPython extension modules. This lane is strictly local/non-notarizable.
    # No system setting or runtime exception entitlement is applied.
    codesign --force --sign - --timestamp=none "$binary" 2>"$TMP/codesign.err" || { cat "$TMP/codesign.err" >&2; exit 1; }
  else
    codesign --force --sign "$SIGN" --options runtime "$STAMP" "$binary" 2>"$TMP/codesign.err" || { cat "$TMP/codesign.err" >&2; exit 1; }
  fi
  codesign --verify --strict "$binary"
done < <(find "$RES/Runtime" -type f \( -name '*.so' -o -name '*.dylib' -o -path '*/bin/python3' \) -print0)
if [[ -x "$RES/OpenCode/opencode" ]]; then
  # Pinned by SHA-256 and already signed, hardened and timestamped by its publisher. Keep that signature.
  codesign --verify --strict -R='anchor apple generic and certificate leaf[subject.OU] = "5NZ4Q7NXJ4"' "$RES/OpenCode/opencode"
  "$RES/OpenCode/opencode" --version
fi
codesign --force --sign "$SIGN" --options runtime "$STAMP" "$APP"
codesign --verify --deep --strict "$APP"
mkdir "$TMP/isolated-home"
env -i HOME="$TMP/isolated-home" PATH=/usr/bin:/bin SSL_CERT_FILE=/etc/ssl/cert.pem "$RES/Runtime/bin/python3" -I -B "$ROOT/tests/check_bundled_runtime.py"
plutil -lint "$APP/Contents/Info.plist"
if [[ "$MODE" != --smoke ]]; then python3 "$ROOT/tests/check_packaged_backend.py" "$RES"; fi
if [[ "$MODE" == --smoke ]]; then
  TEST="$TMP/isolated-smoke"; mkdir "$TEST"
  FIELDWORK_SMOKE_DIR="$TEST" "$BIN/DeepDive" >/dev/null 2>"$TMP/stderr" &
  pid=$!
  for i in {1..180}; do kill -0 "$pid" 2>/dev/null || break; sleep 0.25; done
  if kill -0 "$pid" 2>/dev/null; then
    kill -TERM "$pid" 2>/dev/null || true
    if [[ -f "$TEST/engine-pid" ]]; then kill -TERM "$(cat "$TEST/engine-pid")" 2>/dev/null || true; fi
    echo "Native smoke timeout; test files: $(ls "$TEST" | tr '\n' ' ')"; exit 1
  fi
  wait "$pid"
  for check in web-ok sigterm-ok; do if [[ ! -s "$TEST/$check" ]]; then echo "Native smoke failed: $check; $(cat "$TEST/reason" 2>/dev/null || true)" >&2; exit 1; fi; done
  if curl --noproxy '*' --max-time 2 -sS "http://127.0.0.1:$(cat "$TEST/port")/" >/dev/null 2>&1; then echo "Fixture server survived application exit!" >&2; exit 1; fi
  codesign --verify --deep --strict --verbose=2 "$APP"
  V="$TMP/test-volume"; M="$TMP/test-mount"
  mkdir "$V" "$M"; ditto --norsrc "$APP" "$V/DeepDive.app"; ln -s /Applications "$V/Applications"
  hdiutil create -quiet -volname "DeepDive QA Fixture" -srcfolder "$V" -fs HFS+ -format UDZO "$TMP/Fixture.dmg"
  hdiutil verify -quiet "$TMP/Fixture.dmg"
  hdiutil attach -quiet -readonly -nobrowse -mountpoint "$M" "$TMP/Fixture.dmg"
  checked=0
  if [[ "$(readlink "$M/Applications")" == "/Applications" ]] && codesign --verify --deep --strict --verbose=2 "$M/DeepDive.app"; then checked=1; fi
  hdiutil detach -quiet "$M"
  [[ "$checked" == 1 ]] || { echo "Mounted fixture image did not verify." >&2; exit 1; }
  echo "PASS native WKWebView: loopback fixture, trusted mouse links, rejected scripted links, SIGTERM and closed port. Signed test app + drag-install link verified on a mounted DMG. No research."
  exit 0
fi
if [[ "$MODE" == --check-backend ]]; then
  codesign --verify --deep --strict --verbose=2 "$APP"
  echo "PASS actual backend in throwaway signed app; no final build or installation changed."
  exit 0
fi
if [[ "$MODE" == release || "$MODE" == --distribution ]]; then
  VOL="$TMP/volume"; mkdir "$VOL"; ditto --norsrc "$APP" "$VOL/DeepDive.app"; ln -s /Applications "$VOL/Applications"
  install -m 644 "$ROOT/native/Start here.html" "$VOL/Start here.html"
  hdiutil create -quiet -volname "DeepDive" -srcfolder "$VOL" -fs HFS+ -format UDZO "$TMP/DeepDive.dmg"
  codesign --force --sign "$SIGN" "$STAMP" "$TMP/DeepDive.dmg"
  codesign --verify --strict "$TMP/DeepDive.dmg"; hdiutil verify -quiet "$TMP/DeepDive.dmg"
fi
# Replace only build output from this project; leave Applications and any previous release intact until build verifies.
if [[ -e "$OUT/DeepDive.app" ]]; then mv "$OUT/DeepDive.app" "$TMP/previous.app"; fi
mv "$APP" "$OUT/DeepDive.app"
if [[ "$MODE" == release || "$MODE" == --distribution ]]; then
  mv -f "$TMP/DeepDive.dmg" "$OUT/DeepDive.dmg"
  shasum -a 256 "$OUT/DeepDive.dmg"
fi
printf 'DeepDive.app signed: %s\nArchitecture: %s, macOS 13+; CPython 3.12.16 bundled. Not notarized.\n' "$SIGNLABEL" "$ARCH"
