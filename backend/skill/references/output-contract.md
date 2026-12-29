# Output contract — competitor breakdown v1

Produce two files with common evidence IDs: **dossier.md** for humans and **dossier.json** for reproducible validation/handoff. The JSON is a minimal evidence ledger, not the whole research narrative. Markdown leads with buyer and offer, the target and peer comparison, patterns and actionable recommendations, gaps, then sources; link the direct URLs near claims.

## Human report order

1. Scope, source cut-off, ICP/geography (confirmed or inferred), status COMPLETE / PARTIAL.
2. Target company and plain-English offering example.
3. Five-peer relevance table and fields: site, LinkedIn, founder/mini-bio, founding/incorporation, headcount, users/reach, revenue, funding. Show value + date/period + confirmed/estimated/unknown. Do not conflate company and group.
4. Per-peer positioning terms, social audit sample and observed signature video table. Distinguish actual videos vs proposed concepts.
5. Five target keywords with buyer tie and funnel tags; 10–12 titled signature video concepts (2–3 lines each; no scripts); 5 TOFU campaign themes with a repeatable format and source-led rationale, explicitly note gaps/hypotheses.
6. Conclusions, coverage limitations, supervisor decisions, actual timing and corrections.
7. **Pipeline A handoff only**: company, buyer/geography, selected peers, official domains and evidence identifiers. State “deferred — not run.”

## JSON shape

Required keys and value conventions:

```text
schema_version: "1.0"
status: "complete" | "partial"
scope: {company, domain, geo, buyer, offer, scope_status:"confirmed"|"inferred", as_of:"YYYY-MM-DD", window_days:90}
evidence: [
  {id:"E001", url:"https://...", kind:"official_company"|"official_record"|"public_post"|"public_video"|"secondary",
   retrieved_on:"YYYY-MM-DD", observed_on:"YYYY-MM-DD" or null, observation:"copied exactly from the source",
   access:"observed"|"metadata"|"lead", publisher:"source owner", published_at:"YYYY-MM-DD"|"YYYY-MM"|"YYYY"|null, observed_at:"YYYY-MM-DD"|null}
]
target: {name, official_domain, overview, evidence_ids:[...], facts:{...}, positioning_terms:[...], commercial_observations:[...]}
peers: [{name, official_domain, overview, evidence_ids, fit:{buyer:0..2,offering:0..2,market:0..2,evidence_ids},
         facts:{...}, positioning_terms:[...], social_posts:[...] (optional), actual_videos:[...] (optional), coverage_note:"..." (optional)}]
keywords: [{term, buyer_reason, stage:"TOFU"|"MOFU"|"BOFU", evidence_ids, search_volume:"unknown" or measured with method, period, geographic scope and its own source IDs}]
signature_concepts: [{title, outline, audience, proof_needed, evidence_ids, status:"proposed"|"hypothesis"}]
tofu_themes: [{title, buyer_problem, repeatable_format, CTA, evidence_ids, status:"proposed"|"hypothesis"}]
gaps: ["explicit unavailable data / scope decisions / reasons"]
timing: {agent_minutes:number|null, supervisor_minutes:number|null, corrections:[...]}
lead_magnet_pipeline: {status:"deferred", handoff:{company, buyer, geo, peers:[{name,official_domain,evidence_ids}]}}
```

