"""Bounded, source-linked intelligence. Local synthesis is deterministic and never sends a prompt.
Discovery returns unverified leads; explicitly consented collection uses DeepDive's existing
public-page verifier. Imported observations are researcher attestations, not fresh verification.
"""

from __future__ import annotations
import argparse
from collections import Counter
from contextlib import closing, suppress
import datetime as dt
import hashlib
import json
import os
import ipaddress
import math
import http.client
from pathlib import Path
import re
import socket
import sys
import threading
import time
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

CHANNELS = {"x": "X / Twitter", "reddit": "Reddit", "web": "News, blogs & articles", "youtube": "YouTube"}
ACCESS = ("lead", "metadata", "observed")
STATES = ("documented", "company_reported", "inferred", "unknown", "source_observation")
EMPTY = "No matching items in this run. This is not evidence that no activity exists."
NOISE = set(
    "a an the about what where why when which who how does did for to and or in as at by of under than from out with into without on some any it is are have has can be will sources research study project different public reports top most explore compare comparison identify give me show learn between find please current companies company known used use vs across what could might such their its etc".split()
)
MAX_RECORDS = 500


def _text(v, n, what, required=False):
    if v is None:
        v = ""
    if not isinstance(v, str) or len(v) > n or any(ord(c) < 32 and c not in "\t\r\n" for c in v):
        raise ValueError(f"{what} must be text up to {n} characters.")
    v = " ".join(v.split())
    if required and not v:
        raise ValueError(f"{what} is required.")
    return v


def _id(v, what="ID"):
    if not isinstance(v, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,95}", v):
        raise ValueError(f"Invalid {what}.")
    return v


def _list(v, n, what):
    if not isinstance(v, list) or len(v) > n:
        raise ValueError(f"{what} must be an array of at most {n} items.")
    return v


def _notes(v):
    if not v:
        return []
    if isinstance(v, str):
        v = [v]
    return [_text(x, 1200, "Limitation", True) for x in _list(v, 100, "Limitations")]


def _whole(v, lo, hi, name):
    if type(v) is not int or not lo <= v <= hi:
        raise ValueError(f"{name} must be an integer from {lo} to {hi}.")
    return v


def _limits(obj):
    if not isinstance(obj, dict) or set(obj) - {"per_source", "total", "token_budget"}:
        raise ValueError("Invalid limit fields.")
    caps = obj.get("per_source", {})
    if not isinstance(caps, dict) or set(caps) - set(CHANNELS):
        raise ValueError("Unknown source channel in limits.")
    return {
        "per_source": {ch: _whole(caps.get(ch, 10), 0, 50, ch + " cap") for ch in CHANNELS},
        "total": _whole(obj.get("total", 20), 1, 100, "Total cap"),
        "token_budget": _whole(obj.get("token_budget", 8000), 256, 64000, "Context budget"),
    }


def _date(s):
    if not s:
        return None
    v = _text(s, 40, "Date")
    try:
        if len(v) == 10:
            dt.date.fromisoformat(v)
        else:
            dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Use an ISO calendar date or timestamp.") from None
    return v


def _source_date(v):
    """Do not turn a month- or year-only publication/statement into a fictitious day."""
    if v is None or v == "":
        return None
    if isinstance(v, str) and re.fullmatch(r"[0-9]{4}(?:-(?:0[1-9]|1[0-2]))?", v):
        if 1 <= int(v[:4]) <= 9999:
            return v
    return _date(v)


def _time_window(v):
    """UTC dates/times as a closed uncertainty interval; naive timestamps are UTC."""
    import calendar

    if not v:
        return (None, None)
    utc = dt.timezone.utc
    if len(v) in (4, 7, 10):
        y = int(v[:4])
        m = int(v[5:7]) if len(v) >= 7 else 1
        d = int(v[8:10]) if len(v) == 10 else 1
        lastm = m if len(v) >= 7 else 12
        lastd = d if len(v) == 10 else calendar.monthrange(y, lastm)[1]
        return dt.datetime(y, m, d, tzinfo=utc), dt.datetime(y, lastm, lastd, 23, 59, 59, 999999, tzinfo=utc)
    stamp = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    stamp = stamp.replace(tzinfo=utc) if stamp.tzinfo is None else stamp.astimezone(utc)
    return stamp, stamp


def _chronology(r, cut):
    if cut is None:
        return True, None
    captured = _time_window(r.get("observed_at"))[1]
    pub = r.get("published_at")
    if not pub and (captured is None or captured > cut):
        return False, "Publication date unknown and no observation known to predate cutoff."
    for key in ("published_at", "statement_at", "updated_at", "event_at", "as_of"):
        if not r.get(key):
            continue
        first, last = _time_window(r[key])
        if first > cut:
            return False, "Dated after cutoff: " + key + "."
        if last > cut and (captured is None or captured > cut):
            return False, "Date precision straddles cutoff: " + key + "."
    if not pub:
        return True, "Undated publication; imported observation dated by cutoff, not independently archived."
    if captured is None or captured > cut:
        return (
            True,
            "Pre-cutoff publication reviewed retrospectively or observation date unknown; historical version not independently verified.",
        )
    return (
        True,
        "Source dated by cutoff; timestamp and observation are supplied evidence, not independent version verification.",
    )


def _named_in_topic(name, topic):
    return re.search(r'(?<!\w)' + re.escape(name.casefold()) + r'(?!\w)', topic.casefold()) is not None


def _tokens(s):
    return {t for t in re.findall(r"[^\W_]+", s.casefold()) if t not in NOISE and (len(t) > 1 or t.isdigit())}


# A source passage and an imported annotation have different evidentiary weight.
# This is an intentionally conservative gate, NOT a semantic contract adjudicator.
_MONEY = re.compile(
    r"(?:[$€£₹]|\b(?:USD|EUR|GBP|INR|CAD)\s*)\s*[+-]?[0-9]|\b[0-9][0-9.,]*(?:\s*(?:[kmb]|million|billion|thousand))?\s*(?:dollars?|USD|EUR|GBP|rupees?)\b",
    re.I,
)
_TRANSACTION = re.compile(
    r"\b(signed|purchased|bought|sold|awarded|paid|pays|commissioned|contracted|committed|ordered|invoiced|booked|buyer contract|customer contract|deal value|contract value|annual consideration|procurement award)\b",
    re.I,
)


def _financial_narrative(text, observations):
    """Verbatim text, even when retained, is attributable, not signed-amount proof."""
    if not (_MONEY.search(text) and _TRANSACTION.search(text)):
        return "ordinary"
    norm = " ".join(text.casefold().split())
    # A signed label or an identical number elsewhere is not an entailment signal.
    # Only surface affirmative buyer commitments as attributable SOURCE context;
    # a substring without the sentence's negation/attribution is insufficient.
    for passage in observations:
        if norm == " ".join(passage.casefold().split()):
            return "source_only"
    return "withhold"


def _topic(b):
    if not isinstance(b, dict):
        raise ValueError("Expected a JSON object.")
    return _text(b.get("topic"), 400, "Topic", True)


