"""Opt-in, account-free ten-company retrieval experiment. Never called by GET.
Reference rubric was authored separately, then frozen before the two live phases.
No paid model execution, source-body persistence, arbitrary targets, or user files."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import multiprocessing
from pathlib import Path
import time
from urllib.parse import urlsplit
from benchmarks import canonical, norm, phrase_in

DATA = Path(__file__).resolve().with_name("benchmark_data")
PHASES = ("baseline", "director")
ALL_PHASES = PHASES + ("retest", "final")
# Chosen immediately after the initial paired runs, before the second ranker change.
# Include every failed case with an accepted source suffering the flagged selector issue.
RETEST_IDS = ("deccan", "mirra", "gitlab", "cloudflare")

KEYS = ("requests", "page_requests", "robots_requests", "bytes", "pages", "wall_ms", "model_calls", "paid_calls")


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _digest(x):
    return hashlib.sha256(json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def plan():
    return _read_json(DATA / "director-plan.json")


def _ratio(n, d):
    return round(n / d, 4) if d else None


def _select_sources(sources):
    # Quotes below provider limit; retain one per URL, no page bodies, secrets or private logs.
    out = []
    seen = set()
    for s in sources:
        u = s.get('url') or s.get('final_url')
        if not canonical(u) or canonical(u) in seen:
            continue
        ex = s.get("excerpt", "")
        if not isinstance(ex, str) or not ex or len(ex) > 200 or len(ex.split()) > 25:
            continue
        seen.add(canonical(u))
        out.append(
            {
                k: s.get(k)
                for k in (
                    "url",
                    "requested_url",
                    "title",
                    "retrieved_at",
                    "excerpt",
                    "excerpt_start",
                    "excerpt_end",
                    "content_sha256",
                    "normalized_text_sha256",
                )
            }
        )
        out[-1]["url"] = u
    return out


def score_case(case, sources):
    """Evaluate the returned exact excerpts, never the supplied reference answers/URL slug."""
    sources = _select_sources(sources)
    observed = []
    for ch in case["checks"]:
        refs = {canonical(u) for u in ch["sources"]}
        candidates = [
            s for s in sources if all(any(phrase_in(norm(s["excerpt"]), v) for v in alt) for alt in ch["groups"])
        ]
        # Never assemble different answers from disconnected pieces across several pages.
        candidates.sort(key=lambda s: canonical(s["url"]) not in refs)
        answer = candidates[0] if candidates else None
        observed.append(
            {
                "key": ch["key"],
                "reference": ch["expected"],
                "reference_urls": ch["sources"],
                "state": "candidate_match" if answer else "unknown",
                "evidence_url": answer["url"] if answer else None,
                "exact_source_match": bool(answer and canonical(answer["url"]) in refs),
                "reference_retrieved": any(canonical(s["url"]) in refs for s in sources),
                "reason": "Terms occur together in an exact excerpt; merits evidence review."
                if answer
                else (
                    "No eligible live excerpt from either primary page."
                    if not sources
                    else "Retrieved excerpts did not establish this checked point."
                ),
            }
        )
    return observed


def _baseline(case):
    import retrieval, snapshots

    start = time.monotonic()
    requests = []
    sources = []
    failures = []
    raw = snapshots._read

    def count(url, limit, deadline):
        if len(requests) >= 8:
            raise ValueError("Eight-request cap.")
        remaining = 2097152 - sum(r["bytes"] for r in requests)
        if remaining <= 0:
            raise ValueError("Byte cap.")
        rec = {
            "kind": "robots" if urlsplit(url).path == "/robots.txt" else "page",
            "url": url,
            "status": None,
            "bytes": 0,
            "outcome": "started",
        }
        requests.append(rec)
        try:
            result = raw(url, min(limit, remaining), min(deadline, start + 28))
            rec.update(status=result[0], bytes=len(result[2]), outcome="received")
            return result
        except Exception:
            rec["outcome"] = "transport_failure"
            raise

    # This executes only inside a dedicated child process, not in the application interpreter.
    snapshots._read = count
    try:
        for u in case["urls"]:
            try:
                page = snapshots.fetch_public_page(u)
                sources.append(retrieval._source(page, case["question"], len(sources) + 1))
            except Exception as ex:
                failures.append({"url": u, "reason": str(ex)[:170]})
    finally:
        snapshots._read = raw
    return {
        "requests": requests,
        "sources": sources,
        "failures": failures,
        "usage": {
            "requests": len(requests),
            "bytes": sum(r["bytes"] for r in requests),
            "wall_ms": int((time.monotonic() - start) * 1000),
            "model_calls": 0,
            "paid_calls": 0,
        },
    }


def _director(case):
    from director_discovery import make_discovery_plan, run_discovery

    # Preflight failures have no live transactions. Never re-label an execution crash with unknown activity as zero usage.
    try:
        p = make_discovery_plan(
            case["name"],
            case["question"],
            case["urls"],
            max_pages=3,
            max_requests=8,
            max_bytes=2097152,
            timeout_seconds=28,
        )
    except ValueError as exc:
        return {
            "requests": [],
            "sources": [],
            "usage": {"requests": 0, "bytes": 0, "model_calls": 0, "paid_calls": 0},
            "failures": [{"url": None, "reason": "Plan rejected before network: " + str(exc)[:160]}],
            "state": "abstained",
        }
    return run_discovery(p, consent=True)


def _state_machine(case):
    # Exercise real durable planning, prioritization, bounded collection, verifier, and settlement
    # with the shipped engines; the temporary DB is never connected to an owner's reports.
    import director
    import tempfile

    fields = {
        "product": "product",
        "founder": "leadership",
        "founded": "established",
        "incorporated": "established",
        "project_origin": "established",
        "series_g": "funding",
        "creator_commissions": "pricing",
    }
    sections = list(dict.fromkeys(fields[x["key"]] for x in case["checks"]))
    logs = []
    scheduled = set()
    blocked_hosts = set()

    def observe(*args, **kwargs):
        primary = args[3]
        h = urlsplit(primary).hostname
        # For the one-pass public pilot we never retry a failed page or a host signaling 429.
        if primary in scheduled or h in blocked_hosts:
            out = {
                "requests": [],
                "sources": [],
                "leads": [],
                "usage": {"requests": 0, "bytes": 0, "paid_calls": 0, "model_calls": 0},
                "failures": [
                    {"url": primary, "error": "Abstained without another request: repeated page or rate-limited host."}
                ],
                "state": "abstained",
            }
        else:
            scheduled.add(primary)
            out = director._default_step(*args, **kwargs)
            blocked_hosts.update(urlsplit(r["url"]).hostname for r in out.get("requests", []) if r.get("status") == 429)
        logs.append(out)
        return out

    with tempfile.TemporaryDirectory(prefix="fieldwork-public-director-") as td:
        store = director.DirectorStore(td, collector=observe)
        plan = store.plan(case["name"], case["question"], case["urls"], max_pages=3, max_requests=8, sections=sections)
        job = store.start(plan, consent=True)
        for _ in range(6):
            if job["state"] not in director.ACTIVE:
                break
            job = store.tick()
            if job is None:
                raise RuntimeError("No director tick receipt.")
        if job["state"] in director.ACTIVE:
            raise RuntimeError("Director did not settle under its three-page cap.")
        requests = [x for l in logs for x in l.get("requests", [])]
        failures = [f for l in logs for f in l.get("failures", [])]
        unconfirmed = job["budget"]["requests_unconfirmed"]
        if unconfirmed:
            raise RuntimeError("Unconfirmed network usage; cannot publish an exact total.")
        if len(requests) != job["budget"]["requests_observed"]:
            raise RuntimeError("Request ledgers disagree.")
        if (
            job["budget"].get("bytes_unconfirmed")
            or sum(l["usage"]["bytes"] for l in logs) != job["usage"]["observed_bytes"]
        ):
            raise RuntimeError("Unconfirmed byte ledger; cannot publish measured usage.")
        if len(requests) > 8 or len(scheduled) > 3:
            raise RuntimeError("Protocol cap exceeded.")
        states = {s["id"]: s["state"] for s in job["sections"]}
        cc = {}
        for c in job["claims"]:
            cc[c["state"]] = cc.get(c["state"], 0) + 1
        return {
            "requests": requests,
            "sources": [s for s in job["sources"] if s.get("current", True)],
            "failures": failures,
            "director_state": {
                "state": job["state"],
                "section_states": states,
                "claim_states": cc,
                "report_hash": job.get("report_hash"),
                "unconfirmed_bytes": job["budget"]["bytes_unconfirmed"],
                "unconfirmed_requests": unconfirmed,
                "http_limit": job["budget"]["max_requests"],
                "byte_limit": job["budget"]["max_bytes"],
                "page_limit": job["budget"]["max_pages"],
                "claim_evidence": [
                    {"field": v["field"], "state": v["state"], "source_ids": v["source_ids"]} for v in job["claims"]
                ],
                "source_urls_by_id": {s["id"]: s["url"] for s in job["sources"] if s.get("current", True)},
                "pages_attempted": job["budget"]["pages_attempted"],
            },
            "usage": {
                "requests": len(requests),
                "bytes": sum(l["usage"]["bytes"] for l in logs),
                "model_calls": sum(l["usage"]["model_calls"] for l in logs),
                "paid_calls": sum(l["usage"]["paid_calls"] for l in logs),
            },
        }


def _trial(args):
    case, phase = args
    t = time.monotonic()
    run = (_baseline if phase == "baseline" else _state_machine if phase in ("retest", "final") else _director)(case)
    requests = run.get("requests", [])
    src = _select_sources(run.get("sources", []))
    usage = run["usage"]
    if not isinstance(requests, list) or not isinstance(usage, dict) or int(usage["requests"]) != len(requests):
        raise ValueError("Transport did not return a consistent request ledger")
    if usage.get("model_calls") != 0 or usage.get("paid_calls") != 0:
        raise ValueError("Paid calls prohibited in this experiment")
    counts = {
        "requests": len(requests),
        "page_requests": sum(x["kind"] == "page" for x in requests),
        "robots_requests": sum(x["kind"] == "robots" for x in requests),
        "bytes": usage["bytes"],
        "pages": len(src),
        "wall_ms": round((time.monotonic() - t) * 1000),
        "model_calls": 0,
        "paid_calls": 0,
    }
    safe_req = [
        {
            "kind": r["kind"],
            "url": r["url"],
            "status": r.get("status"),
            "bytes": r.get("bytes"),
            "outcome": r.get("outcome"),
        }
        for r in requests
    ]
    errors = []
    for f in run.get("failures", []):
        if isinstance(f, dict):
            errors.append(
                {
                    "url": f.get('url') or f.get('requested_url'),
                    "reason": str(
                        f.get("reason")
                        or f.get("error")
                        or f.get("detail")
                        or f.get("outcome")
                        or "No extractable evidence"
                    )[:200],
                }
            )
        else:
            errors.append({"url": None, "reason": str(f)[:200]})
    return {
        "id": case["id"],
        "company": case["name"],
        "question": case["question"],
        "usage": counts,
        "sources": src,
        "requests": safe_req,
        "failures": errors,
        "checks": score_case(case, src),
        "cost_usd": None,
        **({"director_state": run["director_state"]} if "director_state" in run else {}),
    }


def summarize(cases):
    rows = [c for x in cases for c in x["checks"]]
    n = len(rows)
    matched = sum(c["state"] == "candidate_match" for c in rows)
    exact = sum(c["exact_source_match"] for c in rows)
    ref = sum(c["reference_retrieved"] for c in rows)
    return {
        "companies": len(cases),
        "companies_with_source": sum(bool(c["sources"]) for c in cases),
        "checks": n,
        "candidate_matches": matched,
        "unknown": n - matched,
        "evidence_coverage": _ratio(matched, n),
        "reference_retrieved": ref,
        "reference_availability": _ratio(ref, n),
        "exact_source_matches": exact,
        "exact_source_coverage": _ratio(exact, n),
        "usage": {k: sum(c["usage"][k] for c in cases) for k in KEYS},
        "metered_cost_usd": None,
    }


def run_suite(phase, *, consent=False):
    if phase not in ALL_PHASES or consent is not True:
        raise ValueError("A named phase and explicit opt-in are required to read fixed public webpages.")
    dataset = plan()
    start = time.monotonic()
    stamp = _stamp()
    # Caps two concurrent domain reads across the suite; workers get only frozen public inputs.
    with ProcessPoolExecutor(max_workers=2, mp_context=multiprocessing.get_context("spawn")) as ex:
        inputs = (
            dataset["companies"] if phase != "retest" else [c for c in dataset["companies"] if c["id"] in RETEST_IDS]
        )
        cases = list(ex.map(_trial, [(c, phase) for c in inputs]))
    return {
        "protocol": dataset["protocol"],
        "phase": phase,
        "plan_sha256": _digest(dataset),
        "started_utc": stamp,
        "ended_utc": _stamp(),
        "wall_ms": round((time.monotonic() - start) * 1000),
        "summary": summarize(cases),
        "cases": cases,
        "limitations": dataset["limitations"]
        + [
            "Baseline is capped at two seed pages; Director can visit one additional public link only on an approved seed host. Usage.pages means accepted pages, not attempted pages; usage.bytes counts returned/body-accounted bytes, not total wire transfer. Results exclude an earlier aborted integration check for which no complete traffic ledger persisted."
        ],
    }


def compare(before, after):
    if before["plan_sha256"] != after["plan_sha256"] or before['phase'] != 'baseline' or after['phase'] != 'director':
        raise ValueError("Cannot compare unlike experiments.")
    a = before["summary"]
    b = after["summary"]
    return {
        "baseline": a,
        "director": b,
        "delta": {
            k: b[k] - a[k]
            for k in (
                "candidate_matches",
                "unknown",
                "reference_retrieved",
                "exact_source_matches",
                "companies_with_source",
            )
        },
        "baseline_wall_ms": before["wall_ms"],
        "director_wall_ms": after["wall_ms"],
        "metered_cost_usd": None,
        "interpretation": "Live runs may see different pages/access rules. An observed difference is not a causal performance gain; no model or whole report was tested.",
    }


def assess_frozen():
    """Run the current local verifier against verbatim saved retrieval receipts; no network/paid calls.
    Count substantive attributed observations separately from identity and from the 20 gold checks."""
    from collections import Counter
    import director_verify

    cfg = plan()
    by_id = {x["id"]: x for x in cfg["companies"]}
    out = {
        "protocol": cfg["protocol"],
        "plan_sha256": _digest(cfg),
        "as_of": cfg["edition"],
        "verifier_module_sha256": hashlib.sha256(Path(director_verify.__file__).read_bytes()).hexdigest(),
        "mode": "offline_reanalysis",
        "additional_network_requests": 0,
        "paid_calls": 0,
        "model_calls": 0,
        "metered_cost_usd": None,
        "phases": {},
        "interpretation": "Substantive verifier observations exclude entity identity and abstentions. They are not synonymous with the prespecified gold checks, independent confirmation, or a new live run. Original Director section states stay in their original receipt.",
    }
    for phase in ALL_PHASES:
        path = DATA / ("director-" + phase + ".json")
        if not path.is_file():
            continue
        raw = _read_json(path)
        if raw["plan_sha256"] != out["plan_sha256"]:
            raise ValueError("Frozen run plan differs.")
        details = []
        total = Counter()
        for row in raw["cases"]:
            c = by_id[row["id"]]
            sources = [{**v, "id": f"R{i + 1}"} for i, v in enumerate(row["sources"])]
            domain = urlsplit(c["urls"][0]).hostname.removeprefix("www.")
            ver = director_verify.verify_claims({"name": c["name"], "domain": domain}, sources, as_of=cfg["edition"])
            claims = [k for k in ver["claims"] if k.get("field") != "identity" and k.get("state") != "abstained"]
            counts = Counter(k["state"] for k in claims)
            total.update(counts)
            urls = {v["id"]: v["url"] for v in sources}
            details.append(
                {
                    "id": row["id"],
                    "company": c["name"],
                    "usable_source_receipts": ver["summary"]["usable_sources"],
                    "invalid_receipts": ver["summary"]["invalid_sources"],
                    "substantive_by_state": dict(counts),
                    "findings": [
                        {
                            "field": k["field"],
                            "state": k["state"],
                            "source_urls": [urls[i] for i in k.get("source_ids", []) if i in urls],
                        }
                        for k in claims
                    ],
                    "original_live_section_states": row.get("director_state", {}).get("section_states"),
                }
            )
        out["phases"][phase] = {
            "frozen_receipt_sha256": _digest(raw),
            "companies": len(details),
            "gold_checks": raw["summary"]["checks"],
            "gold_candidate_matches": raw["summary"]["candidate_matches"],
            "substantive_observations": sum(total.values()),
            "single_source": total["single_source"],
            "corroborated": total["corroborated"],
            "contradicted": total["contradicted"],
            "cases": details,
        }
    return out


def latest():
    dataset = plan()
    out = {
        "protocol": dataset["protocol"],
        "plan_sha256": _digest(dataset),
        "companies": [c["name"] for c in dataset["companies"]],
        "study": "Ten-company public-primary retrieval / evidence spot-check",
        "phases": {},
        "comparison": None,
        "limitations": dataset["limitations"]
        + [
            "Baseline is capped at two seed pages; Director can visit one additional public link only on an approved seed host. Usage.pages means accepted pages, not attempted pages; usage.bytes counts returned/body-accounted bytes, not total wire transfer. Results exclude an earlier aborted integration check for which no complete traffic ledger persisted."
        ],
    }
    for phase in PHASES:
        path = DATA / ("director-" + phase + ".json")
        if path.is_file():
            run = _read_json(path)
            if run.get("plan_sha256") == out["plan_sha256"]:
                out["phases"][phase] = run
    if set(out["phases"]) == set(PHASES):
        out["comparison"] = compare(out["phases"]["baseline"], out["phases"]["director"])
    out["targeted_retest"] = None
    ret = DATA / "director-retest.json"
    if ret.is_file() and "director" in out["phases"]:
        r = _read_json(ret)
        if (
            r.get("plan_sha256") == out["plan_sha256"]
            and r.get("phase") == "retest"
            and {c["id"] for c in r["cases"]} == set(RETEST_IDS)
        ):
            before = [c for c in out["phases"]["director"]["cases"] if c["id"] in RETEST_IDS]
            out["targeted_retest"] = {
                "companies": list(RETEST_IDS),
                "run": r,
                "before": summarize(before),
                "after": r["summary"],
                "scope": "One prespecified targeted recheck of four selector failures. Not a fresh ten-company rerun. The paired first two runs remain intact.",
            }
    out["final_run"] = None
    fp = DATA / "director-final.json"
    if fp.is_file():
        r = _read_json(fp)
        expected = [c["id"] for c in dataset["companies"]]
        if (
            r.get("plan_sha256") == out["plan_sha256"]
            and r.get("phase") == "final"
            and [c["id"] for c in r["cases"]] == expected
        ):
            after = r["summary"]
            deltas = {
                ph: {
                    k: after[k] - old["summary"][k]
                    for k in (
                        "candidate_matches",
                        "exact_source_matches",
                        "reference_retrieved",
                        "unknown",
                        "companies_with_source",
                    )
                }
                for ph, old in out["phases"].items()
            }
            states = {}
            claims = {}
            jobs = {}
            for c in r["cases"]:
                v = c["director_state"]
                jobs[v["state"]] = jobs.get(v["state"], 0) + 1
                for z in v["section_states"].values():
                    states[z] = states.get(z, 0) + 1
                for k, n in v["claim_states"].items():
                    claims[k] = claims.get(k, 0) + n
            out["final_run"] = {
                "run": r,
                "summary": after,
                "section_states": states,
                "claim_states": claims,
                "job_states": jobs,
                "deltas": deltas,
                "scope": "Fresh ten-company run using DirectorStore plan, start, scoped ticks, local verifier and settlement. Same frozen twenty-point rubric; each job capped at three attempted pages and eight HTTP operations. No model synthesis or paid calls.",
            }
    evidence = DATA / "director-verification.json"
    out["offline_verification"] = None
    if evidence.is_file():
        v = _read_json(evidence)
        frozen = {**out["phases"]}
        if out["targeted_retest"]:
            frozen["retest"] = out["targeted_retest"]["run"]
        if out["final_run"]:
            frozen["final"] = out["final_run"]["run"]
        if (
            v.get("plan_sha256") == out["plan_sha256"]
            and set(v.get("phases", {})) == set(frozen)
            and all(v["phases"][p].get("frozen_receipt_sha256") == _digest(x) for p, x in frozen.items())
        ):
            out["offline_verification"] = v
    out["status"] = "complete" if out["comparison"] else "partial"
    return out


def render_readout(data=None):
    """A portable human-readable, evidence-linked receipt (no copied primary passages)."""
    d = data if data is not None else latest()
    text = [
        "# DeepDive: ten-company public evidence check",
        "",
        "This is a test of what a bounded retriever captured, not a claim that the whole reports were accurate.",
        "Two pre-existing source-backed checks per company. Missing evidence is unknown. No paid provider was called; metered dollars are unavailable.",
        "",
        "| Recorded phase | Checks with matching text | Unknown | Matching reference URL | Companies with evidence | HTTP attempts | Body bytes | Wall time |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for phase in PHASES:
        run = d["phases"].get(phase)
        if not run:
            continue
        s = run["summary"]
        u = s["usage"]
        text.append(
            f"| {phase} | {s['candidate_matches']}/{s['checks']} | {s['unknown']} | {s['exact_source_matches']}/{s['checks']} | {s['companies_with_source']}/{s['companies']} | {u['requests']} | {u['bytes']:,} | {run['wall_ms'] / 1000:.2f} s |"
        )
    run = d["phases"].get("director")
    if run:
        text += ["", "## Where to spot check", ""]
        for case in run["cases"]:
            keys = [f"[{x['key']}]({x['evidence_url']})" for x in case["checks"] if x.get("evidence_url")]
            text.append(
                f"- **{case['company']}**: "
                + (", ".join(keys) if keys else "neither check established")
                + "; "
                + str(sum(x["state"] == "unknown" for x in case["checks"]))
                + " unknown."
            )
    t = d.get("targeted_retest")
    if t:
        s0 = t["before"]
        s1 = t["after"]
        text += [
            "",
            "## Four-company targeted retest",
            "",
            t["scope"],
            f"Matching checks: {s0['candidate_matches']}/{s0['checks']} to {s1['candidate_matches']}/{s1['checks']}. "
            f"The retest used {s1['usage']['requests']} additional requests over {t['run']['wall_ms'] / 1000:.2f} seconds.",
        ]
        for case in t["run"]["cases"]:
            states = case.get("director_state", {}).get("section_states", {})
            text.append("- " + case["company"] + ": " + ", ".join(k + "=" + v for k, v in states.items()))
    f = d.get("final_run")
    if f:
        s = f["summary"]
        u = s["usage"]
        text += [
            "",
            "## Full DirectorStore run",
            "",
            f["scope"],
            f"Matching excerpts {s['candidate_matches']}/{s['checks']}, including {s['exact_source_matches']} on the exact gold URL. "
            f"{s['unknown']} unknown. {u['requests']} HTTP attempts, {u['bytes']:,} accounted body bytes, {f['run']['wall_ms'] / 1000:.2f} seconds.",
            "Live section states: " + ", ".join(f"{n} {k}" for k, n in f["section_states"].items()) + ".",
        ]
    v = d.get("offline_verification")
    if v:
        text += ["", "## Frozen-receipt verification", "", v["interpretation"]]
        for ph, x in v["phases"].items():
            text.append(
                f"- {ph}: {x['single_source']} single-source substantive observations, {x['corroborated']} independently corroborated; no new requests."
            )
    text += ["", "## Reading the numbers", "", *["- " + x for x in d.get("limitations", [])]]
    return "\n".join(text) + "\n"


def matched_deccan_replay():
    """Frozen Dec24 public receipts, same selected passages/period/budget; no network or writes."""
    from director_verify import verify_claims
    import hashlib

    data = json.loads((Path(__file__).parent / "benchmark_data" / "deccan-dec24-matched-receipts.json").read_text())
    ss = data["source_receipts"]
    hashval = hashlib.sha256(
        json.dumps(ss, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    if hashval != data["receipt_set_sha256"]:
        raise ValueError("Frozen evidence receipts have changed.")
    out = verify_claims({"name": data["company"], "domain": data["domain"]}, ss, as_of=data["cutoff"])
    baseline = data["baseline_25_section_states"]
    states = {}
    for field in baseline:
        facts = [c for c in out["claims"] if c["field"] == field and c["state"] != "abstained"]
        states[field] = {
            "state": "corroborated"
            if any(c["state"] == "corroborated" for c in facts)
            else "attributed"
            if any(c["state"] == "single_source" for c in facts)
            else "conflicted"
            if facts
            else "unresolved",
            "claims": [
                {
                    "value": x["value"],
                    "status": x["state"],
                    "source_ids": x["source_ids"],
                    "origin_assessment": x["origin_assessment"],
                }
                for x in facts
            ],
        }
    return {
        "study": "Matched Dec 24 Deccan receipt replay",
        "cutoff": data["cutoff"],
        "receipt_set_sha256": hashval,
        "capture_source_count": len(ss),
        "fields": list(baseline),
        "original_usage": data["original_usage"],
        "baseline": baseline,
        "after": states,
        "strict_coverage": {
            "before": sum(s in ("corroborated", "attributed") for s in baseline.values()),
            "after": sum(x["state"] in ("corroborated", "attributed") for x in states.values()),
            "denominator": len(baseline),
        },
        "independent_claims": sum(x["status"] == "corroborated" for f in states.values() for x in f["claims"]),
        "network_requests_in_replay": 0,
        "paid_calls": 0,
        "model_calls": 0,
        "limitation": "Same captured passages used during development; this is a paired regression control, not held-out validation or a new live scan. Issuer wire, transaction counsel and repeated financing reports do not constitute independent proof; recognized fiscal revenue remains unknown.",
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--matched-deccan-replay", action="store_true")
    p.add_argument("--run", choices=ALL_PHASES)
    p.add_argument("--allow-public-web", action="store_true")
    p.add_argument("--save", type=Path)
    args = p.parse_args()
    if args.matched_deccan_replay:
        print(json.dumps(matched_deccan_replay(), ensure_ascii=False, indent=2))
        raise SystemExit
    if args.run:
        result = run_suite(args.run, consent=args.allow_public_web)
        if args.save:
            temp = args.save.with_suffix(".tmp")
            temp.write_text(json.dumps(result, sort_keys=True, indent=2, ensure_ascii=False) + "\n")
            temp.replace(args.save)
        print(json.dumps(result["summary"]))
    else:
        result = latest()
        print(json.dumps(result["comparison"] or {"status": result["status"]}))