- `facts` must contain exactly these eight field keys (extra fields allowed if clearly scoped): `website`, `linkedin`, `founder_bio`, `established`, `headcount`, `users_reach`, `revenue`, `funding`.
- **Quotations**: `quote` is one or two sentences, at most 600 characters, copied exactly from the captured text of a cited `access:"observed"` source. Code checks it. For a verified fact, every number, name and content word in `value` must be in the quote, the quote must be about that field, and the page must name the company or be its own site. For an estimate, the quote must hold an input that `method` uses. A fact that fails is saved as unknown with its value removed. `website` and `linkedin` need no quote: the address itself must have been opened or be printed on an opened page.
- Fact object: verified = `{state:"verified", value:"...", quote:"...", evidence_ids:[...], period:"..."}`; estimated = `{state:"estimated", value:"range description", quote:"...", range:{low:Number,high:Number,unit:"..."}, period:"...", method:"derivation and inputs",confidence:"low"|"medium"|"high",evidence_ids:[...]}`; unknown = `{state:"unknown",value:null,reason:"why unknown",evidence_ids:[]}`. Estimates only for numeric fields; include currency and denominator in unit. Date field is a dated fact; do not manufacture founding dates. Do not infer founder background.
- **Commercial observations**: optional for pre-existing reports, required as an array (empty if none meet the gate) for new runs. Each row is `{id:"C001", field:"revenue"|"revenue_run_rate"|"product_revenue"|"customer_count"|"relationship"|"funding"|"valuation"|"contract_value", status:"company_reported"|"source_observation", text:"one attributed statement, exact subject, amount and unit if disclosed", quote:"copied exactly from the source, with every number in text", scope:"same company and distinct business segment and statement date, if known", source_ids:[...], as_of:"YYYY-MM-DD", period:"stated underlying period", unit:"stated monetary/count unit"}`. Optional period/unit omitted rather than invented. Up to 24 rows. At least one linked evidence row must be `access:"observed"` (actually inspected report or transcript, never search snippet). Mark evidence access and publication precision honestly; the record is worker-attributed, not independent authentication. Do not label these as audited facts; recurring revenue, monthly pacing, product-line run rate, signed buyer commitment, procurement ceiling, funding, valuation and supplier payouts are distinct. Keep `facts.revenue` unknown if recognized fiscal-year revenue is not known, even when company pace was reported. Do not misidentify hypothetical buyers, infer annual commitments from a monthly snapshot, combine disjoint periods, or add a subset to its parent. The observation and claim must each state the subject/metric and amount/unit without implying a stronger scope. In source observations, explicitly identify the company whose number it is; dates of statement and publication are different. Use direct source URL(s). Never elevate imported metadata or a denied/corrected allegation.
- Positioning term: `{term, type:"observed"|"normalized", evidence_ids}`. Aim at 3–5 per target or peer; up to five. 
- Social post: `{url,published_on,platform,format,hook,audience,cta,engagement:null|{...},evidence_ids}`. Optional. Up to five of the most recent eligible visible original posts per peer in the same window; an empty list when none was opened. Dates must be in window; source record type public_post and URL must match.
- Actual video: `{url,title,published_on:null|"YYYY-MM-DD",speaker:null|string,speaker_role:"founder"|"leadership"|"customer"|"expert"|"team"|"unknown",format_confirmed:"video",topic,access:"metadata"|"viewed",evidence_ids}` with matching public_video source that explicitly identifies a video. Metadata permits listing only; do not infer visual style, content beats or performance. Audio podcasts and link posts are not video evidence. Optional. Maximum three per peer; an empty list when none was opened.
- Proposed outlines: 2–3 short lines/paragraph sentences, not a script. Each concept has concrete proof required; hypothesis for any unsupported assumptions, never false factual language. 
- A proposed TOFU theme must include at least one evidence ID from a counted peer social-post row within the same audit window. An old or uncounted post can inform a hypothesis but never substitute for this requirement. No lead magnet ideas or collections in this skill.
- A complete report has exactly five peers, five keywords, 10–12 signature concepts, five TOFU themes, and evidence-backed claims. Social posts and videos are optional and never decide whether a report is complete; a theme with no counted post is a hypothesis. Individual unknown financial facts can coexist with complete scope if explicitly marked; a missing peer or key scope assumption must be partial. A partial report may have fewer but should explain every material gap and still deliver useful evidence. 
- The evidence list includes only sources actually inspected. Inaccessible URLs may appear in coverage notes, never as verified evidence.
- All references map to evidence IDs. Use distinct names/domains for peers when separate entities; two acquired brands treated as one competitor unless independent operations evidenced. Do not include raw credentials, contacts, downloaded media or private data.
- Handoff peers mirror the selected competitor set and their official URLs/IDs. A deferred Pipeline A is just a handoff: no magnet titles, extracted resource content, recommendation lists or guessed links.