def _url(raw):
    """Canonical citation link; no credentials/ports/opaque query tokens. Never makes a request."""
    if not isinstance(raw, str) or len(raw) > 2048 or any(ord(c) <= 32 or ord(c) == 127 for c in raw) or "\\" in raw:
        raise ValueError("Use a public HTTPS link.")
    p = urlsplit(raw)
    try:
        hn = (p.hostname or "").encode("idna").decode("ascii").lower().rstrip(".")
        if (
            p.scheme != "https"
            or p.username is not None
            or p.password is not None
            or p.port not in (None, 443)
            or not hn
        ):
            raise ValueError()
        try:
            ip = ipaddress.ip_address(hn)
        except ValueError:
            ip = None
        if ip is not None:
            if not ip.is_global or ip.is_multicast or ip.is_reserved:
                raise ValueError()
            hn = "[" + hn + "]" if ip.version == 6 else hn
        elif (
            len(hn) > 253
            or "." not in hn
            or hn.split(".")[-1] in ("local", "internal", "localhost", "test", "invalid", "onion", "arpa")
            or not re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]{2,60}", hn.split(".")[-1])
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", c) for c in hn.split("."))
        ):
            raise ValueError()
        base = urlunsplit(("https", hn, quote(p.path or "/", safe="/:@-._~!$&'()*+,;=%"), "", ""))
    except (ValueError, UnicodeError):
        raise ValueError("Use a public HTTPS link without credentials or nonstandard ports.") from None
    z = urlsplit(base)
    host = z.hostname.removeprefix("www.")
    q = dict(parse_qsl(p.query, keep_blank_values=True, max_num_fields=40))
    clean = {
        k: v
        for k, v in q.items()
        if not k.startswith("utm_") and k not in ("si", "fbclid", "gclid", "ref", "source", "t", "feature")
    }
    if host in ("youtube.com", "m.youtube.com", "youtu.be"):
        vid = (
            clean.get("v")
            if host != "youtu.be" and z.path == "/watch"
            else z.path.strip("/")
            if host == "youtu.be"
            else z.path.split("/")[-1]
            if z.path.startswith(("/shorts/", "/live/", "/embed/"))
            else ""
        )
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid or ""):
            raise ValueError("Use a link to a specific YouTube video.")
        return "https://www.youtube.com/watch?v=" + vid, "youtube"
    if host in ("twitter.com", "mobile.twitter.com", "x.com", "mobile.x.com"):
        match = re.fullmatch(r"/([A-Za-z0-9_]{1,20})/status/(\d{1,22})/?", z.path)
        if not match:
            raise ValueError("Use a link to a specific public post on X.")
        return "https://x.com/" + match[1].lower() + "/status/" + match[2], "x"
    if host in ("reddit.com", "old.reddit.com", "new.reddit.com", "np.reddit.com", "redd.it"):
        match = (
            re.match(r"^/(?:r/[A-Za-z0-9_]+/)?comments/([a-z0-9]+)/?", z.path, re.I)
            if host != "redd.it"
            else re.fullmatch(r"/([a-z0-9]+)/?", z.path, re.I)
        )
        if not match:
            raise ValueError("Use a link to a specific public Reddit thread.")
        # Distinct comment links can have a different evidence target; preserve an explicit comment ID.
        parts = z.path.strip("/").split("/")
        ci = parts.index("comments") if "comments" in parts else -1
        comment = (
            parts[ci + 3] if ci >= 0 and len(parts) > ci + 3 and re.fullmatch(r"[a-zA-Z0-9]+", parts[ci + 3]) else ""
        )
        return "https://www.reddit.com/comments/" + match[1].lower() + (
            "/_/" + comment.lower() if comment else ""
        ) + "/", "reddit"
    if clean and not all(
        k in ("id", "p", "page", "article", "story", "doi") and re.fullmatch(r"[\w./-]{1,90}", v)
        for k, v in clean.items()
    ):
        raise ValueError("Use a canonical article URL without tracking or unsupported query parameters.")
    return base + ("?" + urlencode(sorted(clean.items())) if clean else ""), "web"


def canonical(raw):
    return _url(raw)[0]


def _record(raw):
    if not isinstance(raw, dict):
        raise ValueError("Each source must be an object.")
    url, ch = _url(raw.get("url"))
    if raw.get("channel", ch) != ch:
        raise ValueError(f"Channel does not match URL: expected {ch}.")
    access = raw.get("access", "lead")
    if access not in ACCESS:
        raise ValueError("Source access must be observed, metadata or lead.")
    obs = _text(raw.get("observation"), 3500, "Source observation")
    if access == "observed" and not obs:
        raise ValueError("Observed sources need an observation; otherwise mark them metadata or lead.")
    rid = _id(raw.get("id") or "s-" + hashlib.sha256(url.encode()).hexdigest()[:15], "source ID")
    result = {
        "id": rid,
        "channel": ch,
        "url": url,
        "title": _text(raw.get("title"), 400, "Source title", True),
        "observation": obs if access != "lead" else "",
        "access": access,
        "publisher": _text(raw.get("publisher"), 200, "Publisher") or urlsplit(url).hostname,
        "published_at": _source_date(raw.get("published_at")),
        "observed_at": _source_date(raw.get("observed_at")),
        "source_class": _text(raw.get("source_class"), 110, "Source class")
        or ("index result" if access == "lead" else "researcher-supplied record"),
        "provenance": "Index lead, not evidence"
        if access == "lead"
        else "Metadata only; full content not observed"
        if access == "metadata"
        else "Recorded source observation; not independently verified by this ranking run",
    }
    for key in ("statement_at", "event_at", "updated_at", "as_of"):
        if raw.get(key):
            result[key] = _source_date(raw[key])
    for key, n in (("source_group", 200), ("locator", 500), ("access_mode", 100), ("origin_role", 100)):
        if raw.get(key):
            result[key] = _text(raw[key], n, key)
    if raw.get("origin_url"):
        result["origin_url"] = canonical(raw["origin_url"])
    if raw.get("transcript_source_url"):
        result["transcript_source_url"] = canonical(raw["transcript_source_url"])
    # Keep an explicit PDF page or source locator without treating fragments as publishers.
    fragment = urlsplit(raw["url"]).fragment
    if re.fullmatch(r"page=[1-9][0-9]{0,4}", fragment):
        result["page_locator"] = fragment
        result["citation_url"] = url + "#" + fragment
    if raw.get("retrieval_note"):
        result["retrieval_note"] = _text(raw["retrieval_note"], 800, "Retrieval note")
    if raw.get("capture") is not None:
        c = raw["capture"]
        if (
            not isinstance(c, dict)
            or not isinstance(c.get("receipt_id"), str)
            or not re.fullmatch("[a-f0-9]{32}", c["receipt_id"])
            or not isinstance(c.get("content_sha256"), str)
            or not re.fullmatch("[a-f0-9]{64}", c["content_sha256"])
        ):
            raise ValueError("Invalid capture reference.")
        start = _whole(c.get("start"), 0, 8000000, "Excerpt start")
        end = _whole(c.get("end"), start, 8000000, "Excerpt end")
        if end - start != len(obs):
            raise ValueError("Capture offsets do not match the recorded excerpt length.")
        result["capture"] = {
            "receipt_id": c["receipt_id"],
            "requested_url": canonical(c.get("requested_url")),
            "content_sha256": c["content_sha256"],
            "start": start,
            "end": end,
            "verification": "Reference supplied in input; not revalidated against the originating receipt by this offline run.",
        }
    return result


