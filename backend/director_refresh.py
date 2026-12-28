"""Plan selective research refreshes locally. Flags are review requests, never revised facts.

Callers supply approved stored captures/structured results only. Recompute the plan on
the server before approval; fingerprints detect changed inputs, they are not credentials.
No network, process, filesystem, provider or human-review-note access in this module.
"""

import hashlib
import hmac
import json
import re
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qsl, urlsplit
from evidence import canonical_url, _measure

_UNRESOLVED = {
    "attributed",
    "conflicted",
    "investigating",
    "pending",
    "single_source",
    "unconfirmed",
    "needs_sources",
    "unknown",
    "unresolved",
    "abstained",
    "contradicted",
    "blocked",
    "failed",
    "partial",
    "insufficient",
    "needs_review",
    "conflicting",
    "open",
    "stale",
    "retracted",
    "withdrawn",
    "disputed",
}
_VOLATILE = {
    "headcount",
    "revenue",
    "funding",
    "users_reach",
    "pricing",
    "leadership",
    "product",
    "ownership",
    "availability",
}
_RELATIVE = {
    "current",
    "latest",
    "today",
    "unknown",
    "unspecified",
    "n/a",
    "not stated",
    "not reported",
    "not disclosed",
    "none",
    "present",
    "now",
    "ongoing",
    "as of today",
}
_ERROR = {
    "failed",
    "error",
    "blocked",
    "unauthorized",
    "paywalled",
    "restricted",
    "not_found",
    "removed",
    "gone",
    "unavailable",
}
_RETRACT = {"retracted", "withdrawn"}
SCOPE_NOTE = "Review flags do not change any claim. A different page, missing text, or failed request is not a retraction. Only selected sections may be rerun."


def _text(v, cap=450):
    if isinstance(v, str):
        return " ".join(v.split())[:cap]
    if v is None:
        return ""
    if type(v) in (int, float, bool):
        return str(v)[:cap]
    return ""


