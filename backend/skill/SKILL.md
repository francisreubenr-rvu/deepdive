---
name: competitor-breakdown
description: Deep-research one or more B2B companies and five relevant competitors using public web evidence. Produce a verified company comparison, competitor positioning keywords and actual signature-video observations, plus evidence-grounded founder video concepts and awareness themes. Use for competitor breakdowns or the fast research stage of a marketing strategy. Do not run the separate lead-magnet collection pipeline.
---

# Competitor Breakdown — fast research pipeline

## Mission and boundary

Take a company name or list and turn it into a repeatable evidence-backed competitor dossier. The AI agent performs research and synthesis; the human verifies exceptions and approves claims. Do not delegate hours of manual research back to the requester.

Two independent pipelines exist. **Run Pipeline B only by default.**

- **Pipeline A: five lead magnets (DEFERRED).** Extract main-media/resource assets, analyze their substance, then create five lead-magnet recommendations. This is a separate, longer task and must not be started by this skill. Do not generate placeholder magnets, download competitors' asset libraries, or gate Pipeline B on Pipeline A.
- **Pipeline B: competitor breakdown (ACTIVE).** Entity and buyer scope → five matched competitors → web evidence → company data/positioning terms/observed social and signature videos → proposed signature concepts/awareness campaign themes → evidence review → dossier. Return a small scope-and-evidence handoff for Pipeline A, not magnet research.

## Inputs

Required: target company name or a list. Optional: official website, country/market, offering, ICP (ideal customer profile), known peers, time window and as-of date. Verify company identity first; if a name maps to genuinely different companies, resolve from supplied context or ask one question. Infer a missing ICP/geography from the target's actual offering, clearly label it inferred and flag for supervisor confirmation. Default to five competitors and the latest 90 calendar days ending on the recorded as-of date for social sampling (not company financial history).

Process list entries independently; deduplicate true identical legal entities, not distinct subsidiaries. Keep one folder/report per company. Start with one company, then a small batch before a large list. No bulk private-data collection, no sign-in or CAPTCHA circumvention, no outreach, and no publishing.

## Execute Pipeline B

1. **Resolve scope:** official domain and legal/operating entity, product/service, buyer, industry, geography. Explain in plain English with one clearly labeled example. Keep historical facts separate from current facts. 
2. **Research five matched peers:** compare buyer, offering overlap, and market served before selecting. Prefer actual direct competitors to famous adjacent firms. Rank by transparent relevance (see [research protocol](references/research-protocol.md)), not by search order, unverified market share, or social follower count. Include a separate target row plus five peers; show fewer if five cannot be verified.
3. **Dispatch deep research:** if delegation is available and authorized, assign a read-only deep-research agent the exact scope, protocol, output contract and access boundaries. Otherwise perform the same public-source research yourself. Reuse its evidence ledger, independently open consequential sources, and challenge unsupported assertions. Use the model/effort the requester authorized. Search official company sites, filings, credible public registries, official LinkedIn/YouTube and other accessible brand channels. Record source links, dates, what they actually establish, and coverage gaps. Do not treat search snippets as full evidence.
4. **Extract company data:** website and LinkedIn where verified, founder name and mini-bio, established/incorporated date (label type), headcount, customer/user/reach measure with unit, annual revenue with period/currency, equity funding with time period. Record verified, estimated, or unknown field-by-field. A numeric range is acceptable only with traceable inputs, formula, period, assumptions, units and confidence. Do not turn parent/group debt, marketing figures, unaudited directory estimates or historical enrollees into current entity revenue, funding or users. Unknown is better than invented precision.
5. **Positioning and social evidence:** for each peer and target, collect 3–5 observed positioning terms with source IDs; label normalized terms as inferences. **Public posts and videos are optional.** Most sit behind a sign-in, so include them only when an opened source shows them, leave the lists empty otherwise, and never mark a report partial for their absence. Where they are available, sample up to five of the latest eligible original posts on each peer's principal public channel within the fixed window; retain dates, links, formats, audience, hooks, CTAs and visible engagement when available. Use the same window/ordering; do not cherry-pick. Collect up to three actual official founder, leadership, customer, expert or product videos per peer where publicly verifiable, with published title, speaker only if verifiable, date, link, and evidence of theme. Missing or inaccessible video is explicitly unknown, never “no video exists.” Do not download/copy media or invent transcripts. A podcast transcript or link post is not proof of a video. Metadata-only access supports title and attributed speaker, not content beats, visual style or performance.
6. **Synthesize:** select five target positioning keywords with evidence and buyer/funnel relevance (keyword recommendations, not claims of search volume). Propose **12 distinct signature video concepts** (10–12 acceptable), each a title plus a 2–3-line description of the topic, audience pain, and evidence/proof needed. Treat these as prospective founder speaking topics, not written scripts, invented testimonials, or work already produced. Use a separate list for observed competitor videos and five repeatable TOFU campaign themes where supported by social evidence. A proposed TOFU theme must cite a counted social-post row from the fixed window. Older examples or unrelated evidence can inform a hypothesis but do not complete the current audit. If evidence is thin, mark hypotheses. BOFU campaigns, lead magnets, scripts, and the dated calendar are downstream, not required.
7. **QA and checkpoint:** read [output contract](references/output-contract.md). Write dossier.md and dossier.json in the requested result directory. Run the included validator on dossier.json; repair structural errors and repeats. Review material claims against the original URLs and use independent critique where authorized. Explicitly mark partial coverage and pending proof; don't claim completeness simply because a validator passes. Include actual agent elapsed time, supervisor minutes if observed, correction log, and confidence. Don't claim a 10× speedup or measured 70% AI effort before measuring. Return the dossier and a short supervisor action list.

## Reproducible output

Read [output contract](references/output-contract.md) before generating structured output. Use the evidence identifiers as inline citations in the Markdown dossier and list URLs with each identifier. The same IDs appear in JSON. No invented citations.

```bash
python3 scripts/validate_dossier.py /path/to/dossier.json
python3 scripts/validate_dossier.py --self-test
```

A structurally valid partial report is useful; it must say why it is partial and what would resolve missing evidence. The script checks counts, references, field states, estimates and deferred-pipeline separation, not factual truth or internet access. A supervisor should be able to reproduce the sources, understand every assumption, and rerun only failed sections. When the later lead-magnet skill is requested, pass the handoff without repeating verified company research.