def _origin_assess(rows):
    """Conservative origin families: deduplicate declared work, a work's URL or identical
    long passages. Different URLs or source_group strings NEVER prove independent testimony."""
    n = len(rows)
    parent = list(range(n))
    atomic = {}
    known = [False] * n
    tags = [set() for _ in rows]

    def find(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def alias(key, i, reason, declared=False):
        if key in atomic:
            j = atomic[key]
            parent[find(j)] = find(i)
            tags[i].add(reason)
            tags[j].add(reason)
            known[i] = known[j] = True
        else:
            atomic[key] = i
        if declared:
            tags[i].add(reason)
            known[i] = True

    for i, r in enumerate(rows):
        src = r.get("source_group")
        if src:
            alias(("family", src.casefold()), i, "reader-supplied family (not authenticated)", True)
        # An explicitly attributed first-party publication can supply an origin *organization*,
        # not proof that two different organizations independently established a result.
        # Never infer origin from a news site's hostname, a bylined interviewer, or an SEC host.
        primary_classes = {
            "original_research",
            "counterparty_research",
            "company_announcement",
            "company_research",
            "company_collateral",
            "vendor_case_study",
            "supplier_price_sheet",
            "seller_price_sheet",
            "seller_rate_card",
            "product_catalog",
            "research_index",
            "external_evaluator",
            "benchmark",
            "public_repository",
            "partner_announcement",
        }
        declared = r.get("publisher")
        if (
            not src
            and r["access"] == "observed"
            and r["source_class"] in primary_classes
            and declared
            and declared != urlsplit(r["url"]).hostname
        ):
            org = " ".join(declared.split(" via ", 1)[0].casefold().split())
            alias(
                ("attributed_org", org),
                i,
                "original/organization-authored material as identified by the researcher; not an independent confirmation",
                True,
            )
        origin = r.get("origin_url")
        if origin:
            alias(("url", origin), i, "explicit original work link (not authenticated)", True)
        alias(("url", r["url"]), i, "same cited document")
        normalized = " ".join(r.get("observation", "").casefold().split())
        if r["access"] == "observed" and len(normalized.split()) >= 12:
            alias(
                ("passage", hashlib.sha256(normalized.encode()).hexdigest()),
                i,
                "identical substantial passage, conservatively grouped",
            )
    groups = {}
    for i, r in enumerate(rows):
        groups.setdefault(find(i), []).append(i)
    for members in groups.values():
        isknown = any(known[i] for i in members)
        reasons = sorted({v for i in members for v in tags[i]})
        # Deterministic for the selected source set; visible provenance is a declared grouping, not a new verification.
        keys = sorted({rows[i].get("source_group") or rows[i].get("origin_url") or rows[i]["url"] for i in members})
        fid = "family-" + hashlib.sha256("|".join(keys).encode()).hexdigest()[:16] if isknown else None
        roles = sorted({rows[i]["source_class"] for i in members})
        for i in members:
            rows[i]["origin_family"] = {
                "id": fid,
                "known": isknown,
                "basis": "; ".join(reasons) if reasons else "Original reporting lineage not established.",
                "independence": "not_established",
                "related_publication_roles": roles,
                "members_in_selection": len(members),
            }
    obs = [r for r in rows if r["access"] == "observed"]
    return {
        "selected_records": n,
        "known_observed_families": len({r["origin_family"]["id"] for r in obs if r["origin_family"]["known"]}),
        "unknown_observed_records": sum(not r["origin_family"]["known"] for r in obs),
        "observed_records": len(obs),
        "canonical_documents": len(set(r["url"] for r in rows)),
        "known_families": len(set(r["origin_family"]["id"] for r in rows if r["origin_family"]["known"])),
        "unknown_origin_records": sum(not r["origin_family"]["known"] for r in rows),
        "independently_verified_pairs": 0,
        "limitations": "Reported families and repeated passages can prevent double-counting. Different publications, domains or labels do not prove independent evidence; offline intake verifies no independent pair.",
    }


def origin_metrics(records):
    """Local disclosure for an existing dossier or report. Never imports private records,
    promotes legacy snippets, authenticates publishers, or needs a network connection."""
    rows = _list(records, 500, "Report origin records")
    out = []
    invalid = 0
    seen = {}
    ambiguous = set()
    for raw in rows:
        if (
            not isinstance(raw, dict)
            or raw.get("private") is True
            or raw.get("current") is False
            or raw.get("access") in ("private", "restricted", "denied")
        ):
            invalid += 1
            continue
        try:
            u, ch = _url(raw["url"])
            rid = _id(raw.get("id") or "s-" + hashlib.sha256(u.encode()).hexdigest()[:15])
            acc = raw.get("access")
            if acc not in ACCESS:
                # Legacy receipts may contain narrative, but lack an explicit inspection
                # state. They are metadata unless a hashed, dated backend snapshot exists.
                is_receipt = (
                    raw.get("current") is True
                    and bool(re.fullmatch(r"[a-f0-9]{64}", str(raw.get("content_sha256", ""))))
                    and isinstance(raw.get("retrieved_at"), str)
                )
                acc = "observed" if is_receipt else "metadata"
            ob = raw.get("observation") or raw.get("excerpt") or ""
            if not isinstance(ob, str):
                raise ValueError()
            if acc == "observed" and not ob.strip():
                acc = "metadata"
            record = {
                "id": rid,
                "channel": ch,
                "url": u,
                "title": str(raw.get("title") or u)[:400],
                "observation": ob[:3500] if acc != "lead" else "",
                "access": acc,
                "publisher": str(raw.get("publisher") or "")[:200],
                "source_class": str(raw.get("source_class") or raw.get("kind") or "original lineage unknown")[:110],
                "access_mode": str(
                    raw.get("access_mode")
                    or ("legacy_metadata" if not raw.get("access") and acc == "metadata" else acc)
                )[:100],
            }
            if raw.get("source_group"):
                record["source_group"] = _text(raw["source_group"], 200, "Source family", True)
            if raw.get("origin_url"):
                record["origin_url"] = canonical(raw["origin_url"])
            if rid in seen and seen[rid] != record:
                ambiguous.add(rid)
            else:
                seen[rid] = record
        except (KeyError, TypeError, ValueError):
            invalid += 1
    out = [r for k, r in seen.items() if k not in ambiguous]
    stats = _origin_assess(out)
    stats.update(
        {
            "input_records": len(rows),
            "included_records": len(out),
            "excluded_or_duplicate_records": len(rows) - len(out),
            "invalid_or_private_records": invalid,
            "ambiguous_source_ids": len(ambiguous),
            "independence_assessed": False,
        }
    )
    breakdown = []
    for k in CHANNELS:
        group = [r for r in out if r["channel"] == k]
        breakdown.append(
            {
                "channel": k,
                "selected": len(group),
                "observed": sum(r["access"] == "observed" for r in group),
                "metadata_only": sum(r["access"] == "metadata" for r in group),
                "lead_only": sum(r["access"] == "lead" for r in group),
                "distinct_known_origins": len({r["origin_family"]["id"] for r in group if r["origin_family"]["known"]}),
                "unknown_origin_records": sum(not r["origin_family"]["known"] for r in group),
            }
        )
    return {
        "schema_version": 1,
        "origin_summary": stats,
        "coverage": breakdown,
        "sources": [
            {"id": r["id"], "channel": r["channel"], "access": r["access"], "origin_family": r["origin_family"]}
            for r in out
        ],
        "methodology": "Local origin grouping and access disclosure only. Unknown is not independent, and a repeated founder quote is not a second primary attestation.",
    }


def _rank(r, terms):
    headline = _tokens(r["title"])
    body = _tokens(r["observation"])
    matches = sorted(terms & (headline | body | _tokens(r["publisher"])))
    weight = (len(terms & headline) * 2 + len(terms & body) + len(matches)) if terms else 0
    return weight, matches


def _context(topic, records, cutoff=None):
    # Retain basis and chronology inside the bounded evidence context itself. Display
    # metadata outside the budget must not be the only place a caller sees the caveat.
    keys = (
        "id",
        "access",
        "title",
        "url",
        "observation",
        "publisher",
        "source_class",
        "published_at",
        "observed_at",
        "statement_at",
        "event_at",
        "updated_at",
        "as_of",
        "source_group",
        "citation_url",
        "locator",
        "chronology",
    )
    packet = {
        "topic": topic,
        "sources": [{k: r[k] for k in keys if r.get(k) not in (None, "") or k == "observation"} for r in records],
    }
    if cutoff:
        packet["as_of"] = cutoff
    return json.dumps(packet, ensure_ascii=False, separators=(",", ":"))


def _brief(topic, records, claims, coverage):
    # Descriptive signals only; neither repeated wording nor publisher count validates a claim.
    observed = [r for r in records if r["access"] == "observed"]
    witnessed = {r["id"]: r for r in observed}
    priority = {"documented": 0, "company_reported": 1, "source_observation": 2, "inferred": 3, "unknown": 4}
    highlights = []
    used = set()
    for c in sorted(
        claims,
        key=lambda item: (
            priority[item["status"]],
            min((witnessed[x]["rank"] for x in item["source_ids"] if x in witnessed), default=9999),
        ),
    ):
        refs = [x for x in c["source_ids"] if x in witnessed]
        if not refs or c["status"] == "unknown":
            continue
        group = (c.get("entity_id") or witnessed[refs[0]]["publisher"], c["field"])
        if group in used:
            continue
        used.add(group)
        highlights.append(
            {"label": c["field"], "text": c["text"], "status": c["status"], "source_ids": refs, "claim_id": c["id"]}
        )
        if len(highlights) == 5:
            break
    stop = (
        NOISE
        | _tokens(topic)
        | set(
            "also over data work one two each more using use these those that this their they says used source report study publication public original paper post does has been than which making article reveals baseline analysis research including only more most from new".split()
        )
    )
    mentions = {}
    for r in observed:
        for term in sorted(_tokens(r["title"] + " " + r["observation"]) - stop):
            if len(term) < 4 or term.isdecimal():
                continue
            mentions.setdefault(term, []).append(r["id"])
    topics = []
    for term, refs in sorted(mentions.items(), key=lambda x: (-len(x[1]), x[0])):
        if len(refs) < 2:
            break
        families = {(witnessed[i].get("origin_family") or {}).get("id") or witnessed[i]["url"] for i in refs}
        if len(families) < 2:
            continue
        # Avoid listing several redundant terms when exactly the same evidence drives each.
        if any(set(old["source_ids"]) == set(refs) for old in topics):
            continue
        topics.append(
            {
                "term": term,
                "source_ids": refs,
                "sources": len(refs),
                "declared_source_families": len(families),
                "publishers": len({witnessed[i]["publisher"] for i in refs}),
            }
        )
        if len(topics) == 5:
            break
    pending = [
        {"text": c["text"], "entity_id": c.get("entity_id"), "field": c["field"], "source_ids": c["source_ids"]}
        for c in claims
        if c["status"] == "unknown"
    ][:8]
    missing = [item["channel"] for item in coverage if item["requested"] and not item["observed"]]
    label = (
        "No inspected observations yet. Open relevant leads or import reviewed source notes before drawing conclusions."
        if not observed
        else f"{len(observed)} recorded observation(s) across {len(set(r['publisher'] for r in observed))} publisher label(s). Findings below are attributed to their sources."
    )
    return {
        "summary": label,
        "highlights": highlights,
        "shared_terms": topics,
        "unresolved": pending,
        "channels_without_observations": missing,
        "basis": "Deterministic source-linked reading brief. Shared terms are descriptive, not corroboration, market size, popularity or a contract relationship.",
    }


def run(body):
    topic = _topic(body)
    limits = _limits(body.get("limits", {}))
    raw = _list(body.get("records", []), MAX_RECORDS, "Records")
    terms = _tokens(topic)
    cutoff = _source_date(body.get("as_of"))
    cut = _time_window(cutoff)[1]
    entities = []
    entityids = set()
    for ent in _list(body.get("entities", []), 100, "Entities"):
        if not isinstance(ent, dict):
            raise ValueError("Each entity must be an object.")
        eid = _id(ent.get("id"), "entity ID")
        if eid in entityids:
            raise ValueError("Duplicate entity ID.")
        entityids.add(eid)
        entities.append(
            {
                "id": eid,
                "name": _text(ent.get("name"), 150, "Entity name", True),
                "scope": _text(ent.get("scope"), 500, "Entity scope"),
                "focus": _text(ent.get("focus"), 500, "Entity focus"),
            }
        )
    # Frozen pilot subjects can be named in a scoped research manifest; the UI never implicitly mixes pilots.
    scoped = {e["id"]: e["name"] for e in entities if _named_in_topic(e["name"], topic)}
    explicit = {}
    claims_input = _list(body.get("claims", []), 400, "Claims")
    for c in claims_input:
        if not isinstance(c, dict):
            raise ValueError("Each claim must be an object.")
        e = c.get("entity_id")
        cdate = _source_date(c.get("as_of"))
        if cut is not None and cdate and _time_window(cdate)[1] > cut:
            continue
        if isinstance(e, str) and e in scoped:
            for sid in _list(c.get("source_ids", []), 40, "Claim citations"):
                explicit.setdefault(_id(sid, "citation ID"), set()).add(scoped[e])
    table = {}
    by_input_id = {}
    alias = {}
    duplicates = 0
    ignored = Counter()
    totals = Counter()
    chrono_excluded = {}
    chrono_by_ch = Counter()

    def skey(r):
        return (r["url"], r.get("page_locator") or "", r.get("locator") or "")

    def stronger(r):
        return (
            ACCESS.index(r["access"]),
            _time_window(r.get("observed_at"))[1] or dt.datetime.min.replace(tzinfo=dt.timezone.utc),
            len(r["observation"]),
        )

    for record in raw:
        r = _record(record)
        rid, url, ch = r["id"], r["url"], r["channel"]
        if rid in by_input_id and {k: v for k, v in by_input_id[rid].items() if k != "chronology"} != r:
            raise ValueError("A source ID cannot represent two different records or revisions.")
        by_input_id[rid] = r
        ok, reason = _chronology(r, cut)
        if not ok:
            chrono_excluded[rid] = reason
            chrono_by_ch[ch] += 1
            continue
        if reason:
            r["chronology"] = reason
        sk = skey(r)
        if sk in table:
            duplicates += 1
            old = table[sk]
            # Same source location, distinct revisions: prefer access then latest capture.
            # Deterministic ID resolves ties and does not authenticate either revision.
            if stronger(r) > stronger(old) or (stronger(r) == stronger(old) and rid < old["id"]):
                table[sk] = r
        else:
            table[sk] = r

    def revision(r):
        return (
            tuple(
                r.get(k)
                for k in (
                    "url",
                    "title",
                    "observation",
                    "access",
                    "observed_at",
                    "published_at",
                    "publisher",
                    "source_class",
                    "statement_at",
                    "event_at",
                    "updated_at",
                    "as_of",
                    "source_group",
                    "origin_url",
                    "origin_role",
                    "access_mode",
                    "locator",
                    "page_locator",
                )
            ),
            r.get("capture"),
            r.get("retrieval_note"),
        )

    alias = {
        rid: (
            table[skey(r)]["id"]
            if rid not in chrono_excluded and skey(r) in table and revision(r) == revision(table[skey(r)])
            else None
        )
        for rid, r in by_input_id.items()
    }
    # An explicitly grouped video can have an uninformative title/description. Allow
    # metadata or leads from the same reader-declared source family as a *directly*
    # topical observation; never promote their access state or infer corroboration.
    topical_groups = {
        r["source_group"]
        for r in table.values()
        if r.get("source_group") and r["access"] == "observed" and (_rank(r, terms)[0] or explicit.get(r["id"]))
    }
    eligible = []
    for r in table.values():
        ch = r["channel"]
        totals[ch] += 1
        score, matched = _rank(r, terms)
        linked = sorted(explicit.get(r["id"], ()))
        if linked:
            score += len(linked)
        family_match = not score and r["access"] != "observed" and r.get("source_group") in topical_groups
        if family_match:
            score = 1
        if not score and terms:
            ignored[ch] += 1
            continue
        r.update(
            {
                "rank_score": score,
                "matched_terms": matched,
                "rank_reason": ("Topic match: " + ", ".join(matched[:12]))
                if matched
                else "No discriminating topic terms; access and URL determine order.",
            }
        )
        if linked:
            r["rank_reason"] = "; ".join(
                x
                for x in [
                    ("Topic match: " + ", ".join(matched[:12])) if matched else "",
                    "Cited in supplied claims about " + ", ".join(linked),
                ]
                if x
            )
        if family_match:
            r["rank_reason"] = (
                "Reader-linked media from the same source family as a relevant observation; not independent evidence."
            )
        eligible.append(r)
    # Stable deterministic relevance; never equate topical score/metadata with factual accuracy.
    eligible.sort(key=lambda r: (-r["rank_score"], -ACCESS.index(r["access"]), r["url"]))
    selections = []
    counts = Counter()
    exceeded = Counter()
    token_excluded = Counter()
    head_len = len(_context(topic, [], cutoff).encode())
    if head_len > limits["token_budget"]:
        raise ValueError("The topic alone exceeds the context budget. Shorten it or increase the budget.")
    for r in eligible:
        ch = r["channel"]
        if counts[ch] >= limits["per_source"][ch] or len(selections) >= limits["total"]:
            exceeded[ch] += 1
            continue
        if len(_context(topic, selections + [r], cutoff).encode()) > limits["token_budget"]:
            token_excluded[ch] += 1
            continue
        r["rank"] = len(selections) + 1
        selections.append(r)
        counts[ch] += 1
    context = _context(topic, selections, cutoff)
    used = len(context.encode())
    origin_summary = _origin_assess(selections)
    byid = {r["id"]: r for r in selections}
    found = []
    claim_ids = set()
    suppressed = 0
    time_withheld = 0
    money_withheld = 0
    for row in claims_input:
        if not isinstance(row, dict):
            raise ValueError("Each claim must be an object.")
        cid = _id(row.get("id"), "claim ID")
        eid = row.get("entity_id")
        if cid in claim_ids or eid is not None and eid not in entityids:
            raise ValueError("Duplicate claim ID or unknown entity.")
        claim_ids.add(cid)
        state = row.get("status")
        if state not in STATES:
            raise ValueError("Unknown claim status.")
        ids = [_id(v, "citation ID") for v in _list(row.get("source_ids", []), 40, "Claim citations")]
        if any(i not in alias for i in ids):
            raise ValueError("Claim cites an unknown source ID.")
        refs = list(dict.fromkeys(alias[i] for i in ids))
        field = _text(row.get("field"), 150, "Claim field", True)
        if any(s not in byid for s in refs) or (
            state != "unknown" and (not refs or not all(byid[s]["access"] == "observed" for s in refs))
        ):
            suppressed += 1
            continue
        claim_date = _source_date(row.get("as_of"))
        if cut is not None and claim_date and _time_window(claim_date)[1] > cut:
            suppressed += 1
            time_withheld += 1
            continue
        extras = {}
        for k in ("counterparty", "relationship_type", "unit", "price_type", "direction", "currency"):
            if k in row:
                extras[k] = _text(row[k], 240, k)
        for k in ("value", "low", "high", "annual_buyer_contract_usd"):
            if k in row:
                v = row[k]
                if v is not None and (type(v) not in (int, float) or abs(v) > 1e20 or not math.isfinite(v)):
                    raise ValueError("Invalid numeric " + k)
                if state == "unknown" and v is not None:
                    raise ValueError("An unknown price must be null, not numeric.")
                extras[k] = v
        if extras.get("low") is not None and extras.get("high") is not None and extras["low"] > extras["high"]:
            raise ValueError("Inverted claim interval.")
        # Offline intake can preserve attributable non-contract list prices or upstream offers,
        # but a supplied observed paragraph cannot authenticate a downstream purchase.
        # Route monetary hypotheses to the opt-in model instead of presenting them as signed ACV.
        claim_text = _text(row.get("text"), 2200, "Claim text", True)
        narrative = (
            _financial_narrative(
                claim_text, [byid[k]["observation"] for k in refs if k in byid and byid[k]["access"] == "observed"]
            )
            if state != "unknown"
            else "ordinary"
        )
        is_contract = field.casefold().replace(" ", "_") in {
            "contract_value",
            "annual_buyer_cost",
            "annual_buyer_contract",
            "annual_buyer_acv",
            "annual_buyer_contract_usd",
        }
        if (
            extras.get("annual_buyer_contract_usd") is not None
            or (is_contract and state != "unknown")
            or narrative == "withhold"
        ):
            money_withheld += 1
            suppressed += 1
            continue
        if narrative == "source_only":
            state = "source_observation"
        attribution = "Status is the source reviewer's label. Offline intake did not independently verify this statement or any commercial terms."
        # Estimates and confidence are author labels, never an inference from number of search hits.
        found.append(
            {
                **extras,
                "id": cid,
                "entity_id": eid,
                "field": field,
                "text": claim_text,
                "attribution": attribution,
                "status": state,
                "source_ids": refs,
                "scope": _text(row.get("scope"), 800, "Claim scope"),
                "as_of": claim_date,
                "limitations": _notes(row.get("limitations")) + ([attribution] if state != "unknown" else []),
            }
        )
    excluded_ids = {s for c in found for s in c["source_ids"]}
    for r in selections:
        if r["access"] == "observed" and r["id"] not in excluded_ids:
            new = "observation-" + r["id"]
            if new in claim_ids:
                continue
            found.append(
                {
                    "id": new,
                    "entity_id": None,
                    "field": "Source observation",
                    "text": r["observation"],
                    "status": "source_observation",
                    "source_ids": [r["id"]],
                    "scope": r["publisher"],
                    "as_of": r["observed_at"],
                    "limitations": ["Attributed observation, not a corroborated conclusion."],
                }
            )
    gaps = _notes(body.get("limitations"))
    coverage = []
    discovery = body.get("discovery", [])
    if not isinstance(discovery, list) or len(discovery) > 50:
        raise ValueError("Discovery receipts must be a bounded list.")
    clean_receipts = []
    for item in discovery:
        if not isinstance(item, dict) or item.get("channel") not in CHANNELS:
            raise ValueError("Invalid discovery receipt.")
        receipt = {
            "channel": item["channel"],
            "provider": _text(item.get("provider"), 100, "Provider"),
            "status": _text(item.get("status"), 80, "Discovery status"),
            "limitations": _notes(item.get("limitations")),
        }
        clean_receipts.append(receipt)
    for ch in CHANNELS:
        cap = limits["per_source"][ch]
        selected = counts[ch]
        notes = []
        for item in clean_receipts:
            if item["channel"] == ch:
                notes += item["limitations"]
        if not cap:
            notes.append("Channel disabled by selected budget.")
        elif not selected:
            notes.append(EMPTY)
        if chrono_by_ch[ch]:
            notes.append(
                f"{chrono_by_ch[ch]} source(s) withheld by the historical cutoff; no later or undatable evidence admitted."
            )
        if ignored[ch]:
            notes.append(f"{ignored[ch]} lacked matching topic terms.")
        if exceeded[ch] or token_excluded[ch]:
            notes.append(f"Excluded by source/total cap: {exceeded[ch]}; by context budget: {token_excluded[ch]}.")
        observed = sum(1 for r in selections if r["channel"] == ch and r["access"] == "observed")
        selected_ch = [r for r in selections if r["channel"] == ch]
        meta = sum(r["access"] == "metadata" for r in selected_ch)
        leads = sum(r["access"] == "lead" for r in selected_ch)
        if ch != "web" and selected and not observed:
            notes.append(
                "Only public metadata/index leads were available; no observed transcript, native feed ranking or underlying post evidence is implied."
            )
        receipt_status = [r["status"] for r in clean_receipts if r["channel"] == ch]
        status = (
            "disabled"
            if not cap
            else "observed"
            if observed
            else "metadata_only"
            if selected and meta == selected
            else "mixed_unverified"
            if meta and leads
            else "leads_only"
            if selected
            else "outside_selection"
            if totals[ch] or chrono_by_ch[ch]
            else "unavailable"
            if any(v in ("unavailable", "limited") for v in receipt_status)
            else "empty"
            if receipt_status
            else "not_searched"
        )
        coverage.append(
            {
                "channel": ch,
                "requested": cap,
                "available": totals[ch],
                "selected": selected,
                "observed": observed,
                "temporal_withheld": chrono_by_ch[ch],
                "lead_only": leads,
                "metadata_only": meta,
                "distinct_known_origins": len(
                    {r["origin_family"]["id"] for r in selected_ch if r["origin_family"]["known"]}
                ),
                "unknown_origin_records": sum(not r["origin_family"]["known"] for r in selected_ch),
                "access_modes": dict(
                    Counter(
                        r.get("access_mode") or ("researcher_observation" if r["access"] == "observed" else r["access"])
                        for r in selected_ch
                    )
                ),
                "status": status,
                "limitations": notes,
            }
        )
        if cap and not selected:
            gaps.append(CHANNELS[ch] + ": " + EMPTY)
    if suppressed - time_withheld - money_withheld:
        gaps.append(
            f"{suppressed - time_withheld - money_withheld} claim(s) withheld: supporting observations missing or outside the selected evidence budget/cutoff."
        )
    if time_withheld:
        gaps.append(f"{time_withheld} claim(s) dated after or across the historical cutoff withheld.")
    if money_withheld:
        gaps.append(
            f"{money_withheld} supplied buyer contract amount(s) withheld from strict output: a linked observation does not verify signed term, buyer and scope. Use a separate conditional model."
        )
    if chrono_excluded:
        gaps.append(f"{len(chrono_excluded)} source revision(s) withheld by historical cutoff.")

    if duplicates:
        gaps.append(f"{duplicates} duplicate citation URL(s) consolidated before ranking.")
    takeaways = []
    for t in _list(body.get("takeaways", []), 80, "Takeaways"):
        if not isinstance(t, dict) or t.get("status") not in STATES:
            raise ValueError("Invalid takeaway.")
        tdate = _source_date(t.get("as_of"))
        if cut is not None and tdate and _time_window(tdate)[1] > cut:
            continue
        refs = [alias.get(_id(i)) for i in _list(t.get("source_ids", []), 40, "Takeaway sources")]
        if refs and all(i in byid and byid[i]["access"] == "observed" for i in refs):
            takeaways.append(
                {
                    "text": _text(t.get("text"), 2400, "Takeaway", True),
                    "status": t["status"],
                    "source_ids": list(dict.fromkeys(refs)),
                }
            )
    pricing = {}
    pm = body.get("pricing_method")
    if pm is not None:
        if not isinstance(pm, dict):
            raise ValueError("Pricing method must be an object.")
        pricing = {
            "measured_target": _text(pm.get("measured_target"), 1600, "Price scope"),
            "rule": _text(pm.get("rule"), 1600, "Estimate rule"),
            "exclusions": _notes(pm.get("exclusions")),
        }
        # Never display an illustration after its cited price was filtered out; a scenario is not a transaction.
        x = pm.get("illustration")
        if x:
            if not isinstance(x, dict):
                raise ValueError("Invalid pricing illustration.")
            refs = [alias.get(_id(i)) for i in _list(x.get("source_ids", []), 40, "Price sources")]
            xdates = [
                _source_date(x.get(key)) for key in ("as_of", "statement_at", "updated_at", "event_at") if x.get(key)
            ]
            xafter = cut is not None and any(_time_window(v)[1] > cut for v in xdates)
            if xafter:
                gaps.append("A dated pricing illustration falls after or across the cutoff; it was excluded.")
            if not xafter and refs and all(i in byid and byid[i]["access"] == "observed" for i in refs):
                amount = x.get("annual_gross_list_scenario_usd")
                if type(amount) not in (int, float) or not math.isfinite(amount) or not 0 <= amount <= 1e20:
                    raise ValueError("Invalid example scenario amount.")
                pricing["illustration"] = {
                    "label": _text(x.get("label"), 500, "Illustration label", True),
                    "assumptions": _notes(x.get("assumptions")),
                    "formula": _text(x.get("formula"), 500, "List-price formula"),
                    "meaning": _text(x.get("meaning"), 900, "Scope", True),
                    "annual_gross_list_scenario_usd": amount,
                    "source_ids": refs,
                    "status": "hypothetical",
                    "arithmetic_verified": False,
                    "attribution": "Researcher-supplied example; this intake did not execute its formula or authenticate an actual purchase.",
                }
    return {
        "schema_version": 1,
        "topic": topic,
        "as_of": cutoff,
        "origin_summary": origin_summary,
        "sources": selections,
        "entities": entities,
        "claims": found,
        "takeaways": takeaways,
        "pricing_method": pricing,
        "discovery": clean_receipts,
        "coverage": coverage,
        "limits": limits,
        "gaps": list(dict.fromkeys(gaps)),
        "limitations": _notes(body.get("limitations")),
        "budget": {
            "max_sources": limits["total"],
            "selected": len(selections),
            "token_budget": limits["token_budget"],
            "token_upper_bound": used,
            "paid_calls": 0,
            "model_calls": 0,
            "counting_method": "UTF-8 byte length of exact compact JSON context; conservative bound for byte-fallback tokenizers, not vendor-billed usage. No model was called.",
        },
        "brief": _brief(topic, selections, found, coverage),
        "context": context,
        "metrics": {
            "submitted": len(raw),
            "distinct": len(table),
            "duplicates": duplicates,
            "off_topic": sum(ignored.values()),
            "claims_withheld": suppressed,
            "temporal_sources_withheld": len(chrono_excluded),
            "temporal_claims_withheld": time_withheld,
            "unverified_contract_claims_withheld": money_withheld,
            "access": dict(Counter(r["access"] for r in selections)),
        },
        "methodology": "Ranks the supplied candidate pool by topic and access, not platform-wide popularity. Imported observations and claims retain their stated provenance. No model inference or independent corroboration is implied.",
    }


def _short_topic(topic, space=135):
    if len(topic) <= space:
        return topic
    shortened = topic[:space].rsplit(" ", 1)[0].strip()
    return shortened or topic[:space]


def _query(topic, ch):
    suffix = {"x": " site:x.com", "reddit": " site:reddit.com/r/", "youtube": " site:youtube.com/watch", "web": ""}[ch]
    return _short_topic(topic, 140 - len(suffix)) + suffix


def plan(body):
    topic = _topic(body)
    limits = _limits(body.get("limits", {}))
    try:
        import retrieval

        configured = {r["id"]: r["available"] for r in retrieval.discovery_options()}
    except ImportError:
        configured = {}
    channels = []
    for ch, label in CHANNELS.items():
        term = quote(topic, safe="")
        href = {
            "x": "https://x.com/search?q=" + term,
            "reddit": "https://www.reddit.com/search/?q=" + term,
            "web": "https://www.google.com/search?q=" + term,
            "youtube": "https://www.youtube.com/results?search_query=" + term,
        }[ch]
        opts = []
        if ch == "web":
            opts = [
                {
                    "id": "public_hn",
                    "label": "Hacker News (Algolia)",
                    "available": True,
                    "paid": False,
                    "scope": "Public technology-news index, not the whole web; returns linked article leads.",
                },
                {
                    "id": "public_news",
                    "label": "GDELT news",
                    "available": True,
                    "paid": False,
                    "scope": "Global indexed news; coverage depends on publication, language and index availability.",
                },
            ]
        if ch != "web":
            opts.append(
                {
                    "id": "public_hn",
                    "label": "Public index: links to " + label,
                    "available": True,
                    "paid": False,
                    "scope": "One bounded Hacker News index query for the public topic, retaining only specific links of the selected channel. Often empty; not the native social feed or platform-wide ranking.",
                }
            )
        for provider, label2 in (("brave", "Brave Search"), ("tavily", "Tavily Search")):
            opts.append(
                {
                    "id": provider,
                    "label": label2,
                    "available": bool(configured.get(provider)),
                    "paid": True,
                    "scope": "One query sent to the configured search provider, which may charge. Indexed leads, not a platform-wide census.",
                }
            )
        for o in opts:
            o["query"] = _query(topic, "web" if o["id"] in ("public_hn", "public_news") else ch)
        channels.append(
            {
                "channel": ch,
                "label": label,
                "search_url": href,
                "options": opts,
                "query": _query(topic, ch),
                "collection_modes": (
                    ["youtube_metadata", "authorized_transcript"]
                    if ch == "youtube"
                    else ["public_page_metadata", "authorized_post_excerpt"]
                    if ch in ("x", "reddit")
                    else ["public_page_observation"]
                ),
                "access_limit": (
                    "No audio playback or caption download. Metadata and explicitly supplied, rights-cleared transcript excerpts are separate."
                    if ch == "youtube"
                    else "Publicly indexed links and accessible metadata, not a full authenticated/native feed."
                    if ch in ("reddit", "x")
                    else "Bounded public sources only."
                ),
            }
        )
    return {
        "schema_version": 1,
        "topic": topic,
        "limits": limits,
        "channels": channels,
        "network_requests": 0,
        "note": "Preview only. Search actions require explicit consent. Public search engines may have gaps, and no platform ranking is implied.",
    }


_PUBLIC = {
    "public_hn": ("hn.algolia.com", "/api/v1/search"),
    "public_news": ("api.gdeltproject.org", "/api/v2/doc/doc"),
}
_PUBLIC_USAGE = threading.local()


def _reset_lookup():
    _PUBLIC_USAGE.counters = {"policy_requests_attempted": 0, "result_requests_attempted": 0, "counted_body_bytes": 0}


def _count_lookup(k, v=1):
    if hasattr(_PUBLIC_USAGE, "counters"):
        _PUBLIC_USAGE.counters[k] += v


def _lookup_usage():
    return dict(getattr(_PUBLIC_USAGE, "counters", {}))


def _approved_index_json(host, path, params, byte_limit):
    """Bounded public service endpoints only; no redirects, credentials, HTML execution or API key."""
    import monitoring as net

    if (host, path) not in set(_PUBLIC.values()) | {("www.youtube.com", "/oembed")}:
        raise ValueError("Unknown public endpoint.")
    deadline = time.monotonic() + 10
    target = path + "?" + urlencode(params)
    # No proxy, cookies, credentials or fallback. Disallow on uncertain publisher access policy.
    _count_lookup("policy_requests_attempted")
    status, h, robots = net._read("https://" + host + "/robots.txt", net.ROBOTS_LIMIT, deadline)
    _count_lookup("counted_body_bytes", len(robots))
    if status == 200 and h.get_content_type() == "text/plain":
        if not net._robots_allows(robots, path) or not net._robots_allows(robots, target):
            raise ValueError("Index robots policy disallows this lookup.")
    elif status not in (404, 410):
        raise ValueError("Index access policy could not be confirmed; no lookup run.")
    addresses = net._resolve(host, deadline)
    addresses.sort(key=lambda r: r[0] != socket.AF_INET)
    with closing(net._PinnedHTTPS(host, addresses[0], deadline)) as conn:
        conn.connect()
        sock = conn.sock

        def end():
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)

        timer = threading.Timer(max(0.001, deadline - time.monotonic()), end)
        timer.daemon = True
        timer.start()
        try:
            _count_lookup("result_requests_attempted")
            conn.request(
                "GET",
                target,
                headers={
                    "User-Agent": net.BOT + "/1.0",
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                    "Connection": "close",
                },
            )
            with conn.getresponse() as response:
                if response.status != 200:
                    raise ValueError(
                        "Public index unavailable, restricted or rate limited (HTTP %s)." % response.status
                    )
                if (
                    response.headers.get_content_type() != "application/json"
                    or response.getheader("Content-Encoding", "identity").lower() != "identity"
                ):
                    raise ValueError("Index returned an unsupported response.")
                limit_bytes = byte_limit
                if response.getheader("Content-Length") and int(response.getheader("Content-Length")) > limit_bytes:
                    raise ValueError("Index response too large.")
                raw = response.read(limit_bytes + 1)
                _count_lookup("counted_body_bytes", len(raw))
                if len(raw) > limit_bytes:
                    raise ValueError("Index response exceeded the byte ceiling.")
                data = json.loads(raw)
        finally:
            timer.cancel()
    return data


