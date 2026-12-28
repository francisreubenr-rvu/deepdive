# DeepDive

A native macOS public-research workbench derived from Fieldwork. Grok plans and ranks research workers, Tavily retrieves public-source leads, and an isolated OpenCode process accepts only models whose live catalog prices are zero. Explicitly authorized Grok fallback is available when free workers cannot finish. The research brief chatbox allows focused instructions, and dossiers preserve factual findings separately from hypothetical Guesstimate scenarios.

## Getting started

The tested 1.0 disk image is for Apple Silicon, macOS 13 or later. It includes CPython and OpenCode and requires neither Codex nor a ChatGPT account. The local build was Apple Development signed and **not notarized**; a fresh build's signing status depends on available signing identity. See [installation instructions and release verification](DeepDive-Install-and-Release-Guide.md).

In the app, enter your own xAI (Grok API) and Tavily API keys in native Settings. Keys are stored separately in Keychain. Review the per-run limits and provider consent before starting research. Grok and Tavily may consume paid credits; the OpenCode worker is restricted to catalog-confirmed zero-cost models. Call limits are not dollar limits.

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
python3 tests/test_deepdive.py
```

The 12 deterministic policy/integration tests use synthetic sources and providers, including model pricing gates, capacity switching, shared quotas, fallback authorization, request cap enforcement and source binding. They do not consume live credits.

The previous browser walkthrough was run against the local synthetic fixture server. Its test source is in `qa/ui.mjs`. Install Playwright in this checkout (and Chromium via `npx playwright install chromium`), start the fixture server in an isolated local directory using synthetic keys, and set `DD_ORIGIN` to its printed loopback address before invoking `node qa/ui.mjs`. Full external Grok/Tavily success has not been validated with a recipient's own keys.

## Repository boundaries

No installed application, private Keychain material, original Fieldwork research, real reports, downloaded runtimes, or generated QA outputs are versioned. Upstream runtime licenses are included by the native packaging process. [Third-party notices](THIRD-PARTY-NOTICES.md).