The validator enforces structure, counts, traceability, and the deferred boundary. The reviewer must still check the cited pages and claim accuracy.

## Commercial handoff (2.9; optional for historical reports)

A new ordinary report uses one row per economically distinct observation. Preserve the source’s words and qualifications in prose AND a short typed basis; the structural check does not authenticate truth. A company’s revenue pace, narrower product line, undisclosed contract price, quantity, financing, valuation and anonymously reported lab cohort are different observations. No receipt means no number.

For a measurable new row add `measurement_version:1`, `scope_kind` (one of company, product_line, cohort, supplier, contract, financing, context), `period_kind` (monthly_snapshot, annualized_pace, fiscal_year, point_in_time, term_total, historical_month, unknown), and canonical `unit`: `USD/month`, `USD/year`, `USD`, `labs`, `data_partners`, `environments`, `days`, `other` (or preserve explicit non-USD ISO currency with the same denominator; do not silently convert). Set `amount_low`, `amount_high` to the supported range in native currency units, with null for an OPEN side; equal endpoints only for a reported point, and qualify approximate values in text. Do not include number fields for nonnumeric statements. Bounds are reported, not calibrated probability intervals. A valuation cannot fill a sale field. An annualized snapshot is not fiscal revenue.

Separate four clocks: (1) `measure_at` or the `period` of the economic quantity, (2) `statement_at` or `recorded_at` for when the speaker made the remark, (3) the receipt’s `published_at` for public release and (4) `observed_at`/`retrieved_on` for your access. Use ISO YYYY-MM-DD, YYYY-MM, or YYYY when that precision is actually supported. Unknown calendar date is **null**, not the date you opened it, the upload date or the cutoff. Add `date_source_ids` for the specific receipt(s) establishing an event/recording date. The date receipt can be publisher video metadata and supports timing only, not the content of the video; it must clearly describe the same episode/event. An affiliate's timestamp or similarly titled episode is not acceptable.

For interviews, actually inspect relevant answer windows, not only snippets, introductions or sponsor copy. Search for the speaker’s scoped terms, e.g. a replica/leased environment, a narrowly defined vertical, typical deal economics, company-wide pace, and named vs unnamed customers. Inspect before/after the number to resolve speaker, entity, metric, scope, term and whether a host’s suggestion was actually affirmed. Transcribe a clearly spoken “twelve and a half to fifteen million per month” as a qualified 12.5–15 million/month range **only when the observed context supports its currency, unit and product**. Keep estimates, targets, examples and open-ended thresholds attributed as such. For each numerical statement provide `locator` (timestamp/range, named table, figure, section or page) and a short exact-unit public receipt. If the source is restricted or only metadata, abstain from the content claim. Do not introduce values from a different report or a known pilot.

For a nested product-line observation, set `parent_observation_id` to the separately observed company-scale row only if the two are the same company and a genuinely compatible period. This identifies containment, not extra revenue, a customer's fee or an extra independent source. When the total or measurement period is not known, keep the segment with explicit unknown parent and avoid calculating a share. Label a syndicated episode’s transcript, video, show notes or distributor mirror with the same `source_group`; keep each actual URL and access, and do not count them as independent witnesses. An investor-relayed September number and an October founder interview are **not** a range. Do not convert a launch statement “four out of five labs” into a 100% revenue share, four current signed commitments, or named firms. Keep exact original URLs where independently inspected; no claiming media playback from a textual transcript.

Minimum pre-submit check for each reported value: subject → speaker → commercial scope → exact amount/range → native unit → period/date precision → observed receipt + locator. Check serialized handoff mirrors the selected company/website/peers exactly. If the founder transcript or original metadata has not been located, make that an explicit research gap, not an invented negative result.