def _public_rows(provider, topic, limit):
    host, path = _PUBLIC[provider]
    params = (
        {"query": topic, "hitsPerPage": str(limit), "tags": "story"}
        if provider == "public_hn"
        else {"query": topic, "maxrecords": str(limit), "mode": "artlist", "format": "json", "sort": "HybridRel"}
    )
    data = _approved_index_json(host, path, params, 256 * 1024)
    rows = data.get("hits" if provider == "public_hn" else "articles", [])
    if not isinstance(rows, list):
        raise ValueError("Index returned invalid results.")
    return [r for r in rows[:limit] if isinstance(r, dict)]


def discover(body, store):
    import retrieval

    topic = _topic(body)
    ch = body.get("channel")
    provider = body.get("provider")
    limit = _whole(body.get("limit", 5), 1, 50, "Lookup result cap")
    if (
        ch not in CHANNELS
        or provider not in (*_PUBLIC, "brave", "tavily")
        or (provider == "public_news" and ch != "web")
    ):
        raise ValueError("Select one available channel and matching index.")
    if body.get("consent") is not True:
        raise ValueError("Approve sending this public query to the selected index first.")
    q = _query(topic, ch) if provider not in _PUBLIC else _query(topic, "web")
    # Existing public-only query predicate also excludes secrets, links and email addresses.
    retrieval._query(q)
    if not retrieval.PROCESS_SLOTS.acquire(blocking=False):
        raise ValueError("Public lookup busy. Try again later.")
    _reset_lookup()

    def resp(status, records, notes, count):
        return {
            "public_http_usage": _lookup_usage() if provider in _PUBLIC else None,
            "topic": topic,
            "channel": ch,
            "provider": provider,
            "query": q,
            "status": status,
            "records": records,
            "limitations": notes,
            "search_attempts": count,
            "model_calls": 0,
            "metered": provider in ("brave", "tavily"),
        }

    try:
        if provider in ("brave", "tavily"):
            opts = {r["id"]: r for r in retrieval.discovery_options()}
            if not opts[provider]["available"]:
                return resp(
                    "unavailable",
                    [],
                    [
                        "No configured "
                        + provider
                        + " key. No search was attempted; import reviewed records or choose a public index."
                    ],
                    0,
                )
        try:
            store._reserve(
                provider if provider not in _PUBLIC else "intelligence-" + provider,
                retrieval.SEARCH_LIMITS.get(provider, (3, 30)),
            )
        except retrieval.RetrievalError as e:
            return resp("limited", [], [str(e)], 0)
        try:
            if provider in _PUBLIC:
                rows = _public_rows(provider, q, min(50, limit * 3) if ch != "web" else limit)
            else:
                rows = retrieval._api(provider, q, normalize=canonical)
        except (OSError, http.client.HTTPException, ValueError) as e:
            # No provider body, credentials, request headers or arbitrary exception text in responses.
            return resp(
                "unavailable",
                [],
                [
                    "Selected index could not return eligible results (access policy, rate, timeout or unsupported response). No fallback ran."
                ],
                1,
            )
        results = []
        seen = set()
        now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        for row in rows:
            try:
                url, found = _url(row.get("url"))
                title = _text(row.get("title"), 400, "Title", True)
                if found != ch or url in seen:
                    continue
                seen.add(url)
                r = _record(
                    {
                        "url": url,
                        "channel": ch,
                        "title": title,
                        "access": "lead",
                        "source_class": "search index: " + provider,
                        "observed_at": now,
                    }
                )
            except (TypeError, ValueError):
                continue
            results.append(r)
            if len(results) >= limit:
                break
        notes = [
            "Indexed leads only. Result titles are not evidence; open a public page or import a reviewed observation."
        ]
        if provider == "public_hn":
            notes.append(
                "Hacker News indexes submissions and skews toward technology. It is not representative of the whole web or any native social platform."
            )
            if ch != "web":
                notes.append(
                    "Scanned at most "
                    + str(min(50, limit * 3))
                    + " index candidates for exact "
                    + CHANNELS[ch]
                    + " links; zero matches do not imply zero posts or videos."
                )
        if provider == "public_news":
            notes.append("Indexed media coverage only; seen dates are not verified publication dates.")
        if provider not in _PUBLIC:
            notes.append("Existing DeepDive search adapter returns up to five leads per consented query.")
        return resp("leads" if results else "empty", results, notes, 1)
    finally:
        retrieval.PROCESS_SLOTS.release()


