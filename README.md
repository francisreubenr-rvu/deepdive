<div align="center">

<img src="docs/images/icon.png" width="112" alt="DeepDive app icon">

# DeepDive

**Company and market research on your Mac, with every fact tied to a quote from its source.**

[Install](#install) · [Get your keys](#get-your-keys) · [What you get](#what-you-get) · [Privacy](#privacy) · [For developers](#for-developers)

<img src="docs/images/research.webp" width="860" alt="The DeepDive research screen: choose company, lead magnets, market size or technical research, name the subject, and approve the run">

</div>

Name a company or a topic. DeepDive searches the web, opens the pages it finds, and writes a report from what those pages say. You bring your own AI key, and you approve the limits before each run.

## What you get

### Reports that open with the picture

3D charts show what is known, what is estimated and what is missing. Every chart has a table of its exact values.

<img src="docs/images/report.webp" width="860" alt="A report on Linear, opening with a 3D chart of which facts were found for six companies">

### Facts you can trace

Each fact quotes a page the run opened. DeepDive compares the quote with that page and withholds the fact if they do not match.

<img src="docs/images/evidence.webp" width="860" alt="Facts about Linear, each with the highlighted quote and a link to its source page">

This shows where a fact comes from, not that the source is right. Open the source before you rely on something important.

### Four kinds of research

| Type | What the report covers |
|---|---|
| **Company** | The company, its competitors, reported money figures, keywords and themes |
| **Lead magnets** | Ideas for useful free content that attracts the right people |
| **Market size** | Ranges for the market, with the assumptions behind them |
| **Technical** | How something is built, its limits, security and running costs |

### Ready to share

- **Export as PDF**, or as a presentation, Markdown or JSON.
- **Guesstimate mode** models what the evidence leaves open, such as a likely contract size. It stays separate, so the report itself never changes.

## Install

You need a Mac with an Apple chip (M1 or later) and macOS 13 or later.

1. Open `DeepDive.dmg` and drag **DeepDive** onto **Applications**. The disk image also holds **Start here.html**, a step-by-step setup guide.
2. Open DeepDive. The first time, macOS says it cannot check the app, because this build is not notarized by Apple. Click **Done**.
3. Open **System Settings**, then **Privacy & Security**, and click **Open Anyway** next to DeepDive.

Do this only if the file came straight from someone you know. If macOS says the app contains malware, stop. A work Mac may not allow it.

## Get your keys

One AI key is enough to start. The free route is Gemini to write and Tavily to search:

1. Get a Gemini key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey).
2. Get a Tavily key at [app.tavily.com](https://app.tavily.com).
3. In DeepDive, open **Settings**, add both keys, then click **Reopen DeepDive now**.

| Provider | Searches the web itself | Full report tried live |
|---|---|---|
| [Gemini](https://aistudio.google.com/apikey) | No, add a Tavily key | Yes, with Tavily |
| [DeepSeek](https://platform.deepseek.com/api_keys) | Yes | Yes |
| [Groq](https://console.groq.com/keys) | No, add a Tavily key | Not yet |
| [OpenAI](https://platform.openai.com/api-keys) | Yes | Not yet |
| [Anthropic](https://platform.claude.com/settings/keys) | Yes | Not yet |
| [OpenRouter](https://openrouter.ai/settings/keys) | Yes | Not yet |

With several keys, DeepDive uses them in the order you set and moves to the next when one cannot continue.

## Privacy

- **Keys** stay in your Mac's Keychain. Each is sent only to the service it belongs to.
- **Reports** are stored on your Mac.
- **What is sent:** your research brief and excerpts from public pages go to the providers named on the approval line. Do not enter anything confidential. On Gemini's free plan, Google may use what is sent to improve its products.
- **Cost:** a run makes up to 12 AI calls and 8 web searches unless you change the limits. These limit requests, not money, so set a spending limit with each paid provider.

## For developers

| Read | For |
|---|---|
| [Developing DeepDive](docs/development.md) | Building, testing, signing and notarizing |
| [Install and release guide](DeepDive-Install-and-Release-Guide.md) | How routing, search and limits work, and the checks on the current build |
| [Design system](DESIGN.md) | Colors, type, layout and charts |
| [Third-party notices](THIRD-PARTY-NOTICES.md) | Bundled software and its licenses |

```sh
./build_native.sh --fetch-runtime
./build_native.sh release
python3 -m unittest discover -s tests
```
