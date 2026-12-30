# DeepDive

A native macOS public-research workbench derived from Fieldwork. You bring your own AI provider key: Groq, DeepSeek, OpenAI, Anthropic, Gemini or OpenRouter. Any one is enough. With several, a run uses them in the order you set and moves to the next when one cannot continue. Searches go to Tavily when you have a key for it, otherwise to the web search of a DeepSeek, OpenRouter, OpenAI or Anthropic key; without either, only the official website and the pages you list are read, and the report says so. Every fact in a report has to quote a page the run opened; code compares the quotation with that page and withholds the fact if it does not match. This compares text, so it shows where a fact comes from, not that the source is right. Free OpenCode models are optional and off by default, in an isolated process that accepts only models whose live catalog prices are zero. The research brief chatbox allows focused instructions, and dossiers preserve factual findings separately from hypothetical Guesstimate scenarios.

## Getting started

The 4.1 disk image is for Apple Silicon, macOS 13 or later. It includes CPython and OpenCode and requires neither Codex nor a ChatGPT account. The local build was Apple Development signed and **not notarized**; a fresh build's signing status depends on available signing identity. See [installation instructions and release verification](DeepDive-Install-and-Release-Guide.md).

In the app, paste a key for at least one provider in Settings, and a Tavily key if you want Tavily search. Each key is stored separately in Keychain; keys saved by earlier versions keep working. A Gemini key comes from [Google AI Studio](https://aistudio.google.com/apikey); new keys begin `AQ.`, and an older `AIza` key works only when restricted to the Gemini API. Keys limited to an Android app or a website, as made for Android or Firebase projects, are refused. Set the order, the models and the free-model switch in Workspace, Providers, where each key can be tested with a request that spends no tokens. Review the limits and the provider names in the consent line before starting research. A run may make up to 12 AI calls by default (1 to 20). Providers and Tavily may charge; call limits are not dollar limits. Some free OpenCode models may keep what you type and use it to improve the model, so do not enter anything confidential while they are on; [OpenCode lists what each one does](https://opencode.ai/docs/zen). Two setups have been tested live, each with a full competitor report: DeepSeek with only its own key, and Gemini with Tavily. The other providers have been tested only against local stand-ins built from their documentation.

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

## Repository boundaries

No installed application, private Keychain material, original Fieldwork research, real reports, downloaded runtimes, or generated QA outputs are versioned. Upstream runtime licenses are included by the native packaging process. [Third-party notices](THIRD-PARTY-NOTICES.md).