def _social_special(body, store, topic, mode):
    import retrieval

    _reset_lookup()

    def out(rows, failures, status, net=0):
        return {
            "public_http_usage": _lookup_usage(),
            "records": rows,
            "failures": failures,
            "status": status,
            "source_mode": mode,
            "receipt_id": None,
            "model_calls": 0,
            "paid_calls": 0,
            "service_attempts": net,
            "limitations": [
                "No native feed enumeration, media playback, subscriber access or paid fallback. Supplied transcript observations are attributed to the provided excerpt."
            ],
        }

    if mode == "authorized_post_excerpt":
        urls = _list(body.get("urls", []), 1, "Selected public post or thread")
        if len(urls) != 1:
            raise ValueError("Select one specific public X post or Reddit thread/comment.")
        u, ch = _url(urls[0])
        if ch not in ("x", "reddit"):
            raise ValueError("Choose a specific X or Reddit citation.")
        if body.get("rights_confirmed") is not True or body.get("excerpt_rights") not in (
            "own",
            "permission",
            "public_publisher",
            "licensed",
        ):
            raise ValueError("Confirm your right to use the supplied post excerpt.")
        text = _text(body.get("post_excerpt"), 1100, "Authorized post excerpt", True)
        fields = {
            "url": u,
            "channel": ch,
            "source_class": "researcher-supplied authorized post excerpt",
            "access_mode": "authorized_post_excerpt",
            "access": "observed",
            "title": _text(body.get("title"), 300, "Post/thread title", True),
            "publisher": _text(body.get("publisher"), 180, "Author/publisher label", True),
            "observation": text,
            "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "published_at": body.get("published_at"),
            "origin_url": body.get("origin_url"),
            "origin_role": "attributed_repost" if body.get("origin_url") else "researcher_supplied_post",
            "retrieval_note": "Local import only. No platform account accessed, author identity verified or native popularity rank measured.",
        }
        return out([_record(fields)], [], "observed")
    urls = _list(body.get("urls", []), 1, "Selected YouTube video")
    if len(urls) != 1:
        raise ValueError("Select one specific public YouTube video.")
    u, ch = _url(urls[0])
    if ch != "youtube":
        raise ValueError("This mode accepts a specific YouTube video only.")
    vid = dict(parse_qsl(urlsplit(u).query))["v"]
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    if mode == "authorized_transcript":
        if body.get("rights_confirmed") is not True or body.get("transcript_rights") not in (
            "own",
            "permission",
            "public_publisher",
            "licensed",
        ):
            raise ValueError("Confirm permission to use the supplied transcript excerpt.")
        excerpt = _text(body.get("transcript_excerpt"), 1400, "Transcript excerpt", True)
        start = _whole(body.get("start_seconds"), 0, 172800, "Excerpt start seconds")
        end = _whole(body.get("end_seconds"), start + 1, 172800, "Excerpt end seconds")
        if end - start > 600:
            raise ValueError("Select a bounded excerpt, at most ten minutes.")
        pub = _text(body.get("publisher"), 180, "Transcript publisher", True)
        title = _text(body.get("title"), 300, "Video title", True)
        source = body.get("transcript_url")
        if source:
            source = canonical(source)
        group = "youtube:" + vid
        r = _record(
            {
                "id": "yt-" + vid + "-" + str(start) + "-" + str(end),
                "url": u,
                "channel": "youtube",
                "publisher": pub,
                "title": title,
                "access": "observed",
                "observation": excerpt,
                "published_at": body.get("published_at"),
                "observed_at": now,
                "source_class": "researcher-supplied licensed transcript excerpt",
                "access_mode": "authorized_transcript_excerpt",
                "source_group": group,
                "locator": f"Transcript {start}s–{end}s",
                "retrieval_note": "Local import; original speech, publisher identity and transcript accuracy were not independently verified.",
            }
        )
        if source:
            r["transcript_source_url"] = source
        return out([r], [], "observed")
    if not retrieval.PROCESS_SLOTS.acquire(blocking=False):
        return out([], ["Public metadata lookup busy; try again later."], "limited")
    try:
        try:
            store._reserve("intelligence-youtube-metadata", (3, 30))
        except retrieval.RetrievalError:
            return out([], ["Public metadata retrieval budget reached."], "limited")
        try:
            from monitoring import MonitorError

            raw = _approved_index_json("www.youtube.com", "/oembed", {"url": u, "format": "json"}, 32768)
            if not isinstance(raw, dict) or raw.get("type") != "video":
                raise ValueError()
            title = _text(raw.get("title"), 400, "Video title", True)
            pub = _text(raw.get("author_name"), 200, "Channel name") or "Unknown channel"
            r = _record(
                {
                    "id": "yt-" + vid + "-meta",
                    "url": u,
                    "channel": "youtube",
                    "publisher": pub,
                    "title": title,
                    "access": "metadata",
                    "observation": "Public video title: " + title + ". Channel label: " + pub + ".",
                    "observed_at": now,
                    "source_class": "official YouTube oEmbed metadata",
                    "access_mode": "youtube_public_oembed",
                    "source_group": "youtube:" + vid,
                    "retrieval_note": "Title/channel only; no transcript, video viewing, upload date or performance metrics claimed.",
                }
            )
            return out([r], [], "metadata_only", 1)
        except (OSError, ValueError, TypeError, http.client.HTTPException, MonitorError):
            return out(
                [],
                ["Publisher metadata unavailable, restricted or rate limited. No alternate retrieval attempted."],
                "unavailable",
                1,
            )
    finally:
        retrieval.PROCESS_SLOTS.release()


