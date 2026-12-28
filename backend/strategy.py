"""Read-only synthesis of two finished DeepDive reports. No provider or external I/O.
The result is a strategy draft, not a verified campaign or authority to publish."""

from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlsplit

from pipelines import validate_result, _url, _md
from skill.scripts.validate_dossier import validate as validate_competitor

HERE = Path(__file__).resolve().parent
PILOT = HERE / "examples" / "mirra-lead-magnets.json"
SECTION_NAMES = {
    "decision": "Strategy decision",
    "cohort": "Who the comparison covers",
    "assets": "What the public assets actually contain",
    "opportunities": "Original lead magnets to test",
    "campaigns": "Campaigns: proposed, not live",
    "keywords": "Search intent from the competitor dossier",
    "voice": "Signature content to develop",
    "calendar": "Twelve-week working calendar",
    "gates": "Release and evidence checks",
}
_SKIP = set(
    "the for and or in to a of at our why what how one a b health plan operations company study health care healthcare report using with it their through from case check operations field learning sample proposed to can team claim claims".split()
)


def _check(ok, msg):
    if not ok:
        raise ValueError(msg)


def _norm(s):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", str(s)).casefold()))


def _fingerprint(o):
    return sha256(
        json.dumps(o, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    ).hexdigest()


def _terms(s):
    return {w.rstrip("s") for w in _norm(s).split() if len(w) > 2 and w not in _SKIP}


def _r(label, detail, refs=(), state="hypothesis", **extra):
    return {"label": label, "detail": detail, "state": state, "source_ids": list(dict.fromkeys(refs)), **extra}


def _ref(item, prefix):
    return [prefix + sid for sid in item.get("evidence_ids" if prefix == "B:" else "source_ids", [])]


def _evidence_kind(k):
    if k in ("official_company", "official_record", "public_post", "public_video", "primary"):
        return "primary"
    return "secondary"


def _host(raw):
    """Compare exact public hostnames; neither subsidiaries nor namesakes inherit identity."""
    _check(isinstance(raw, str) and raw.strip(), "Official website is missing.")
    raw = raw.strip()
    url = raw if "://" in raw else "https://" + raw
    _url(url)
    p = urlsplit(url)
    _check(p.port in (None, 80, 443), "A nonstandard website port cannot identify a company.")
    return p.hostname.lower().removeprefix("www.").rstrip(".")


def _identity(scope, domain, name, job_company=None, job_domain=None):
    target = _norm(name)
    _check(isinstance(scope, str) and scope.strip() and target, "A named report scope is required.")
    if job_company:
        _check(_norm(job_company) == target, "Research jobs identify different legal entities.")
    # New reports have an explicit Subject | Website | Coverage line. Older reports may lead
    # with the exact target name; a like-named company needs separate official-domain proof.
    # Split name from every supported descriptor FIRST, independent of what optional job metadata says.
    text = unicodedata.normalize("NFKC", scope.strip())
    prefix = re.sub(r"^(?:Subject|Company|Entity)\s*:\s*", "", text, count=1, flags=re.I)
    parts = re.split(r"\s*(?:[|;]|[–—]|(?<=\s)-(?=\s)|:(?!//))\s*", prefix, maxsplit=1)
    subject = parts[0].strip()
    # Permit an exact legal name containing a hyphen/dash/colon without treating the name as prose.
    if _norm(subject) != target and _norm(prefix) == target:
        subject = prefix
    _check(
        _norm(subject) == target,
        "Lead-magnet report does not explicitly name the same company. Do not merge a different or ambiguous scope.",
    )
    tail = parts[1] if len(parts) > 1 else ""
    _check(
        not re.search(r"(?:^|[|;–—])\s*(?:subject|company|entity)\s*:", tail, re.I),
        "Conflicting or repeated company scope.",
    )
    official = _host(domain)
    if job_domain:
        _check(_host(job_domain) == official, "Job website and competitor dossier identify different companies.")
    labeled = re.findall(r"(?:^|[|;–—])\s*(?:Official\s+)?(?:website|domain)\s*:\s*([^|;–—\s]+)", tail, re.I)
    # Legacy 'Company | https://host' also supplies a concrete identity. No other host
    # is silently discarded even if the optional job website happens to match.
    bare = re.findall(
        r"(?i)(?:https?://[^\s|;<>]+|(?<![\w@/])(?:www\.)?(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,63}(?:/[^\s|;<>]*)?)", tail
    )
    candidates = list(dict.fromkeys(labeled + bare))
    if re.search(r"(?:website|domain)\s*:", tail, re.I):
        _check(labeled, "Malformed or unknown declared website; resolve identity before merging.")
    for u in candidates:
        _check(_host(u.rstrip(",.")) == official, "Report website and competitor dossier identify different companies.")
    _check(
        candidates or job_domain,
        "Name alone is ambiguous. Supply the official website in the lead-magnet scope or its saved job and rerun.",
    )
    return True


def _connection(text, items):
    keys = _terms(text)
    ranked = [(len(keys & _terms(i["label"] + " " + i["detail"])), n, i) for n, i in enumerate(items)]
    ranked.sort(key=lambda t: (-t[0], t[1]))
    return ranked[0][2] if ranked and ranked[0][0] >= 2 else None


def _slot(week, label, detail, campaign=None, refs=()):
    return _r("Week " + str(week) + ": " + label, detail, refs, week=week, campaign=campaign or "Review")


def load_pilot_magnets():
    result = json.loads(PILOT.read_text(encoding="utf-8"))
    validate_result("lead_magnets", result)
    return result


def combine(competitor, magnets, *, competitor_id=None, magnets_id=None, magnets_company=None, magnets_domain=None):
    _check(isinstance(competitor, dict) and isinstance(magnets, dict), "Two finished research reports are required.")
    errors = validate_competitor(competitor)
    _check(not errors, "Invalid competitor dossier: " + "; ".join(errors[:3]))
    validate_result("lead_magnets", magnets)
    b = competitor
    scope = b["scope"]
    name = scope["company"]
    a = magnets
    _check(
        _norm(b["target"]["name"]) == _norm(name) and _host(b["target"]["official_domain"]) == _host(scope["domain"]),
        "Competitor dossier target and scope disagree on entity or domain; resolve the report identity first.",
    )
    _identity(a["scope"], scope["domain"], name, magnets_company, magnets_domain)
    sections = {key: [] for key in SECTION_NAMES}
    indexes = {s["id"]: s["rows"] for s in a["sections"]}
    assets = indexes["observed_assets"]
    ideas = indexes["opportunities"]
    targ = b["target"]
    peers = b["peers"]
    buyer = scope["buyer"]
    gaps = []

    def add_gap(t):
        if t and t not in gaps:
            gaps.append(t)

    for tag, ds in (("Competitor", b), ("Lead magnets", a)):
        for g in ds["gaps"]:
            add_gap(tag + ": " + g)
    if len(ideas) < 5:
        add_gap(f"Only {len(ideas)} original magnet briefs are present; five would complete the collection brief.")
    if not assets:
        add_gap("No observed assets support a resource-led sequence. Do not present suggested concepts as observed.")
    source_index = {}
    for s in b["evidence"]:
        sid = "B:" + s["id"]
        source_index[sid] = {
            "id": sid,
            "title": s["id"] + " · " + s["kind"].replace("_", " "),
            "url": s["url"],
            "accessed_on": s["retrieved_on"],
            "observation": s["observation"],
            "kind": _evidence_kind(s["kind"]),
            "pipeline": "B",
        }
    for s in a["sources"]:
        sid = "A:" + s["id"]
        source_index[sid] = {**deepcopy(s), "id": sid, "pipeline": "A"}
    sections["decision"].append(
        _r(
            "The buyer and the job",
            scope["offer"]
            + " Intended reader: "
            + buyer
            + ". Start with one observable job the reader can finish with a resource; do not open with a vendor capability list.",
            _ref(targ, "B:"),
        )
    )
    sections["decision"].append(
        _r(
            "Pilot one tool before building a library",
            (
                "Start with “" + ideas[0]["label"] + "”. " + ideas[0]["proof_needed"]
                if ideas
                else "A source-backed lead-magnet pilot is missing. Inspect an accessible primary asset before choosing a format."
            ),
            _ref(ideas[0], "A:") if ideas else [],
        )
    )
    for p in peers:
        fit = p.get("fit", {})
        sections["cohort"].append(
            _r(
                p["name"],
                p["overview"],
                _ref(p, "B:"),
                state="inference",
                buyer_fit=fit.get("buyer"),
                offering_fit=fit.get("offering"),
                market_fit=fit.get("market"),
                coverage=p.get("coverage_note", ""),
            )
        )
    for x in assets:
        sections["assets"].append(
            _r(
                x["label"],
                x["detail"],
                _ref(x, "A:"),
                "observed",
                publisher=x["publisher"],
                format=x["format"],
                audience=x["audience"],
                asset_url=x["asset_url"],
            )
        )
    for x in ideas:
        sections["opportunities"].append(
            _r(x["label"], x["detail"], _ref(x, "A:"), audience=x["audience"], proof_needed=x["proof_needed"])
        )

    def campaign(stage, title, detail, cta, kpi, refs, gate):
        i = 1 + sum(r["stage"] == stage for r in sections["campaigns"])
        sections["campaigns"].append(
            _r(title, detail, refs, stage=stage, campaign_id=f"{stage}-{i}", cta=cta, kpi=kpi, release_gate=gate)
        )

    for t in b["tofu_themes"][:3]:
        link = _connection(t["title"] + " " + t["buyer_problem"], sections["opportunities"])
        bridge = (
            " Test an editorial link to “" + link["label"] + "”; the thematic overlap is a hypothesis."
            if link
            else " Ask readers which part of this problem they would test; no automatic magnet pairing."
        )
        campaign(
            "TOFU",
            t["title"],
            t["repeatable_format"] + ". Buyer problem: " + t["buyer_problem"] + "." + bridge,
            t["CTA"],
            "Qualified saves or replies / measured post reach; no baseline assumed.",
            _ref(t, "B:") + (link["source_ids"] if link else []),
            "Editorial review; sparse or historical social samples do not establish present demand.",
        )
    for x in ideas[:3]:
        campaign(
            "MOFU",
            x["label"],
            x["detail"],
            "Try the sample, then use the blank version.",
            "Completed exercises / unique resource opens; use an opt-in follow-up or self-reported completion.",
            _ref(x, "A:"),
            x["proof_needed"],
        )
    target_refs = _ref(targ, "B:")
    ideas_ref = lambda i: _ref(ideas[i], "A:") if i < len(ideas) else []
    # Mirra’s acquisition constraints come from the specific regulator exhibit, not an inference about all targets.
    florida = [
        sid
        for sid, s in source_index.items()
        if ("floir.gov/" in s["url"] and "2026-40-mirra-health-care-llc" in s["url"])
    ]
    legal = (
        "Obtain current product, audience, jurisdiction and compliance approval; nothing is published or offered here."
    )
    if florida:
        legal = (
            "Hold any Florida conversion or contract CTA pending owner/counsel review of current orders and any required written approval. "
            "OIR 2026-40 §12(a) addressed new Florida administrator agreements through April 23, 2027; §12(b) separately addresses delegation. "
            "Do not infer authorization from that date or generalize the order to all jurisdictions."
        )
    for i, (title, detail, cta, kpi) in enumerate(
        (
            (
                "Bring one workflow to a fit conversation",
                "Prepare a synthetic walkthrough of “"
                + (ideas[0]["label"] if ideas else scope["offer"])
                + "”; document scope, exclusions and who owns each step.",
                "Request an approved fit review.",
                "Qualified requests / eligible page visitors.",
            ),
            (
                "What evidence would justify a shortlist?",
                "Give a buyer an evidence checklist: current offer, scope, evidence owner, reference permission and service boundaries. Mark every unsupported item pending.",
                "Ask for the reviewed evidence pack.",
                "Evidence packs used in an active evaluation / eligible requests.",
            ),
            (
                "Design a bounded evaluation",
                "Map one synthetic use case to an owner, acceptance criterion, abort condition and review date; no production records or promised results.",
                "Request a scoped evaluation, only if approved.",
                "Approved evaluation briefs / eligible requests.",
            ),
        )
    ):
        campaign("BOFU", title, detail, cta, kpi, target_refs + ideas_ref(i) + florida, legal)
    for k in b["keywords"]:
        sections["keywords"].append(
            _r(
                k["term"],
                k["buyer_reason"],
                _ref(k, "B:"),
                stage=k["stage"],
                search_volume=k.get("search_volume", "unknown"),
            )
        )
    for c in b["signature_concepts"]:
        sections["voice"].append(
            _r(c["title"], c["outline"], _ref(c, "B:"), audience=c["audience"], proof_needed=c["proof_needed"])
        )
    counts = Counter(r["stage"] for r in sections["campaigns"])
    if any(counts[s] < 3 for s in ("TOFU", "MOFU", "BOFU")):
        add_gap("Not enough source material for three distinct campaigns per stage.")
    ids = {r["campaign_id"]: r for r in sections["campaigns"]}
    activities = {
        1: (
            "Confirm scope and establish baseline",
            "Confirm audience, permissions, evidence owner and measurement consent.",
        ),
        8: (
            "Review resource use",
            "Compare reader feedback to the predicted job; revise the asset with the largest observed drop-off.",
        ),
        12: (
            "Decide what to repeat",
            "Compare actions to denominators, interview willing readers, and record what evidence changed the plan.",
        ),
    }
    slots = {
        2: "TOFU-1",
        3: "TOFU-2",
        4: "TOFU-3",
        5: "MOFU-1",
        6: "MOFU-2",
        7: "MOFU-3",
        9: "BOFU-1",
        10: "BOFU-2",
        11: "BOFU-3",
    }
    for w in range(1, 13):
        if w in activities:
            sections["calendar"].append(_slot(w, *activities[w]))
            continue
        cid = slots[w]
        r = ids.get(cid)
        if r:
            sections["calendar"].append(
                _slot(
                    w,
                    r["label"],
                    "Draft for approval. " + r["cta"] + " Check: " + r["release_gate"],
                    cid,
                    r["source_ids"],
                )
            )
        else:
            sections["calendar"].append(
                _slot(
                    w,
                    "Resolve an evidence gap",
                    "No grounded " + cid + " campaign is available. Research it rather than inventing it.",
                )
            )
    sections["gates"].extend(
        [
            _r("Conversion review", legal, florida or target_refs),
            _r(
                "Attribution and consent",
                "Competitor materials are inspiration, not customer testimonials or proof of the target's results. Obtain permission for named clients, likenesses and recordings.",
            ),
            _r(
                "No fabricated benchmarks",
                "Freeze dates before publication. Measure each KPI against its denominator; no search volume, conversion uplift or commercial baseline is assumed.",
            ),
        ]
    )
    used = {sid for rows in sections.values() for r in rows for sid in r["source_ids"]}
    _check(used <= source_index.keys(), "A strategy row references missing source evidence.")
    result = {
        "kind": "strategy",
        "title": name + " | Combined research strategy",
        "scope": buyer + " · " + scope["geo"],
        "entity": name,
        "summary": f"{len(assets)} public assets and {len(peers)} comparison firms inform this draft. The {len(ideas)} original lead-magnet briefs are proposals; campaign timing and KPIs are tests, not observed results.",
        "status": "partial" if gaps else "complete",
        "approval": "draft_not_authorized_for_publication",
        "inputs": {
            "competitor": {"id": competitor_id, "sha256": _fingerprint(b), "status": b["status"]},
            "lead_magnets": {"id": magnets_id, "sha256": _fingerprint(a), "status": a["status"]},
        },
        "sections": [{"id": k, "title": SECTION_NAMES[k], "rows": rs} for k, rs in sections.items()],
        "sources": [s for sid, s in source_index.items() if sid in used],
        "gaps": gaps,
    }
    validate_strategy(result)
    return result


def validate_strategy(r):
    _check(isinstance(r, dict) and r.get("kind") == "strategy", "Not a unified strategy")
    _check(
        all(isinstance(r.get(k), str) and r[k].strip() for k in ("title", "summary", "entity", "scope")),
        "Missing report identity",
    )
    _check(r.get("approval") == "draft_not_authorized_for_publication", "Strategies must remain review drafts.")
    _check(
        r.get("status") in ("partial", "complete")
        and isinstance(r.get("gaps"), list)
        and bool(r["gaps"]) == (r["status"] == "partial"),
        "Status/gaps inconsistent",
    )
    inputs = r.get("inputs", {})
    _check(
        set(inputs) == {"competitor", "lead_magnets"}
        and all(
            isinstance(x, dict)
            and re.fullmatch(r"[a-f0-9]{64}", str(x.get("sha256", "")))
            and x.get("status") in {"complete", "partial"}
            for x in inputs.values()
        ),
        "Missing input provenance",
    )
    _check(
        all(x["status"] == "complete" for x in inputs.values()) or r["status"] == "partial",
        "Cannot upgrade incomplete source work",
    )
    sections = r.get("sections")
    _check(
        isinstance(sections, list) and [s["id"] for s in sections] == list(SECTION_NAMES),
        "Missing or duplicated required strategy section",
    )
    sources = {}
    for s in r["sources"]:
        sid = s["id"]
        _check(sid not in sources and sid.startswith(("A:", "B:")), "Invalid or duplicate strategy source ID")
        _url(s["url"])
        _check(bool(s.get("observation")), "Missing source observation")
        sources[sid] = s
    used = set()
    bysec = {}
    for sc in sections:
        rows = sc["rows"]
        bysec[sc["id"]] = rows
        _check(isinstance(rows, list), "Invalid rows")
        for row in rows:
            _check(
                row.get("label")
                and row.get("detail")
                and row.get("state") in ("observed", "inference", "hypothesis", "unknown"),
                "Invalid strategy row",
            )
            refs = row.get("source_ids")
            _check(isinstance(refs, list) and set(refs) <= sources.keys(), "Missing strategy source")
            if row["state"] == "observed":
                _check(refs, "Observations require sources.")
            used.update(refs)
    _check(used == sources.keys(), "Unreferenced sources")
    _check(
        all(
            x["state"] == "observed" and x["asset_url"] in [sources[k]["url"] for k in x["source_ids"]]
            for x in bysec["assets"]
        ),
        "Unproven observed asset",
    )
    _check(
        all(x["state"] == "hypothesis" and x.get("proof_needed") for x in bysec["opportunities"]),
        "Unsupported recommendation",
    )
    campaigns = bysec["campaigns"]
    ids = {c["campaign_id"] for c in campaigns}
    _check(
        len(ids) == len(campaigns)
        and all(
            c["stage"] in ("TOFU", "MOFU", "BOFU")
            and c.get("kpi")
            and c.get("cta")
            and c.get("release_gate")
            and c["state"] == "hypothesis"
            for c in campaigns
        ),
        "Invalid campaign",
    )
    _check(
        [x["week"] for x in bysec["calendar"]] == list(range(1, 13))
        and all(x["campaign"] == "Review" or x["campaign"] in ids for x in bysec["calendar"]),
        "Invalid calendar",
    )
    return {
        "valid": True,
        "status": r["status"],
        "source_count": len(sources),
        "assets": len(bysec["assets"]),
        "original_magnets": len(bysec["opportunities"]),
        "campaigns": len(campaigns),
    }


def load_pilot():
    return combine(
        json.loads((HERE / "examples" / "mirra.json").read_text(encoding="utf-8")),
        load_pilot_magnets(),
        competitor_id="bundled:mirra-competitor",
        magnets_id="bundled:mirra-lead-magnets",
    )


def render_markdown(r):
    validate_strategy(r)
    lines = [
        "# " + _md(r["title"]),
        "",
        _md(r["summary"]),
        "",
        "**Scope:** " + _md(r["scope"]),
        "**Evidence coverage:** " + r["status"],
        "**Release:** Draft only",
    ]
    for s in r["sections"]:
        lines += ["", "## " + _md(s["title"])]
        for row in s["rows"]:
            lines += ["", "### " + _md(row["label"]), _md(row["detail"])]
            for k, v in row.items():
                if k not in ("label", "detail") and v not in (None, "", []):
                    lines.append("- " + k.replace("_", " ").capitalize() + ": " + _md(v))
        if not s["rows"]:
            lines.append("No evidence-backed entries.")
    lines += ["", "## Evidence"]
    for s in r["sources"]:
        lines.append(
            "- "
            + _md(s["id"])
            + " · "
            + _md(s["title"])
            + " · "
            + s["accessed_on"]
            + " · <"
            + s["url"]
            + ">: "
            + _md(s["observation"])
        )
    if r["gaps"]:
        lines += ["", "## Open questions", *["- " + _md(x) for x in r["gaps"]]]
    lines += ["", "## Input fingerprints", *["- " + k + ": " + v["sha256"] for k, v in r["inputs"].items()]]
    return "\n".join(lines) + "\n"
