# DeepDive 4.1
## Standalone macOS research workbench

Built as a separate variant of Fieldwork 2.9. The disk image contains the native app, CPython 3.12.16 and OpenCode 2.5.1. No Codex, ChatGPT sign-in, Homebrew, terminal setup, or personal Fieldwork data is required.

**Compatibility:** Apple Silicon (M-series), macOS 13 or later. This build is arm64, not an Intel build. It is Apple Development signed and its signature and disk image were verified. It is not notarized (Gatekeeper assessment rejected it); the recipient should use macOS's normal per-app approval process if offered, not disable Gatekeeper or other system protections. If their managed Mac blocks unnotarized applications, a Developer ID–signed/notarized release is required.

For a teammate, the disk image also holds **Start here.html**: a short setup guide that covers installing and getting free Gemini and Tavily keys.

## First launch
1. Open `DeepDive.dmg`, drag DeepDive into Applications, and eject the disk image.
2. Open DeepDive. If macOS presents an unverified-developer warning, inspect the publisher and use the individual app's Open Anyway option in System Settings → Privacy & Security if offered and permitted. Do not override an unexpected malware warning.
3. In DeepDive → Settings, paste **your own** key for at least one AI provider: Groq (https://console.groq.com/keys), DeepSeek (https://platform.deepseek.com/api_keys), OpenAI (https://platform.openai.com/api-keys), Anthropic (https://platform.claude.com/settings/keys), Gemini (https://aistudio.google.com/apikey) or OpenRouter (https://openrouter.ai/settings/keys). A Tavily key from https://app.tavily.com/ is optional. Save, then quit and reopen DeepDive.
4. In Workspace → Providers, order the providers, turn them on or off, pick a model for each and test each key. Set plans and spending limits with each provider. A key is not proof of free credits or prepaid balance, and the app does not inspect balances.
5. Choose a research type, enter the topic/company and optional official website, and use the Research brief chatbox to add precise instructions. You can also list up to ten public HTTPS pages to read. The instructions are supplied to the planner and report writer, stored with the run and included in the report.
6. Review the limits and the providers named in the consent line, approve, and run research. The progress view displays each stage, route outcome and request count. Saved reports retain citations, report exports and the separate Guesstimate overlay.

## Setup, routing, billing and limits

| Provider | Default model | Built-in web search used by DeepDive |
|---|---|---|
| Groq | openai/gpt-oss-120b | no |
| DeepSeek | deepseek-flash | yes |
| OpenAI | gpt-6.3-astra | yes |
| Anthropic | claude-sonnet-5-6 | yes (your organization must allow web search) |
| Gemini | gemini-helium | no |
| OpenRouter | openrouter/auto | yes |

- **Keys** stay in this Mac's Keychain and are passed to the local engine at launch. Each is sent only to its own provider's fixed address. They do not enter prompts, OpenCode's environment, settings files or exported reports. The provider order and models are saved in `providers.json` in the data folder; it holds no keys.
- **Routing.** A run records your enabled providers that have keys, in your order. Planning and writing walk that list. A rejected key, an empty balance, an unknown model or a rate limit longer than two minutes drops that provider for the rest of the run. After any other failure the next provider is tried. A request that may have been billed (a server error, a dropped or timed-out connection) is never sent to the same provider again, and the routing receipt says it may have been billed; the next provider may then be asked, under the same approval. A short rate limit is waited for only when no other provider is left. A report answer that fails the checks gets one repair from the same provider, then goes to the next.
- **Search.** Tavily is used when its key is saved: basic searches, one credit each at the time of writing. Otherwise one request to a DeepSeek, OpenRouter, OpenAI or Anthropic key carries a round's queries. It counts as one AI call, and its queries count against the search limit; the provider may run more searches than asked (DeepSeek offers no limit) and the count then shows them. Anthropic, OpenAI and OpenRouter may charge for each search on top of tokens; DeepSeek bills tokens only. Search results are leads: DeepDive opens every page itself and only opened pages count as evidence. The model's own words from a search are thrown away. With no search available, a run reads only the official website and the pages you list, the report is marked partial and says why, and with neither of those the run is refused before it starts.
- **Writing.** A provider without a per-minute limit is asked for the whole report in one request. Groq's free tier allows 8,000 tokens a minute until its response says otherwise, so DeepDive paces its calls and writes in sections (eight for a competitor report; one for each part of a specialist report, with claims checked two at a time and a final summary). Each section is checked as it arrives. If a provider stops midway, the next one writes the remaining sections; what was accepted is kept. A sectioned report at 8,000 tokens a minute takes roughly 8 to 12 minutes, most of it waiting, and Groq's free daily token allowance covers only a few such reports.
- **Limits** for each run: 12 AI calls (1 to 20), 8 web searches, 10 free-model attempts when free models are on, 24 pages opened. Planning may write up to 1,600 output tokens, a whole report up to 20,000 and a section up to 3,200. Where a model reasons before answering, plans and sections may use up to 4,000 more, and a whole report between 4,000 and 44,000 more depending on the provider (DeepSeek has the most). If a whole report still runs out of room, it is written in sections instead. These are request limits, not a dollar cap. Set account and daily limits with each provider.
- **Free OpenCode models** are off unless you turn them on. When on, they are tried first for writing, as before: the bundled CLI runs in an isolated temporary workspace without accounts, plugins, credentials or shell tools, and each model's zero price is checked against the live catalog. **Some of them may keep what you type and use it to improve the model.** OpenCode lists what each one does at https://opencode.ai/docs/zen.
- **Privacy.** Public-source excerpts and instructions are sent to the providers named in the consent line. Do not include confidential or private information in the brief. User data, report history and Keychain entries are separate from Fieldwork.
- **Tried live.** On 29 December 2026 DeepSeek alone, with its own web search, wrote full competitor reports, the last in five AI calls. On 30 December 2026 Gemini, with Tavily for search, wrote a full competitor report in three AI calls and 12 searches. Groq, OpenAI, Anthropic and OpenRouter follow their documentation and are tested against local stand-ins only.

## Features and boundaries
Every company and specialist report opens with 3D charts drawn from its own records, each with a table of values. **Export as PDF** saves the report as a file.

Retains competitor, technical, lead-magnet and market-sizing report templates, source-linked factual dossiers, evidence review, manual public source retrieval, intelligence, versioned playbooks, charts, Guesstimate separation and native report export. Batch inference, previous paid DeepSeek synthesis, and pre-existing personal research examples are intentionally not available in this first standalone variant; they have not been silently routed through another paid provider. Research Director is hidden: it read facts by matching sentence patterns and missed most ordinary sentences. `SHOW_DIRECTOR` in `backend/workbench.py` brings it back, and saved investigations are kept. The underlying research and financial observations still need human verification.

## Verification receipt
Version 4.1.1. Disk image built on 30 December 2026 from commit b5f26e7. It differs from 4.1.0 only in how Guesstimate reads a reported month that shares a sentence with a forecast. Rows marked 4.1.0 were not repeated.

| Check | Result |
|---|---|
| SHA-256 of DeepDive.dmg | `28fe0a4003f2e00579b1956aeb3f2753c1994a76034ed8bf95203d88284d45f1` |
| Disk image and app signature | Valid. Signed with an Apple Development certificate, not notarized, so macOS asks for approval on first opening |
| Packaged engine in an empty home folder | Starts with no keys, no earlier reports and only the DeepDive engine |
| Installed app (4.1.0) | Opens; three saved reports show their charts and the export button |
| PDF writer in the app (4.1.0) | Wrote a company report with Guesstimate (38 pages), and technical and market size test reports |
| First launch (4.1.0) | No keys, a made-up key and no internet each show what is wrong and what to do next |
| Personal data | No keys, reports or home folder paths in the image. The signature carries the Apple ID email of its certificate |
| Link clicks, Settings and window test (`--smoke`) | Pass on a signed test build from the same code, with the screen unlocked: source links, and saving, replacing and removing test keys |
| Export as PDF (4.1.0) | The button in the installed app opens the save window and wrote a 33-page report with its charts |
| Live report (4.1.0) | Gemini with Tavily wrote a full company report in three AI calls and six searches. All 13 quotations match the saved pages |
| Guesstimate on that report | The engine in this image offers the reported month and the lab count, and works out a range for each lab |

## Provider references
- OpenCode model list and price metadata: https://opencode.ai/docs/console/api/models/
- OpenCode CLI isolation: https://opencode.ai/docs/cli/
- OpenCode free models available through its CLI: https://opencode.ai/docs/console/api/inference/
- Groq chat completions API: https://console.groq.com/docs/api-reference#chat-create
- DeepSeek chat completions and web tools: https://api-docs.deepseek.com/api/create-chat-completion, https://api-docs.deepseek.com/guides/web_tools.md
- OpenAI reasoning and web search: https://developers.openai.com/api/docs/guides/reasoning, https://developers.openai.com/api/docs/guides/tools-web-search
- Anthropic Messages errors and web search: https://platform.claude.com/docs/en/api/errors, https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool
- Gemini OpenAI compatibility: https://aistudio.google.com/docs/openai
- OpenRouter web search and key check: https://openrouter.ai/docs/guides/features/server-tools/web-search, https://openrouter.ai/docs/api/api-reference/api-keys/get-current-api-key
- Tavily basic search: https://docs.tavily.com/documentation/api-reference/endpoint/search
