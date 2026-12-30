# Developing DeepDive

How to build, test and package the app. For what it does and how to install it, see the [README](../README.md).

## Build from source

Requires macOS with Xcode Command Line Tools and build Python (3.14+ or a compatible Python with `zstd` available). No API keys are needed to build. `--fetch-runtime` downloads the pinned CPython and OpenCode v2.5.1 release archives and checks their size and SHA-256; nothing else downloads anything. The build packages a fixed list of resources, excluding user data.

```sh
./build_native.sh --fetch-runtime
./build_native.sh release
```

The resulting app and disk image are in the ignored `build/` directory. OpenCode is always bundled and keeps the signature of its publisher. The local release path does not notarize or publish the image.

Other modes: `--smoke` builds a throwaway app and tests its window, links, Settings and shutdown; `--check-backend` tests the packaged backend; `--app-only` skips the disk image.

### Public distribution

This needs a paid Apple Developer account with a Developer ID Application certificate in your keychain.

```sh
./build_native.sh --distribution          # audits the sources, signs with Developer ID, uploads nothing
./build_native.sh --notarization-check    # says what is missing, or how to submit
xcrun notarytool submit build/DeepDive.dmg --keychain-profile YOUR_PROFILE --wait
xcrun stapler staple build/DeepDive.dmg
./build_native.sh --notarization-check    # exits 0 once the image is notarized and stapled
```

`xcrun notarytool store-credentials YOUR_PROFILE` creates the profile once. Submitting uploads the image to Apple, so no script here does it.

## Tests

```sh
python3 -m unittest discover -s tests
python3 backend/skill/scripts/validate_dossier.py --self-test
```

They need no keys, no network and no Mac, and spend no credits: sources, providers and Apple's tools are stand-ins. `test_deepdive.py` runs the real local server from request to report; the others cover the fact check, the page reader, the two search rounds, each provider's request and answer shape, routing after failures, pacing, sectioned reports and repairs, exports and the tools around a report, and the build scripts. `node tests/ui.mjs` checks the claim-check form and how an older run is shown. Building, signing and notarizing still have to be checked on a Mac.

GitHub runs all of this on every pull request, together with the formatting checks (`ruff format`, `ruff check` and `prettier`, settings in the repository). When the native code changes, a Mac there also checks that the app compiles. It does not build, sign or open it.

The previous browser walkthrough was run against the local synthetic fixture server. Its test source is in `qa/ui.mjs`. Install Playwright in this checkout (and Chromium via `npx playwright install chromium`), start the fixture server in an isolated local directory using synthetic keys, and set `DD_ORIGIN` to its printed loopback address before invoking `node qa/ui.mjs`. It makes no provider requests.

## What is not in the repository

No installed application, private Keychain material, original Fieldwork research, whole reports, downloaded runtimes, or generated QA outputs are versioned. Upstream runtime licenses are included by the native packaging process. [Third-party notices](../THIRD-PARTY-NOTICES.md).

The README screenshots show a real report on Linear, made from public pages.
