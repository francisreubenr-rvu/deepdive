# Handover for agents

Read this first. State on 30 December 2026: version 4.1.1 is released, no pull request was open when this was written, and the owner has paused work here. This repository is public, so keep private details out of commits, issues and pull requests.

## The product

DeepDive is a Mac app for people who research companies and markets and may have no coding tools. It reads public pages, writes a report, and shows the passage behind each fact. It began as a separate, shareable variant of Fieldwork, the owner's personal tool. Do not change Fieldwork or mix the two.

| Read | For |
|---|---|
| [README.md](README.md) | What it does, install, keys |
| [PRODUCT.md](PRODUCT.md) | Users and tone (inferred, not yet reviewed by the owner) |
| [DESIGN.md](DESIGN.md) | The cut-paper look. Read before any interface change |
| [docs/development.md](docs/development.md) | Build, test, distribute |
| [Install and release guide](DeepDive-Install-and-Release-Guide.md) | Routing, limits, billing, and what was checked on which build |

## The owner's rules

- No emojis and no em dashes anywhere, including commits and comments.
- No mock or placeholder data in the product, and no invented facts, numbers or test results. Synthetic data belongs only in tests.
- Fix the bug, do not rewrite the module. Few dependencies, no speculative features. The engine uses only Python's standard library.
- Keep replies and reports short. Prefer tables for comparisons and plans.
- Look at interface changes at desktop width and about 390 px before calling them done.
- No generic dark green, no purple glow, no motion unless asked.
- The provider is **Groq** (groq.com), never Grok or xAI.
- Never ask for a key in chat, print one, or commit one. The app keeps keys in the Mac's Keychain.
- Fetch before every push: other agents may be working here.

Ask the owner before you merge, publish a release, choose a licence, spend money, or start a live research run. Live runs use the owner's paid AI and search quota.

## Where things are

| Part | Files |
|---|---|
| Mac window, Keychain, PDF writer | `native/App.swift` |
| Local server and routes | `backend/server.py`, `backend/workbench.py` |
| A run, from plan to report | `backend/deepdive_engine.py`, `backend/sections.py`, `backend/pipelines.py` |
| AI providers and routing | `backend/providers.py` |
| Page reading and passages | `backend/retrieval.py`, `backend/passages.py` |
| Matching facts to quotations | `backend/factcheck.py` |
| Guesstimate | `backend/guesstimate.py`, `backend/guesstimate_flow.py`, `backend/gs_mapping.py`, `backend/public/guesstimate*.js` |
| Interface and 3D charts | `backend/public/app.js`, `backend/public/charts3d.js`, `backend/public/style.css` |
| Files allowed into the app | `native/bundle_resources.py` (add new files here) |
| Guide shipped in the disk image | `native/start-here.html` |

## How it got here

| Stage | What changed |
|---|---|
| Pull request 1 | Facts checked against the cited page; pages read the way a browser does; every build mode fixed |
| Pull request 2 | Six AI providers with the user's own keys; Groq replaced Grok; paced, sectioned reports; two search rounds; tests on every pull request |
| Pull request 3 | Cut-paper redesign; Gemini key saving fixed; streamed Gemini answers; 4.0.0 with a range per buyer first |
| Pull request 4 | 4.1.0: 3D charts in every report, PDF export, setup guide |
| Pull requests 5 and 6 | New README; 4.1.1, where Guesstimate uses a reported month that shares a sentence with a forecast |

## Decisions to keep

- **Code decides what is a fact.** A quotation must appear on the page it cites, or the fact is withheld. Search results and a model's own words are leads, not evidence.
- **Guesstimate stays apart from the report.** Turning it on never changes report text. It offers reported figures for the reader to accept and never applies them alone. Its result is labelled an estimate.
- **A reported figure is not a contract.** Working with a customer does not prove a paid deal. An example number in a request is never presented as sourced.
- **A forecast is never used as revenue.** `without_forecast` in `gs_mapping.py` drops only a forecast amount joined to the end of a sentence. It keeps the sentence refused when a condition, a denial or another amount follows.
- **A request that may have been billed is never sent to the same provider again.** The next provider may be asked under the same approval.
- **A bad detail should not cost the whole report.** Drop the detail, say so, and keep the rest.
- **Research Director is hidden** by `SHOW_DIRECTOR` in `backend/workbench.py`, because it missed most ordinary sentences.

## Checked and not checked

| Item | State |
|---|---|
| DeepSeek alone; Gemini with Tavily | Full live reports written |
| Groq, OpenAI, Anthropic, OpenRouter | Tested against local stand-ins only, no full live report |
| Guesstimate on a real report | Works on 4.1.1, using a report made with 4.1.0 |
| Guesstimate from a competitor's own figures | Tested on synthetic data, not proven on a live report |
| Technical, lead magnet and market size reports | Tested with synthetic data, no live run recorded |
| 4.1.1 disk image | Window test passed on a test build from the same code; signature valid; not notarized |
| Security scan (HawkScan) | Never run: no scanner or key was available |

## Known limits and next steps

These are open, not promised. Agree the order with the owner.

1. Notarize the app. It needs a paid Apple Developer account. Until then macOS makes each user approve the first opening.
2. Choose a licence. There is none, so others have no clear permission to reuse the code.
3. Prove the four untested providers, and competitor figures in Guesstimate, with approved live runs.
4. Many facts in live reports are still "unknown", often because sites refuse automated reading. Better source choice matters more than looser checks.
5. Intel Macs are not supported.

## Working here

```sh
python3 -B -m unittest discover -s tests
node tests/ui.mjs
python3 -B native/distribution_asset_audit.py --source . --mode public
uvx ruff@0.16.9 check . && uvx ruff@0.16.9 format --check .
npx --yes prettier@3.10.3 --check .
```

The tests need no keys, network or Mac. Cloud agents on Linux can run all of these, but cannot build, sign or open the app: say so in the pull request, and leave the window test and disk image to a Mac.

Things that cost time before:

- `DEEPDIVE_DATA_DIR` points the server at another data folder. Always use a temporary one. Real reports live in `~/Library/Application Support/DeepDive`: copy them, never edit them.
- `build_native.sh --smoke` clicks real windows, so the Mac's screen must be unlocked.
- The PDF writer accepts only a private folder named `DeepDive-PDF-XXXXXX` in the user's macOS temporary folder.
- When you ship a new build, raise both version numbers in `native/Info.plist`, then update the SHA-256 and receipt in the install guide. Mark checks you did not repeat with the version they were made on.
- Releases are tagged `vX.Y.Z` with `DeepDive.dmg` attached. Compare the uploaded SHA-256 with the tested image before publishing.

Keep this file current: update the state line, the tables and the next steps when you finish a piece of work.
