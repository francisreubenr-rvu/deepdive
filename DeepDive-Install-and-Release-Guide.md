# DeepDive 1.0
## Standalone macOS research workbench

Built as a separate variant of Fieldwork 2.9. The disk image contains the native app, CPython 3.12.16 and OpenCode 2.5.1. No Codex, ChatGPT sign-in, Homebrew, terminal setup, or personal Fieldwork data is required.

**Compatibility:** Apple Silicon (M-series), macOS 13 or later. This build is arm64, not an Intel build. It is Apple Development signed and its signature and disk image were verified. It is not notarized (Gatekeeper assessment rejected it); the recipient should use macOS's normal per-app approval process if offered, not disable Gatekeeper or other system protections. If their managed Mac blocks unnotarized applications, a Developer ID–signed/notarized release is required.

## First launch
1. Open `DeepDive.dmg`, drag DeepDive into Applications, and eject the disk image.
2. Open DeepDive. If macOS presents an unverified-developer warning, inspect the publisher and use the individual app's Open Anyway option in System Settings → Privacy & Security if offered and permitted. Do not override an unexpected malware warning.
3. In DeepDive → Settings, paste **your own** Grok API key from https://console.x.ai/ and Tavily key from https://app.tavily.com/. Save both keys. Quit and reopen DeepDive.
4. Set an expenditure limit on the xAI console and stay within the Tavily allowance. A Grok API key is not proof of free credits or prepaid balance. Tavily's basic search consumes credits. The app does not inspect the provider's remaining balance.
5. Choose a research type, enter the topic/company and optional official website, and use the Research brief chatbox to add precise instructions. The instructions are supplied to the planner and report worker, stored with the run and included in the report.
6. Review the limits, keep Grok fallback enabled if wanted, approve provider use, and run research. The progress view displays each stage, worker attempt, route outcome and request count. Saved reports retain citations, report exports and the separate Guesstimate overlay.

## Routing and billing
- **Grok** plans public search queries, looks at the first pages, names the competitors and gaps they show, and spends the remaining searches on those. It also proposes an ordering of current free OpenCode model IDs. The router independently validates the proposed IDs; the LLM cannot authorize paid OpenCode models.
- **Tavily** performs bounded basic searches; original public pages are collected separately using the existing Fieldwork URL/SSRF, redirect and robots checks. Search snippets that cannot be corroborated by direct pages remain metadata, not observed facts.
- **OpenCode** uses its genuine bundled standalone CLI in an isolated temporary workspace, without inherited provider accounts, plugins, credentials or shell tools. Before each attempt the code verifies zero input, output and cache prices against the live public OpenCode catalog. Unknown prices and paid models are rejected. The worker is explicitly pinned to the accepted model.
- **Failover** switches on model-specific capacity errors, malformed outputs, validation failures or loss of eligibility. For a shared free-tier quota limit, DeepDive respects the provider's cooldown and uses the approved Grok fallback rather than repeatedly requesting a shared exhausted allowance. A denied or exhausted Grok allowance stops the run, without auto-top-up or paid OpenCode fallback. A Grok call may take up to 15 minutes. If it is cut off after it was sent, it is not sent again, because it may already have been billed. An answer that fails the report checks is returned once with the exact errors for repair.
- Default run limits: 8 Tavily basic searches, 10 free CLI worker attempts, 4 Grok API calls (planning and authorized fallback). Advanced limits are adjustable. A run that has room for it plans twice, so the usual number of Grok calls is two when a free model writes the report. The second planning call is made only when it leaves two calls for the fallback and its repair, or when no fallback is approved. Fewer than four searches run in one round. A run opens at most 24 pages, and the report writer reads the most relevant passages of each. Grok planning may write up to 1,600 output tokens per call and fallback synthesis up to 20,000. Grok also bills the reasoning it does before answering, which those limits do not cover; DeepDive asks for low reasoning effort when planning and medium when writing, on the models that accept the setting. The router generally uses fewer calls than the cap. These are request and response limits, not a guaranteed dollar cap. Account/day limits should be enforced at the providers.
- User data, report history and Keychain entries are separate from Fieldwork. Keys do not enter prompts, OpenCode's environment or exported reports. Public-source excerpts and instructions are sent to the named providers; do not include confidential or private information in the brief. **Some free OpenCode models may keep what you type and use it to improve the model.** OpenCode lists what each one does at https://opencode.ai/docs/zen.

## Features and boundaries
Retains competitor, technical, lead-magnet and market-sizing report templates, source-linked factual dossiers, evidence review, manual public source retrieval, Research Director, intelligence, versioned playbooks, charts, Guesstimate separation and native report export. Batch inference, previous paid DeepSeek synthesis, and pre-existing personal research examples are intentionally not available in this first standalone variant; they have not been silently routed through another paid provider. The underlying research and financial observations still need human verification.

## Verification receipt
- 12 deterministic policy and actual local HTTP integration tests passed: free-only price gate, unknown-priced/cache-priced rejection, model-specific switching, shared quota detection and retry interval, explicit fallback, fallback disabled, Grok request cap, source binding and legacy provider rejection.
- Browser walkthrough used synthetic provider responses: added two separate chat instructions, confirmed budget, started research through the real local HTTP API, opened the validated report, verified the brief, generated a PDF and native HTML snapshot, accessed the saved report, and checked 420/768/1280-pixel widths with no JavaScript runtime errors.
- Live public OpenCode catalog returned nine models that met the strict zero-price filter. Actual isolated CLI requests to three promoted free models reached OpenCode and received the service's free usage limit response. The application distinguishes that shared restriction from an individual model failure. Successful external completion was not observed on this Mac, so external Grok/Tavily end-to-end inference still requires the friend's own keys and an approved first run.
- Signed package backend and bundled interpreter/CLI checks passed in a clean temporary home with no prior reports or credentials. The DMG passed disk image verification; application signature and bundle identity were verified.
- SHA-256 of DeepDive.dmg: c2b05cd83b6de17290321f02ee4444a5169d8a2b935e18cdc637db266f2fe635

## Provider references
- OpenCode model list and price metadata: https://opencode.ai/docs/console/api/models/
- OpenCode CLI isolation: https://opencode.ai/docs/cli/
- OpenCode free models available through its CLI: https://opencode.ai/docs/console/api/inference/
- Grok Responses API: https://docs.x.ai/developers/rest-api-reference/inference/responses
- Tavily basic search: https://docs.tavily.com/documentation/api-reference/endpoint/search