def _hash(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _objs(value, limit=2000):
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > limit or any(not isinstance(x, dict) for x in value):
        raise ValueError("Invalid or oversized structured research list.")
    return value


def _ids(value):
    if not isinstance(value, (list, tuple)):
        return []
    return list(dict.fromkeys(_text(x, 200) for x in value if isinstance(x, str) and x.strip()))


def _url(v):
    if not isinstance(v, str) or len(v) > 2200:
        return ""
    try:
        u = canonical_url(v)
        if any(
            re.search(r"(?i)(token|api[-_]?key|signature|password|secret|credential)", k)
            for k, _ in parse_qsl(urlsplit(u).query)
        ):
            return ""
        return u
    except (ValueError, TypeError):
        return ""


def _domain(v):
    v = _text(v, 300)
    if not v:
        return ""
    u = _url(v if "://" in v else "https://" + v)
    if not u:
        return ""
    return (urlsplit(u).hostname or "").casefold()


def _day(v):
    if not isinstance(v, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(T[^ ]{1,35})?", v):
        return None
    try:
        if "T" not in v:
            return date.fromisoformat(v)
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return (dt.astimezone(timezone.utc) if dt.tzinfo else dt).date()
    except (ValueError, OverflowError):
        return None


def _instant(v):
    if not isinstance(v, str) or "T" not in v or not _day(v):
        return None
    dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    return dt.astimezone(timezone.utc) if dt.tzinfo else None


def _timestamp(x):
    v = x.get("retrieved_at") or x.get("retrieved_on") or x.get("accessed_on") or ""
    return v if _day(v) else ""


def _digestval(v):
    return v.lower() if isinstance(v, str) and re.fullmatch("[A-Fa-f0-9]{64}", v) else ""


def _index(rows):
    ids = {}
    urls = defaultdict(list)
    for i, r in enumerate(rows):
        orig = _url(r.get("requested_url") or r.get("url") or r.get("source_url"))
        final = _url(r.get("final_url") or r.get("url") or orig)
        if not orig or not final:
            continue
        sid = _text(r.get("id") or r.get("local_id") or r.get("source_id"), 200) or "source-" + str(i + 1)
        code = r.get("http_status")
        status = _text(r.get("status") or r.get("state")).casefold()
        if "error" in r and r.get("error") or type(code) is int and code >= 400:
            status = "unavailable"
        x = dict(
            id=sid,
            url=orig,
            final_url=final,
            at=_timestamp(r),
            status=status,
            current=r.get("current") is not False,
            normalized=_digestval(r.get("normalized_text_sha256")),
            content=_digestval(r.get("content_sha256")),
        )
        if sid in ids and ids[sid] != x:
            raise ValueError("Ambiguous source ID; each capture must have a unique identifier.")
        ids[sid] = x
        if x not in urls[orig]:
            urls[orig].append(x)
    return ids, urls


def _same_metric_key(entity, name, period, basis, unit):
    n = _text(entity.get("name"), 200).casefold()
    d = _domain(entity.get("domain"))
    f = _text(name, 120).casefold()
    p = _text(period, 160).casefold()
    if not all((n, d, f, p)) or p in _RELATIVE or "unspecified" in p or p.startswith(("accessed ", "retrieved ")):
        return None
    if not re.search(r"(?<![0-9])(?:1[0-9]{3}|2[0-9]{3})(?![0-9])", p):
        return None
    return n, d, f, p, _text(basis, 160).casefold(), _text(unit, 120).casefold()


def _claim(c, default_entity, source_idx, section_ids=()):
    raw_entity = c.get("entity")
    ent = (
        raw_entity
        if isinstance(raw_entity, dict)
        else {
            "name": c.get("company") or default_entity.get("name"),
            "domain": c.get("domain") or default_entity.get("domain"),
        }
    )
    f = _text(c.get("field") or c.get("metric"), 120)
    val = c.get("value")
    state = _text(c.get("state") or c.get("verdict"), 64).casefold()
    period = _text(c.get("period"), 160)
    unit = _text(c.get("unit"), 120)
    basis = _text(c.get("basis"), 160)
    key = _same_metric_key(ent, f, period, basis, unit)
    ids = _ids(c.get("source_ids") or c.get("evidence_ids"))
    citations = _objs(c.get("citations")) + _objs(c.get("sources"))
    ids = list(
        dict.fromkeys(
            ids
            + [
                r["source_id"]
                for r in citations
                if isinstance(r.get("source_id"), str) and r["source_id"] in source_idx
            ]
        )
    )
    urls = {source_idx[i]["url"] for i in ids if i in source_idx}
    urls.update(filter(None, (_url(r.get("url")) for r in citations)))
    cid = (
        _text(c.get("id") or c.get("claim_id"), 200)
        or "c-" + _hash([key, _text(ent.get("name")), f, period, section_ids])[:20]
    )
    norm = c.get("normalized_value")
    numeric = None
    # A numeric range/unit is comparable only on an exact entity/field/period/basis/unit key.
    if norm is not None and unit and basis and type(norm) in (str, float, int):
        try:
            a = Decimal(str(norm))
            numeric = (unit.casefold() + " / " + basis.casefold(), a, a) if a.is_finite() else None
        except InvalidOperation:
            pass
    if numeric is None and (val is not None or c.get("range")):
        try:
            numeric = _measure(
                f, {"state": state, "range": c.get("range"), "value": str(val) if val is not None else None}
            )
        except (InvalidOperation, TypeError, ValueError):
            pass
    return dict(
        id=cid,
        key=key,
        entity=_text(ent.get("name"), 200),
        domain=_domain(ent.get("domain")),
        field=f,
        period=period,
        basis=basis,
        unit=unit,
        state=state,
        value=_text(val),
        numeric=numeric,
        source_ids=ids,
        urls=sorted(urls),
        section_ids=list(dict.fromkeys(section_ids)),
    )


def _normalize(raw):
    if not isinstance(raw, dict):
        raise ValueError("Expected a structured research report.")
    d = raw.get("report") if isinstance(raw.get("report"), dict) else raw
    srcs = _objs(d.get("sources") or d.get("evidence"))
    source_idx, source_urls = _index(srcs)
    target = d.get("target") if isinstance(d.get("target"), dict) else {}
    scope = d.get("scope") if isinstance(d.get("scope"), dict) else {}
    ent = {
        "name": _text(
            d.get("company") or target.get("name") or scope.get("company") or d.get("entity") or raw.get("company"), 200
        ),
        "domain": _domain(
            d.get("homepage") or target.get("official_domain") or scope.get("domain") or raw.get("homepage")
        ),
    }
    secs = {}
    claims = []

    def section(sid, label, state="", ids=()):
        if sid in secs:
            raise ValueError("Duplicate report section ID.")
        secs[sid] = dict(id=sid, label=label, status=state, source_ids=list(ids), claim_ids=[])
        return secs[sid]

    if target:
        for i, co in enumerate([target] + _objs(d.get("peers"), 200)):
            company = _text(co.get("name"), 200)
            domain = _domain(co.get("official_domain"))
            sid = "target_facts" if i == 0 else "peer_" + _hash([company.casefold(), domain])[:12]
            s = section(sid, company + " facts", ids=_ids(co.get("evidence_ids")))
            facts = co.get("facts") or {}
            if not isinstance(facts, dict) or len(facts) > 200:
                raise ValueError("Invalid company facts.")
            for f, r in facts.items():
                if not isinstance(r, dict):
                    continue
                c = _claim({**r, "entity": {"name": company, "domain": domain}, "field": f}, ent, source_idx, [sid])
                claims.append(c)
                s["claim_ids"].append(c["id"])
        for key in ("keywords", "signature_concepts", "tofu_themes"):
            if d.get(key):
                rows = _objs(d[key])
                section(
                    key,
                    key.replace("_", " ").capitalize(),
                    ids=list(dict.fromkeys(i for r in rows for i in _ids(r.get("evidence_ids")))),
                )
        if d.get("gaps"):
            section("gaps", "Unresolved research gaps", "unresolved")
    else:
        for j, s in enumerate(_objs(d.get("sections"), 250)):
            sid = _text(s.get("id") or s.get("section_id"), 120) or "section_" + str(j + 1)
            sec = section(
                sid,
                _text(s.get("label") or s.get("title") or sid, 180),
                _text(s.get("state") or s.get("status")).casefold(),
                _ids(s.get("source_ids")),
            )
            sec["claim_ids"] = _ids(s.get("claim_ids"))
            for n, r in enumerate(_objs(s.get("rows"))):
                rc = {
                    **r,
                    "id": r.get("id") or r.get("claim_id") or sid + "_row_" + str(n + 1),
                    "field": r.get("field") or r.get("metric") or r.get("label"),
                    "value": r.get("value") if r.get("value") is not None else r.get("detail"),
                    "state": r.get("state") or r.get("verdict"),
                }
                c = _claim(rc, ent, source_idx, [sid])
                claims.append(c)
                sec["claim_ids"].append(c["id"])
        raw_claims = d.get("claims")
        if raw_claims is None and isinstance(raw.get("verification"), dict):
            raw_claims = raw["verification"].get("claims")
        raw_claims = _objs(raw_claims)
        if not secs and raw_claims:
            section("findings", "Reported findings")
        for r in raw_claims:
            rid = _text(r.get("id") or r.get("claim_id"), 200)
            named = (
                set(_ids(r.get("section_ids")) + [r.get("section_id")])
                if isinstance(r.get("section_id"), (str, type(None)))
                else set(_ids(r.get("section_ids")))
            )
            memberships = [sid for sid, s in secs.items() if rid in s["claim_ids"] or sid in named]
            if not memberships and len(secs) == 1:
                memberships = list(secs)
            c = _claim(r, ent, source_idx, memberships)
            claims.append(c)
            for sid in memberships:
                if c["id"] not in secs[sid]["claim_ids"]:
                    secs[sid]["claim_ids"].append(c["id"])
        if not raw_claims and d.get("gaps") and "gaps" not in secs:
            section("gaps", "Unresolved research gaps", "unresolved")
    if len(claims) > 5000 or len(secs) > 400:
        raise ValueError("Report exceeds the bounded refresh limits.")
    if len({c["id"] for c in claims}) != len(claims):
        raise ValueError("Ambiguous claim IDs in report.")
    return d, ent, secs, claims, source_idx, source_urls


def _representative(rows):
    live = [x for x in rows if x["current"]] or rows
    if not live:
        return None, False
    if len(live) == 1:
        return live[0], False
    # Disjoint excerpts may legitimately share a single version and different local reference IDs.
    # Without a comparable fingerprint or in the presence of incompatible active versions, abstain.
    signatures = {
        (x["final_url"], x["status"], ("normalized", x["normalized"]) if x["normalized"] else ("bytes", x["content"]))
        for x in live
    }
    if len(signatures) != 1 or not next(iter(signatures))[2][1]:
        return None, True
    return max(live, key=lambda x: x["at"]), False


def _source_change(url, old, new, asof):
    base, old_ambiguous = _representative(old)
    r, new_ambiguous = _representative(new)
    at = base["at"] if base else ""
    nat = r["at"] if r else ""
    dates_ok = not (at and nat and _day(nat) < _day(at))
    a, b = _instant(at), _instant(nat)
    if a and b and b < a:
        dates_ok = False
    if r and _day(nat) and _day(nat) > asof:
        dates_ok = False
    if old_ambiguous or new_ambiguous:
        status = "ambiguous_receipts"
    elif not r:
        status = "not_checked"
    elif not dates_ok:
        status = "out_of_order"
    elif not nat:
        status = "undated_receipt"
    elif r["status"] in _ERROR:
        status = "unavailable"
    elif r["status"] in _RETRACT:
        status = "retraction_notice"
    elif not base:
        status = "new_source"
    elif r["final_url"] != base["final_url"]:
        status = "destination_changed"
    elif r["normalized"] and base["normalized"]:
        status = "unchanged" if r["normalized"] == base["normalized"] else "text_changed"
    elif r["content"] and base["content"]:
        status = "unchanged" if r["content"] == base["content"] else "bytes_changed"
    else:
        status = "no_comparable_baseline"
    return dict(
        url=url,
        status=status,
        prior_ids=[i["id"] for i in old],
        current_ids=[i["id"] for i in new],
        prior_at=at or None,
        current_at=nat or None,
        prior_final_url=base["final_url"] if base else None,
        current_final_url=r["final_url"] if r else None,
        prior_hash=(base["normalized"] or base["content"] or None) if base else None,
        current_hash=(r["normalized"] or r["content"] or None) if r else None,
        prior_hash_kind=("normalized_text" if base["normalized"] else "response_bytes" if base["content"] else None)
        if base
        else None,
        current_hash_kind=("normalized_text" if r["normalized"] else "response_bytes" if r["content"] else None)
        if r
        else None,
    )


_SOURCE_REASON = {
    "text_changed": "Cited public page text changed.",
    "bytes_changed": "Cited response bytes changed; visible text may not have changed.",
    "retraction_notice": "A refreshed receipt flags a withdrawal; verify its scope manually.",
    "unavailable": "A cited public source was unavailable; absence is not retraction.",
    "out_of_order": "Receipt dates cannot establish a newer view.",
    "undated_receipt": "New receipt lacks a valid capture date.",
    "ambiguous_receipts": "Multiple receipts cannot be compared unambiguously.",
    "destination_changed": "The cited page now resolves to a different URL.",
    "no_comparable_baseline": "A fresh capture exists, but the prior report had no comparable content fingerprint.",
}


def build_refresh_plan(
    prior_report, current_sources, *, prior_run_id="", current_report=None, as_of=None, max_age_days=90
):
    """Return a content-bound review preview. No fetching; accepts only caller-approved captures."""
    now = datetime.now(timezone.utc).date() if as_of is None else _day(as_of)
    if not now or type(max_age_days) is not int or not 1 <= max_age_days <= 3650:
        raise ValueError("Provide a valid as-of date and positive freshness window.")
    d, ent, sections, claims, srcs, oldurls = _normalize(prior_report)
    _, newurls = _index(_objs(current_sources, 500))
    deltas = {
        u: _source_change(u, oldurls.get(u, []), newurls.get(u, []), now) for u in sorted(set(oldurls) | set(newurls))
    }
    approved = {
        u
        for u, s in deltas.items()
        if s["current_ids"]
        and s["status"] not in {"unavailable", "undated_receipt", "out_of_order", "ambiguous_receipts"}
    }
    current_by_key = defaultdict(list)
    unbound_keys = set()
    if current_report is not None:
        _, _, _, newclaims, _, declared = _normalize(current_report)
        for c in newclaims:
            if not c["key"]:
                continue
            relevant = set(c["urls"]) & approved
            bound = False
            for u in relevant:
                captures = newurls[u]
                decls = declared.get(u, [])
                a, _ = _representative(captures)
                b, _ = _representative(decls)
                if not a or not b:
                    continue
                if a["final_url"] != b["final_url"]:
                    continue
                # Same URL is not the same version. Never call old, unbound report text a conflict.
                if a["normalized"] and b["normalized"]:
                    matches = a["normalized"] == b["normalized"]
                else:
                    matches = bool(a["content"] and b["content"] and a["content"] == b["content"])
                if matches:
                    bound = True
                    break
            if bound:
                current_by_key[c["key"]].append(c)
            elif relevant:
                unbound_keys.add(c["key"])
    report_flags = []
    section_flags = defaultdict(set)
    affected_ids = defaultdict(set)
    affected_srcs = defaultdict(set)

    def reasons_for(urls):
        return [(deltas[u]["status"], u) for u in urls if u in deltas and deltas[u]["status"] in _SOURCE_REASON]

    for sid, s in sections.items():
        if s["status"] in _UNRESOLVED:
            section_flags[sid].add("section_unresolved")
        for reason, u in reasons_for(srcs[i]["url"] for i in s["source_ids"] if i in srcs):
            section_flags[sid].add(reason)
            affected_srcs[sid].update(deltas[u]["prior_ids"])
    for c in claims:
        findings = set()
        matched = None
        new_value = None
        receipts = []
        for u in c["urls"]:
            baseline = [srcs[i] for i in c["source_ids"] if i in srcs and srcs[i]["url"] == u]
            delta = _source_change(u, baseline, newurls.get(u, []), now) if baseline else deltas.get(u)
            if not delta:
                continue
            if delta["status"] in _SOURCE_REASON:
                findings.add(delta["status"])
                receipts.append(delta)
            elif delta["status"] == "not_checked" and baseline and not any(x["current"] for x in baseline):
                findings.add("superseded_capture")
                receipts.append(delta)
        if c["state"] in _UNRESOLVED:
            findings.add("prior_unresolved")
        if (
            c["field"] in _VOLATILE
            and not c["period"].strip().isdigit()
            and not re.match(r"(?i)^(?:FY\s*\d{4}|Q[1-4]\s*\d{4}|\d{4}-\d{2})", c["period"])
        ):
            # Old historical statistics do not become wrong simply because time passed.
            dates = []
            for u in c["urls"]:
                s = deltas.get(u, {})
                day = _day(s.get("current_at")) if u in approved else _day(s.get("prior_at"))
                if day:
                    dates.append(day)
            if dates and (now - max(dates)).days > max_age_days:
                findings.add("source_stale")
        candidates = current_by_key[c["key"]] if c["key"] else []
        if c["key"] in unbound_keys:
            findings.add("unbound_current_claim")
        if len(candidates) > 1:
            findings.add("ambiguous_claim")
        if len(candidates) == 1:
            cur = candidates[0]
            matched = cur["id"]
            new_value = cur["value"] or None
            if cur["state"] in _RETRACT:
                findings.add("claim_retraction_notice")
            elif cur["state"] == "contradicted":
                findings.add("conflicting_receipts")
            elif cur["state"] in _UNRESOLVED:
                findings.add("current_unresolved")
            elif c["numeric"] and cur["numeric"] and c["numeric"][0] == cur["numeric"][0]:
                a, b = c["numeric"], cur["numeric"]
                if a[2] < b[1] or b[2] < a[1]:
                    findings.add("conflicting_values")
            elif cur["value"] and c["value"] and cur["value"] != c["value"]:
                findings.add("wording_or_measure_changed")
        if not findings:
            continue
        for sid in c["section_ids"]:
            section_flags[sid].update(findings)
            affected_ids[sid].add(c["id"])
            affected_srcs[sid].update(c["source_ids"])
        report_flags.append(
            dict(
                id=c["id"],
                entity=c["entity"],
                domain=c["domain"],
                metric=c["field"],
                period=c["period"] or None,
                basis=c["basis"] or None,
                unit=c["unit"] or None,
                state="needs_review",
                reasons=sorted(findings),
                prior_value=c["value"] or None,
                current_value=new_value,
                matched_id=matched,
                section_ids=c["section_ids"],
                source_ids=c["source_ids"],
                urls=c["urls"],
                source_receipts=receipts,
                comparable_key=list(c["key"]) if c["key"] else None,
            )
        )
    labels = {
        **_SOURCE_REASON,
        "superseded_capture": "This claim still cites a superseded copy; no newer approved receipt was compared.",
        "section_unresolved": "This section is not resolved.",
        "prior_unresolved": "Prior claim lacks independent resolution.",
        "source_stale": "The most recent checked evidence for this time-sensitive metric is outside the freshness window.",
        "ambiguous_claim": "Several refreshed claims match this exact scope; do not choose one automatically.",
        "unbound_current_claim": "Same claim scope appears in another report but its evidence could not be bound to the approved capture version.",
        "claim_retraction_notice": "A structured, capture-linked result explicitly flags retraction; verify scope.",
        "conflicting_receipts": "Approved, capture-linked statements disagree; original finding is unchanged.",
        "current_unresolved": "The refreshed report could not resolve this specific claim.",
        "conflicting_values": "Same entity, metric, period, unit and basis; reported numeric values do not overlap.",
        "wording_or_measure_changed": "The recorded interpretation changed, but the values cannot be compared numerically.",
    }
    for flag in report_flags:
        flag["reason_labels"] = [labels[k] for k in flag["reasons"]]
    rows = []
    for sid, s in sections.items():
        if section_flags[sid]:
            rows.append(
                dict(
                    id=sid,
                    label=s["label"],
                    state="needs_review",
                    reasons=sorted(section_flags[sid]),
                    claim_ids=sorted(affected_ids[sid]),
                    source_ids=sorted(affected_srcs[sid] or s["source_ids"]),
                    reason_labels=[labels[k] for k in sorted(section_flags[sid])],
                )
            )
    result = dict(
        schema_version=1,
        prior_run_id=_text(prior_run_id or prior_report.get("id") or d.get("id"), 200),
        prior_revision=prior_report.get("revision", d.get("revision")),
        prior_hash=_text(prior_report.get("report_hash") or d.get("hash") or _hash(d), 128),
        prior_digest=_hash(d),
        current_report_digest=_hash(current_report) if current_report is not None else None,
        approved_receipts_digest=_hash(current_sources),
        subject=ent["name"],
        as_of=now.isoformat(),
        max_age_days=max_age_days,
        section_ids=[r["id"] for r in rows],
        sections=rows,
        claims=report_flags,
        source_changes=list(deltas.values()),
        summary=dict(
            total_sections=len(sections),
            affected_sections=len(rows),
            preserved_sections=len(sections) - len(rows),
            total_claims=len(claims),
            review_claims=len(report_flags),
            unassigned_review_claims=sum(not f["section_ids"] for f in report_flags),
            newly_supplied_sources=len(current_sources),
        ),
        unchanged_section_ids=[sid for sid in sections if not section_flags[sid]],
        note=SCOPE_NOTE,
    )
    result["fingerprint"] = _hash(result)
    return result


def approve_refresh(plan, fingerprint, *, consent=False, section_ids=None):
    """Bind explicit subset consent to an unmodified, server-recomputed preview."""
    if consent is not True:
        raise ValueError("Approve the selected refresh scope first.")
    if not isinstance(plan, dict) or not _digestval(fingerprint):
        raise ValueError("A valid refresh preview fingerprint is required.")
    stored = plan.get("fingerprint")
    if (
        not isinstance(stored, str)
        or not hmac.compare_digest(_hash({k: v for k, v in plan.items() if k != "fingerprint"}), stored)
        or not hmac.compare_digest(stored, fingerprint)
    ):
        raise ValueError("Refresh preview changed. Review the current plan again.")
    req = plan["section_ids"] if section_ids is None else section_ids
    if (
        not isinstance(req, list)
        or not req
        or len(req) > 400
        or any(not isinstance(s, str) for s in req)
        or len(set(req)) != len(req)
        or not set(req) <= set(plan["section_ids"])
    ):
        raise ValueError("Select one or more distinct affected sections; unchanged sections cannot be rerun.")
    rows = [
        dict(s, claim_ids=list(s["claim_ids"]), source_ids=list(s["source_ids"]), reasons=list(s["reasons"]))
        for s in plan["sections"]
        if s["id"] in req
    ]
    r = dict(
        plan_fingerprint=fingerprint,
        prior_run_id=plan["prior_run_id"],
        prior_revision=plan["prior_revision"],
        prior_hash=plan["prior_hash"],
        section_ids=[s["id"] for s in rows],
        sections=rows,
        claim_ids=sorted({k for s in rows for k in s["claim_ids"]}),
        source_ids=sorted({k for s in rows for k in s["source_ids"]}),
        state="approved_scope",
        note="No execution or expenditure has occurred. Run only this scope under the separately approved request budget.",
    )
    r["approval_fingerprint"] = _hash(r)
    return r