def collect(body, store):
    import retrieval

    topic = _topic(body)
    if body.get("consent") is not True:
        raise ValueError("Approve reading these specific public pages first.")
    mode = body.get("mode", "public_page")
    if mode not in ("public_page", "youtube_metadata", "authorized_transcript", "authorized_post_excerpt"):
        raise ValueError("Unknown collection mode.")
    if mode != "public_page":
        return _social_special(body, store, topic, mode)
    urls = _list(body.get("urls"), 4, "Approved URLs")
    if not urls:
        raise ValueError("Select one to four public pages.")
    canonical_rows = [_url(u) for u in urls]
    if len(set(u for u, _ in canonical_rows)) != len(urls):
        raise ValueError("Choose distinct URLs.")
    accepted = []
    failures = []
    for u, ch in canonical_rows:
        if ch == "youtube":
            failures.append(
                {
                    "url": u,
                    "error": "No video or transcript was read. Import a permitted, manually reviewed transcript observation or mark metadata only.",
                }
            )
        elif urlsplit(u).query:
            failures.append(
                {
                    "url": u,
                    "error": "The safe public-page reader does not fetch query-bearing URLs. Open the source and import a reviewed observation.",
                }
            )
        else:
            accepted.append(u)
    q = retrieval._query(_short_topic(topic))
    if not accepted:
        return {"records": [], "failures": failures, "receipt_id": None, "model_calls": 0}
    receipt = store.collect(accepted, consent=True, query=q)
    rows = []
    failures.extend(receipt["failures"])
    for row in receipt["sources"]:
        try:
            url, ch = _url(row["url"])
            requested, req_ch = _url(row["requested_url"])
            if ch != req_ch or (ch != "web" and url != requested):
                raise ValueError()
            ob = _text(row["excerpt"], 500, "Public excerpt", True)
            if re.search(
                r"(?:sign in to (?:continue|view)|log in to (?:continue|view)|enable javascript|something went wrong|verify (?:you are|you're) human)",
                ob,
                re.I,
            ):
                raise ValueError()
            if ch in ("x", "reddit"):
                # The text view cannot authenticate an author/post or distinguish thread navigation from body.
                access = "metadata"
                kind = "public page metadata; post content unverified"
            else:
                access = "observed"
                kind = "exact public page excerpt"
            r = _record(
                {
                    "channel": ch,
                    "url": url,
                    "title": row["title"],
                    "observation": ob,
                    "access": access,
                    "publisher": urlsplit(url).hostname,
                    "source_class": kind,
                    "access_mode": ch + "_public_page_metadata" if ch in ("x", "reddit") else "public_page_excerpt",
                    "observed_at": row["retrieved_at"],
                }
            )
            r["capture"] = {
                "receipt_id": receipt["id"],
                "requested_url": requested,
                "content_sha256": row["content_sha256"],
                "start": row["excerpt_start"],
                "end": row["excerpt_end"],
            }
            rows.append(r)
        except (KeyError, ValueError):
            failures.append(
                {
                    "url": row.get("requested_url", ""),
                    "error": "No reliable public observation for the selected source could be retained.",
                }
            )
    return {"records": rows, "failures": failures, "receipt_id": receipt["id"], "model_calls": 0}


def main():
    ap = argparse.ArgumentParser(description="Prepare a bounded DeepDive topic brief without contacting any service.")
    ap.add_argument("operation", choices=("plan", "run"))
    ap.add_argument("file", help="UTF-8 JSON input; '-' for stdin.")
    a = ap.parse_args()
    try:
        if a.file == "-":
            raw = sys.stdin.buffer.read(512001)
        else:
            with open(a.file, "rb") as f:
                raw = f.read(512001)
        if len(raw) > 512000:
            raise ValueError("Input exceeds the 512 kB cap.")
        body = json.loads(raw)
        result = (run if a.operation == "run" else plan)(body)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, TypeError, OSError) as e:
        ap.exit(2, "DeepDive: " + str(e) + "\n")


if __name__ == "__main__":
    main()
