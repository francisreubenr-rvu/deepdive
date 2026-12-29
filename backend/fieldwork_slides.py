"""Offline, editable 16:9 OOXML presentation export; no Office/server/model dependencies."""

import io
from collections import Counter
import math
from datetime import date, datetime, timezone
import re
from textwrap import wrap
from html import escape
from urllib.parse import urlsplit
from zipfile import ZipFile, ZIP_DEFLATED
import chart_workbook as chartbook

OFF = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
DRAW = "http://schemas.openxmlformats.org/drawingml/2006/main"
PRES = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS = f'xmlns:p="{PRES}" xmlns:a="{DRAW}" xmlns:r="{OFF[:-1]}"'
MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
# Palette only: no reference artwork, private media, or web font is embedded in an export.
GREEN, INK, MUTED, PAPER, TINT = "214B35", "203328", "4B604F", "FCF8EF", "E5E7D6"
TERRACOTTA, LEAF, RULE = "9F472F", "748B5E", "C6CAB3"


def text(v):
    if v is None:
        return ""
    if isinstance(v, list):
        return ", ".join(text(x) for x in v if x is not None)
    if isinstance(v, dict):
        return "; ".join(human(k) + ": " + text(w) for k, w in v.items() if w is not None)
    return " ".join(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", str(v)).split())


def human(s):
    return text(str(s).replace("_", " ")).capitalize()


def xml(s):
    return escape(text(s), quote=True)


def cut(s, n):
    s = text(s)
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def refs(obj):
    return text(obj.get("source_ids") or obj.get("evidence_ids") or "")


def item(label, body="", meta="", url=None):
    return (text(label), text(body), text(meta), url)


def phase(s):
    return ("Reported as " + text(s)) if s else ""


def fact_state(f):
    # Reports saved before quotations were checked carry no check, so they may not claim one.
    if f.get("state") != "verified":
        return f.get("state")
    return "matched to source" if f.get("check") else "cited, not checked"


def link(raw):
    if not isinstance(raw, str) or len(raw) > 2200 or any(ord(c) <= 32 for c in raw):
        return None
    try:
        p = urlsplit(raw)
    except ValueError:
        return None
    if p.scheme not in ("https", "http") or not p.hostname or p.username is not None or p.password is not None:
        return None
    if re.search(
        r"(?i)(?:[?&])(?:token|api[_-]?key|secret|password|signature|x-amz-signature)=", p.query and "?" + p.query
    ):
        return None
    return raw


def _pages(title, items):
    # Keep compact rows for short facts; longer research gets dedicated folios
    # instead of losing its last paragraphs to a slide-size text cutoff.
    pages = []
    compact = []

    def flush():
        if compact:
            pages.append((title, compact.copy()))
            compact.clear()

    for label, body, meta, href in items:
        if not label and not body:
            continue
        if len(label) <= 82 and len(body) <= 162 and len(meta) <= 132:
            compact.append((label, body, meta, href))
            if len(compact) == 3:
                flush()
            continue
        flush()
        labels = wrap(label, width=70, break_on_hyphens=False) or [""]
        lines = wrap(body, width=75, break_on_hyphens=False) or [""]
        notes = wrap(meta, width=95, break_on_hyphens=False) or [""]
        count = max((len(lines) + 5) // 6, (len(labels) + 1) // 2, (len(notes) + 2) // 3)
        for n in range(count):
            pages.append(
                (
                    {"folio": title, "part": n + 1, "parts": count},
                    [
                        (
                            labels[n * 2 : n * 2 + 2] or [labels[0]],
                            lines[n * 6 : n * 6 + 6],
                            notes[n * 3 : n * 3 + 3] or (notes if len(notes) <= 3 else []),
                            href,
                        )
                    ],
                )
            )
    flush()
    if len(pages) > 1:
        return [
            (name + "  ·  " + str(i) + "/" + str(len(pages)) if isinstance(name, str) else name, rows)
            for i, (name, rows) in enumerate(pages, 1)
        ]
    return pages


def _figure_pages(title, subtitle, counts, denominator, unit, foot):
    # Common scale across pages; the unit stays identical in every bar.
    if not denominator or not counts:
        return []
    pairs = sorted(counts.items(), key=lambda x: (-x[1], x[0]))
    return [
        (
            {
                "figure": title,
                "caption": subtitle,
                "total": denominator,
                "unit": unit,
                "foot": foot,
                "offset": i,
                "categories": len(pairs),
            },
            pairs[i : i + 5],
        )
        for i in range(0, len(pairs), 5)
    ]


def _report_figures(d, kind, sources):
    states = Counter()
    records = Counter()
    if kind == "competitor":
        for co in [d.get("target", {})] + d.get("peers", []):
            for fact in (co.get("facts") or {}).values():
                if isinstance(fact, dict):
                    states[text(fact_state(fact) or "Not classified").replace("_", " ")] += 1
        caption = "Each stored company fact counts once, including unknowns. Counts refer to the target and the peers in this dossier."
        unit = "fact records"
    else:
        for section in d.get("sections", []):
            for row in section.get("rows", []):
                if isinstance(row, dict):
                    states[text(row.get("state") or "Not classified").replace("_", " ")] += 1
        caption = "Each stored section row counts once under its recorded status. These are rows, not unique claims or probabilities."
        unit = "report rows"
    out = _figure_pages(
        "What the evidence supports",
        caption,
        states,
        sum(states.values()),
        unit,
        "Source: status fields in this report. A reported label is not an independent audit; a missing field is not a zero.",
    )
    for source in sources:
        if isinstance(source, dict):
            # Never infer independence, publisher, or first-party status from URL alone.
            key = text(source.get("kind") or source.get("source_type") or "Unclassified").replace("_", " ")
            records[key] += 1
    out += _figure_pages(
        "Where the evidence came from",
        "Source records grouped by the type explicitly stored in the dossier. Revisions can share a publisher or URL.",
        records,
        sum(records.values()),
        "source records",
        "Source: the source register in this export. The number of records is not the number of independent confirmations.",
    )
    if kind == "market_sizing":
        # No conversion or scale inference: only explicitly estimated tiers
        # with matching scope and resolvable receipts can share a number line.
        groups = {}
        source_by_id = {r["id"]: r for r in sources if isinstance(r, dict) and r.get("id")}
        for sec in d.get("sections", []):
            if sec.get("id") != "sizing":
                continue
            for r in sec.get("rows", []):
                key = tuple(text(r.get(k)) for k in ("unit", "period", "geography"))
                lo, hi = r.get("low"), r.get("high")
                if (
                    r.get("state") != "estimated"
                    or r.get("level") not in ("TAM", "SAM", "SOM")
                    or not all(key)
                    or not all(type(x) in (float, int) and math.isfinite(x) for x in (lo, hi))
                    or lo < 0
                    or hi < lo
                ):
                    continue
                ids = [sid for sid in r.get("source_ids", []) if sid in source_by_id]
                if ids:
                    groups.setdefault(key, []).append(
                        (r["level"], lo, hi, ", ".join(ids), link(source_by_id[ids[0]].get("url")))
                    )
        for (unit, period, geo), tiers in groups.items():
            if len(tiers) < 2 or len(tiers) > 3 or len({r[0] for r in tiers}) != len(tiers):
                continue
            out.append(
                (
                    {"ranges": True, "unit": unit, "period": period, "geo": geo},
                    sorted(tiers, key=lambda r: ("TAM", "SAM", "SOM").index(r[0])),
                )
            )
    return out


def _alternative_rows(row):
    # Director retains alternatives even for agreement. Only a real conflict
    # (possibly downgraded to needs_refresh) needs separate no-winner rows.
    alternatives = row.get("alternatives")
    if not isinstance(alternatives, list) or row.get("state") not in ("contradicted", "needs_refresh"):
        return []
    valid = [x for x in alternatives if isinstance(x, dict) and x.get("value") is not None]
    if len(valid) < 2:
        return []
    result = []
    for i, alt in enumerate(valid, 1):
        # Match the fixed row geometry rather than letting _layout truncate
        # the last value/source if there are many receipts for one alternative.
        values = wrap(text(alt["value"]), width=175, break_on_hyphens=False) or [""]
        groups = []
        ids = alt.get("source_ids")
        for sid in ids if isinstance(ids, list) else []:
            if not isinstance(sid, str) or not sid:
                continue
            if groups and len(groups[-1]) + 2 + len(sid) <= 128:
                groups[-1] += ", " + sid
            else:
                groups.append(sid)
        for n in range(max(len(values), len(groups))):
            label = f"Alternative {i} (no winner)" + (" · continued" if n else "")
            result.append(
                item(
                    label,
                    values[n] if n < len(values) else "Additional source receipts",
                    groups[n] if n < len(groups) else "",
                )
            )
    return result


def _sources(sources):
    out = []
    for s in sources:
        u = link(s.get("url"))
        host = urlsplit(u).hostname if u else "Source without a shareable web address"
        sid = s.get("id") or s.get("local_id") or "Source"
        title = s.get("title") or host
        # Put provenance first: presentation labels are deliberately shortened.
        tag = "Historical revision · " if s.get("current") is False else ""
        out.append(item(f"{tag}{sid}  /  {title}", s.get("observation", ""), u or "No shareable source link", u))
    return _pages("Source notes", out)


def _day(v):
    if not isinstance(v, str):
        return None
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v):
        try:
            return date.fromisoformat(v).isoformat()
        except ValueError:
            return None
    if len(v) <= 40 and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[^ ]+", v):
        try:
            ts = datetime.fromisoformat(v.replace("Z", "+00:00"))
            return (ts.astimezone(timezone.utc) if ts.tzinfo else ts).date().isoformat()
        except (ValueError, OverflowError):
            pass
    return None


def _timeline_pages(title, caption, events):
    if not events:
        return [({"timeline": title, "caption": caption, "start": 0}, [])]
    pages = []
    for i in range(0, len(events), 3):
        tag = title if len(events) <= 3 else title + "  ·  " + str(i // 3 + 1) + "/" + str((len(events) + 2) // 3)
        pages.append(({"timeline": tag, "caption": caption, "start": i}, events[i : i + 3]))
    return pages


def _timeline_for(d, sources):
    byid = {s["id"]: s for s in sources if isinstance(s, dict) and s.get("id")}
    if d.get("kind") == "strategy":
        calendar = next((s.get("rows", []) for s in d.get("sections", []) if s.get("id") == "calendar"), [])
        valid = [r for r in calendar if type(r.get("week")) is int and 0 < r["week"] <= 156]
        events = []
        for r in sorted(valid, key=lambda r: r["week"]):
            ids = [k for k in r.get("source_ids", []) if k in byid]
            name = re.sub(r"^Week [0-9]+\s*[:·-]\s*", "", text(r.get("label")), flags=re.I)
            events.append(
                item(
                    "Week " + str(r["week"]),
                    name or r.get("detail"),
                    "Proposed" + ("  ·  " + ", ".join(ids) if ids else ""),
                    link(byid[ids[0]].get("url")) if ids else None,
                )
            )
        return _timeline_pages(
            "Timeline: Proposed campaign weeks",
            "Draft sequence, not published activity. Week numbers are not calendar dates.",
            events,
        )
    dated = []
    used = set()

    def event(day, body, kind, ids):
        ids = [k for k in ids if k in byid]
        if not day or not ids or not text(body) or all((day, k) in used for k in ids):
            return
        used.update((day, k) for k in ids)
        dated.append((day, item(day, body, kind + "  ·  " + ", ".join(ids), link(byid[ids[0]].get("url")))))

    for company in [d.get("target", {})] + d.get("peers", []):
        for r in company.get("social_posts", []) + company.get("actual_videos", []):
            event(
                _day(r.get("published_on")),
                r.get("title") or r.get("hook") or r.get("topic"),
                "Published",
                r.get("evidence_ids", []),
            )
        f = company.get("facts", {}).get("established", {})
        period = f.get("period")
        day = _day(period)
        # A financial reporting period or the date a registry was accessed is not a founding date.
        # Include a reported establishment milestone only when the value names that year AND a
        # cited record separately carries the same date. Keep uncertain estimates off this timeline.
        if (
            day
            and f.get("state") == "verified"
            and day[:4] in text(f.get("value"))
            and any(_day(byid.get(k, {}).get("observed_on")) == day for k in f.get("evidence_ids", []))
        ):
            event(day, f.get("value"), text(company.get("name")) + " record", f.get("evidence_ids", []))
    for sid, r in byid.items():
        pub = _day(r.get("published_on"))
        obs = _day(r.get("observed_on"))
        event(pub or obs, r.get("observation") or r.get("title"), "Published" if pub else "Dated observation", [sid])
    if dated:
        return _timeline_pages(
            "Timeline: Dated evidence",
            "Publication and source-observation dates. Milestones are in order, not to scale.",
            [x[1] for x in sorted(dated, key=lambda x: x[0])],
        )
    byday = {}
    for sid, r in byid.items():
        day = _day(r.get("accessed_on")) or _day(r.get("retrieved_on")) or _day(r.get("retrieved_at"))
        if day:
            byday.setdefault(day, []).append((sid, r))
    events = []
    for day, rows in sorted(byday.items()):
        count = len(rows)
        ids = [text(x[0]) for x in rows]
        names = list(dict.fromkeys(urlsplit(link(x[1].get("url")) or "").hostname for x in rows))
        names = [n for n in names if n]
        story = (
            f"{count} source{'s' if count != 1 else ''} recorded as accessed"
            + (": " + ", ".join(names[:2]) + (" and others" if len(names) > 2 else "") if names else "")
            + "."
        )
        events.append(
            item(
                day,
                story,
                ", ".join(ids[:5]) + (f"  +{count - 5} more" if count > 5 else ""),
                link(rows[0][1].get("url")),
            )
        )
    return _timeline_pages(
        "Timeline: Source access",
        "These are research access dates, not dates of company events or publications.",
        events,
    )


def _content(job, d):
    kind = d.get("kind") or job.get("kind") or "competitor"
    if kind == "competitor":
        scope = d.get("scope", {})
        target = d.get("target", {})
        title = scope.get("company") or target.get("name") or job.get("company") or "Company research"
        summary = target.get("overview") or "Competitor research brief."
        asof = scope.get("as_of") or job.get("as_of") or ""
        descriptor = "Competitor breakdown"
        if refs(target):
            summary = text(summary) + " [" + refs(target) + "]"
        pages = []
        scope_rows = [
            item(label, scope[key], "Research scope")
            for key, label in (
                ("buyer", "Intended buyer"),
                ("offer", "Offering under review"),
                ("geo", "Geographic scope"),
                ("scope_status", "Scope status"),
            )
            if scope.get(key)
        ]
        if type(scope.get("window_days")) is int:
            scope_rows.append(
                item(
                    "Sampling window",
                    str(scope["window_days"]) + " days" + (" as of " + text(asof) if asof else "") + ".",
                    "This is the requested window, not a count of inspected posts.",
                )
            )
        pages += _pages("Research scope", scope_rows)
        if target.get("overview"):
            pages += _pages("Executive reading", [item("Company profile", target["overview"], refs(target))])
        for co in [target] + list(d.get("peers", [])):
            if not co:
                continue
            company = co.get("name", "Company")
            context = []
            if co is not target and co.get("overview"):
                context.append(item("Profile", co["overview"], refs(co)))
            for name in ("founder_bio", "established", "headcount", "users_reach", "revenue", "funding"):
                f = co.get("facts", {}).get(name)
                if f:
                    v = f.get("value")
                    body = text(v) if v is not None else f.get("reason") or "Not established in this report."
                    context.append(
                        item(
                            human(name),
                            body,
                            "  ·  ".join(filter(None, [phase(fact_state(f)), text(f.get("period")), refs(f)])),
                        )
                    )
            if co.get("coverage_note"):
                context.append(item("Coverage", co["coverage_note"], "Research limitation"))
            pages += _pages(company, context)
            observed = []
            for group, key in (("Published post", "social_posts"), ("Published video", "actual_videos")):
                for record in co.get(key, []):
                    if not isinstance(record, dict):
                        continue
                    label = record.get("title") or record.get("hook") or record.get("topic") or group
                    details = " ".join(
                        human(k) + ": " + text(record[k]) + "."
                        for k in ("format", "channel", "speaker", "topic", "observation", "CTA", "cta")
                        if record.get(k) and text(record[k]) != text(label)
                    )
                    meta = "  ·  ".join(filter(None, [group, text(record.get("published_on")), refs(record)]))
                    observed.append(item(label, details, meta, link(record.get("url"))))
            pages += _pages(company + " / Observed publishing", observed)
        groups = [
            ("Keyword opportunities", d.get("keywords", []), "term", "buyer_reason", "stage"),
            ("Founder video ideas", d.get("signature_concepts", []), "title", "outline", "status"),
            ("Awareness campaigns", d.get("tofu_themes", []), "title", "buyer_problem", "status"),
        ]
        for heading, rows, k, b, c in groups:
            material = []
            for r in rows:
                body = text(r.get(b))
                extra = {
                    "signature_concepts": ("audience", "proof_needed"),
                    "tofu_themes": ("repeatable_format", "CTA"),
                    "keywords": ("search_volume",),
                }
                fields = extra[
                    "signature_concepts"
                    if k == "title" and b == "outline"
                    else "tofu_themes"
                    if b == "buyer_problem"
                    else "keywords"
                ]
                for field in fields:
                    if r.get(field) is not None:
                        tag = {
                            "CTA": "Call to action",
                            "proof_needed": "Proof needed",
                            "repeatable_format": "Repeatable format",
                        }.get(field, human(field))
                        body += "  " + tag + ": " + text(r[field]) + "."
                material.append(item(r.get(k), body, "  ·  ".join(filter(None, [text(r.get(c)), refs(r)]))))
            pages += _pages(heading, material)
        sources = d.get("evidence", [])
    else:
        descriptor = {
            "technical": "Technical research",
            "verification": "Independent verification",
            "market_sizing": "Market sizing",
            "lead_magnets": "Lead magnet collection",
            "synthesis": "Evidence synthesis draft",
        }.get(kind, human(kind))
        title = d.get("title") or job.get("company") or descriptor
        summary = d.get("summary") or text(d.get("scope"))
        asof = job.get("as_of") or ""
        sources = d.get("sources", [])
        pages = []
        for sec in d.get("sections", []):
            ts = []
            for row in sec.get("rows", []):
                body = text(row.get("detail"))
                prefix = ""
                if row.get("verdict"):
                    prefix = "Verdict: " + text(row["verdict"]) + ". "
                if row.get("low") is not None and row.get("high") is not None:
                    prefix = f'{row["low"]}–{row["high"]} {text(row.get("unit"))} ({text(row.get("period"))}). '
                if row.get("counterevidence"):
                    body += " Counterevidence: " + text(row["counterevidence"])
                # Source-bounded narrative fields only; never sweep arbitrary
                # row keys or private analyst notes into the export.
                for field in (
                    "version",
                    "basis",
                    "alternative",
                    "condition",
                    "procedure",
                    "metric",
                    "audience",
                    "publisher",
                    "format",
                    "proof_needed",
                    "entity_checked",
                    "period_checked",
                    "test",
                ):
                    if row.get(field):
                        body += " " + human(field) + ": " + text(row[field]) + "."
                for inp in row.get("inputs", []):
                    if isinstance(inp, dict):
                        body += (
                            " Input: "
                            + text(inp.get("name"))
                            + " ("
                            + text(inp.get("low"))
                            + "–"
                            + text(inp.get("high"))
                            + " "
                            + text(inp.get("unit"))
                            + ")"
                        )
                        if refs(inp):
                            body += " [" + refs(inp) + "]"
                        body += "."
                ids = ", ".join(filter(None, [refs(row), text(row.get("counter_source_ids"))]))
                alternatives = _alternative_rows(row) if kind == "director" else []
                if alternatives:
                    body = "Conflicting source accounts. No winner selected; each reported value and its source IDs follow."
                ts.append(
                    item(row.get("label"), prefix + body, "  ·  ".join(filter(None, [phase(row.get("state")), ids])))
                )
                ts.extend(alternatives)
            pages += _pages(sec.get("title") or human(sec.get("id", "Findings")), ts)
    gaps = d.get("gaps", [])
    pages += _pages(
        "What remains unknown", [item("Open question " + str(i), v, "Not established") for i, v in enumerate(gaps, 1)]
    )
    pages += _sources(sources)
    cover = (title, summary, "  ·  ".join(filter(None, [descriptor, text(asof), human(d.get("status", ""))])))
    return cover, _report_figures(d, kind, sources) + _timeline_for(d, sources) + pages


def presentation_pptx(job, dossier):
    if not isinstance(job, dict) or not isinstance(dossier, dict):
        raise ValueError("Expected a ready report and dossier.")
    if job.get("state", "ready") != "ready":
        raise ValueError("A presentation is available only for a ready report.")
    if not (dossier.get("target") or dossier.get("sections")):
        raise ValueError("No report evidence or sections to export.")
    return _deck(*_content(job, dossier))


def change_pptx(digest):
    rows = digest.get("reports", [])
    if not rows:
        raise ValueError("No observed text changes to export.")
    pages = []
    for e in rows:
        claims = e.get("claims", [])
        scope = (
            ", ".join(f"{c['company']} / {human(c['field'])} [{c['id'][:8]}]" for c in claims)
            or "No stored claim cites this exact URL."
        )
        u = link(e.get("url"))
        pages += _pages(
            e.get("label") or (urlsplit(u).hostname if u else "Monitored source"),
            [
                item("Before", e.get("before"), e.get("from_at")),
                item("After", e.get("after"), e.get("to_at")),
                item("Related research", scope, u or "No shareable URL", u),
            ],
        )
    c = (
        "Observed source changes",
        f"{len(rows)} of {int(digest.get('total', len(rows)))} recorded changes in this export. Text changes flag evidence for review. They do not verify or revise any claim.",
        "Monitoring brief",
    )
    events = []
    for e in sorted(rows, key=lambda x: text(x.get("to_at"))):
        day = _day(e.get("to_at"))
        if not day:
            continue
        name = e.get("label") or urlsplit(link(e.get("url")) or "").hostname or "Watched source"
        events.append(
            item(
                day,
                name + ": " + text(e.get("summary") or "Public page text changed."),
                "Detected " + text(e.get("to_at")),
                link(e.get("url")),
            )
        )
    counts = Counter(_day(e.get("to_at")) for e in rows if _day(e.get("to_at")))
    figures = _figure_pages(
        "Source changes detected by date",
        "Actual change records in this export, grouped by detection date. This is not the date of publication.",
        counts,
        sum(counts.values()),
        "dated change records",
        "Source: retained monitor records. Changed page text is not proof a company fact changed.",
    )
    return _deck(
        c,
        figures
        + _timeline_pages(
            "Timeline: Detected source changes",
            "Check times show when DeepDive detected new text, not when the publisher edited the page.",
            events,
        )
        + pages,
    )


def _rels(rows):
    return (
        XML
        + f'<Relationships xmlns="{PKG}">'
        + ''.join(
            f'<Relationship Id="{rid}" Type="{OFF}{typ}" Target="{escape(target, quote=True)}"'
            + (' TargetMode="External"' if ext else '')
            + '/>'
            for rid, typ, target, ext in rows
        )
        + '</Relationships>'
    )


def _grp():
    return '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'


def _fill(c):
    return f'<a:solidFill><a:srgbClr val="{c}"/></a:solidFill>'


def _x(x, y, w, h, rot=0):
    x, y, w, h = (round(n * 914400) for n in (x, y, w, h))
    return f'<a:xfrm rot="{rot}"><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm>'


class Canvas:
    def __init__(self):
        self.shapes = []
        self.links = []
        self.charts = []

    def chart(self, x, y, w, h, label, headers, rows, series_columns, ceiling=None):
        rid = 'rIdChart' + str(len(self.charts) + 1)
        self.shapes.append(chartbook.frame(len(self.shapes) + 2, rid, label, x, y, w, h))
        self.charts.append((rid, headers, rows, series_columns, ceiling))

    def box(self, x, y, w, h, fill):
        self.shape(x, y, w, h, fill)

    def shape(
        self, x, y, w, h, fill=None, words=None, size=18, color=INK, bold=False, href=None, geometry="rect", rot=0
    ):
        n = len(self.shapes) + 2
        solid = _fill(fill) if fill else '<a:noFill/>'
        body = ''
        if words is not None:
            anchor = ''
            if href:
                self.links.append(href)
                anchor = f'<a:hlinkClick r:id="rId{1 + len(self.links)}"/>'
            body = (
                f'<p:txBody><a:bodyPr wrap="square" lIns="0" rIns="0" tIns="0" bIns="0"><a:normAutofit fontScale="94000" lnSpcReduction="5000"/></a:bodyPr><a:lstStyle/><a:p><a:pPr algn="l" marL="0" indent="0"/>'
                f'<a:r><a:rPr lang="en-US" sz="{int(size * 100)}" b="{int(bold)}">{_fill(color)}<a:latin typeface="Avenir Next"/>{anchor}</a:rPr><a:t>{xml(words)}</a:t></a:r><a:endParaRPr lang="en-US" sz="{int(size * 100)}"/></a:p></p:txBody>'
            )
        self.shapes.append(
            f'<p:sp><p:nvSpPr><p:cNvPr id="{n}" name="{"Text" if words is not None else "Shape"} {n}"/><p:cNvSpPr'
            + (' txBox="1"' if words is not None else '')
            + f'/><p:nvPr/></p:nvSpPr><p:spPr>{_x(x, y, w, h, rot)}<a:prstGeom prst="{geometry}"><a:avLst/></a:prstGeom>{solid}<a:ln><a:noFill/></a:ln></p:spPr>{body}</p:sp>'
        )

    def txt(self, x, y, w, h, words, size, color=INK, bold=False, href=None):
        self.shape(x, y, w, h, None, words, size, color, bold, href)

    def xml(self):
        return (
            XML
            + f'<p:sld {NS}><p:cSld><p:bg><p:bgPr>{_fill(PAPER)}<a:effectLst/></p:bgPr></p:bg><p:spTree>{_grp()}'
            + ''.join(self.shapes)
            + '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'
        )


def _timeline_on_canvas(c, info, rows):
    c.txt(0.67, 1.13, 12.0, 0.62, info["timeline"], 28, INK, True)
    c.txt(0.69, 1.82, 11.8, 0.42, info["caption"], 15, MUTED)
    if not rows:
        c.txt(0.76, 3.22, 11.54, 0.7, "No dated entries available", 27, INK, True)
        c.txt(
            0.77,
            4.13,
            11.3,
            0.83,
            "No timeline points were invented. Add a source with a documented date or a proposed schedule.",
            18,
            MUTED,
        )
        return
    # Native DrawingML cubic Bezier, not an embedded image. Each node and annotation is editable.
    centers = [2.60, 6.65, 10.68][: len(rows)]
    pos = [(cx, 4.14 + (0.17 if i % 2 else 0)) for i, cx in enumerate(centers)]
    start = max(0.68, centers[0] - 1.55)
    end = min(12.64, centers[-1] + 1.55)
    coords = [(start, 4.36)] + pos + [(end, 4.03)]
    sx = lambda x: round((x - start) * 1000)
    sy = lambda y: round((y - 3.65) * 1000)
    path = f'<a:moveTo><a:pt x="0" y="{sy(coords[0][1])}"/></a:moveTo>'
    for k, ((x1, y1), (x2, y2)) in enumerate(zip(coords, coords[1:])):
        dx = x2 - x1
        # Alternate the connector's bend while keeping it visually below the annotations.
        bump = 0.23 if k % 2 else -0.20
        points = [(x1, y1), (x1 + 0.36 * dx, y1 + bump), (x2 - 0.36 * dx, y2 - bump), (x2, y2)]
        path += (
            '<a:cubicBezTo>' + ''.join(f'<a:pt x="{sx(x)}" y="{sy(y)}"/>' for x, y in points[1:]) + '</a:cubicBezTo>'
        )
        # Quick Look ignores some custom lines. Back the same spline with a few editable preset shapes.
        prev = points[0]
        pieces = max(5, round(dx * 3))
        for part in range(1, pieces + 1):
            t = part / pieces
            b = 1 - t
            weights = (b * b * b, 3 * b * b * t, 3 * b * t * t, t * t * t)
            px, py = (sum(weights[j] * points[j][axis] for j in range(4)) for axis in (0, 1))
            vx, vy = px - prev[0], py - prev[1]
            length = math.hypot(vx, vy) + 0.037
            thickness = 0.065
            rot = round(math.degrees(math.atan2(vy, vx)) * 60000) % 21600000
            c.shape(
                (px + prev[0] - length) / 2,
                (py + prev[1] - thickness) / 2,
                length,
                thickness,
                "2554CE",
                geometry="roundRect",
                rot=rot,
            )
            prev = (px, py)
    n = len(c.shapes) + 2
    c.shapes.append(
        f'<p:sp><p:nvSpPr><p:cNvPr id="{n}" name="Chronological connector"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr>{_x(start, 3.65, end - start, 1)}<a:custGeom><a:avLst/><a:gdLst/><a:ahLst/><a:cxnLst/><a:rect l="l" t="t" r="r" b="b"/><a:pathLst><a:path w="{round((end - start) * 1000)}" h="1000" fill="none">{path}</a:path></a:pathLst></a:custGeom><a:noFill/><a:ln w="57150" cap="rnd">{_fill("2554CE")}<a:round/></a:ln></p:spPr></p:sp>'
    )
    colors = ("E56F50", "EEBD4E", "41A797", "8875B6", "DA8E40", "6E9DD9")
    geometries = ("ellipse", "diamond", "hexagon")
    for j, ((when, story, source, href), (cx, cy)) in enumerate(zip(rows, pos)):
        k = info["start"] + j
        c.shape(cx - 0.23, cy - 0.23, 0.46, 0.46, colors[k % len(colors)], geometry=geometries[k % 3])
        left = cx - 1.86
        top = j % 2 == 0
        c.txt(left, 2.46 if top else 4.82, 3.77, 1.04, cut(story, 96), 15, INK)
        c.txt(left, 3.49 if top else 5.89, 3.76, 0.41, cut(source, 55), 10, MUTED, False, link(href))
        c.txt(left, 4.56 if top else 3.48, 3.75, 0.48, cut(when, 24), 23, "2446A4", True)


def _figure_on_canvas(c, info, rows):
    # Native Office charts use an embedded workbook. The separate left text is an explicitly
    # dated/static source ledger retained for screen readers and viewers without chart support.
    c.txt(0.69, 1.12, 12, 0.61, info["figure"], 30, INK, True)
    c.txt(0.71, 1.84, 11.92, 0.58, info["caption"], 15, MUTED)
    c.txt(0.73, 2.52, 4.1, 0.37, "Source snapshot at export", 15, GREEN, True)
    c.txt(0.74, 2.94, 4.05, 0.32, info["unit"], 14, MUTED)
    for j, (label, value) in enumerate(rows):
        y = 3.45 + j * 0.45
        c.txt(0.74, y, 2.77, 0.37, label, 12, INK)
        c.txt(3.51, y, 1.02, 0.37, f'{value} / {info["total"]}', 12, INK, True)
    c.chart(
        4.64,
        2.56,
        7.88,
        3.32,
        info["figure"],
        ["Category", info["unit"], "Snapshot denominator", "Measurement"],
        [[k, v, info["total"], info["unit"]] for k, v in rows],
        [1],
        info["total"],
    )
    if info["categories"] > len(rows):
        c.txt(
            4.65,
            5.98,
            7.75,
            0.31,
            f'Categories {info["offset"] + 1}–{info["offset"] + len(rows)} of {info["categories"]}. Same axis on each snapshot page.',
            12,
            MUTED,
        )
    c.txt(0.71, 6.31, 11.85, 0.38, info["foot"], 11, MUTED)


def _range_on_canvas(c, info, rows):
    c.txt(0.68, 1.13, 12, 0.61, "Market estimates on one scale", 30, INK, True)
    c.txt(
        0.70,
        1.90,
        11.9,
        0.60,
        "Same unit, period and geography: " + info["unit"] + " · " + info["period"] + " · " + info["geo"],
        16,
        MUTED,
    )
    c.txt(0.74, 2.58, 4.4, 0.34, "Source endpoints at export", 15, GREEN, True)
    fmt = lambda x: str(x) if isinstance(x, int) else format(x, ".8g")
    for j, (lab, lo, hi, ids, href) in enumerate(rows):
        y = 3.13 + j * 0.84
        c.txt(0.74, y, 1.0, 0.36, lab, 15, INK, True)
        c.txt(1.76, y, 2.7, 0.38, fmt(lo) + " – " + fmt(hi), 15, INK, True)
        c.txt(0.76, y + 0.40, 3.8, 0.31, ids, 11, MUTED, False, href)
    c.chart(
        4.52,
        2.55,
        7.98,
        3.64,
        "Estimated lower and upper endpoints",
        ["Level", "Lower estimate", "Upper estimate", "Unit", "Period", "Geography", "Source IDs"],
        [[lab, lo, hi, info["unit"], info["period"], info["geo"], ids] for lab, lo, hi, ids, href in rows],
        [1, 2],
    )
    c.txt(
        0.72,
        6.27,
        11.9,
        0.39,
        "Paired bars show the low and high estimates, not additive totals or confidence intervals. The workbook retains their units and evidence IDs.",
        12,
        MUTED,
    )


def _folio_on_canvas(c, info, rows):
    labels, lines, notes, href = rows[0]
    c.txt(0.70, 1.11, 11.95, 0.52, cut(info["folio"], 80), 22, GREEN, True)
    c.box(0.72, 1.89, 0.075, 4.60, TERRACOTTA)
    for j, line in enumerate(labels):
        c.txt(0.99, 1.88 + j * 0.41, 11.42, 0.41, line, 21, INK, True)
    for j, line in enumerate(lines):
        c.txt(1.00, 2.85 + j * 0.41, 11.36, 0.41, line, 18, INK)
    for j, line in enumerate(notes):
        c.txt(1.00, 5.49 + j * 0.30, 11.35, 0.29, line, 12, MUTED, False, link(href))
    if info["parts"] > 1:
        c.txt(10.91, 6.38, 1.43, 0.29, f'{info["part"]} of {info["parts"]}', 11, GREEN, True)


def _layout(i, total, title, rows, cover=None):
    c = Canvas()
    c.txt(0.65, 0.35, 3, 0.4, "DeepDive.", 21, GREEN, True)
    c.box(0.65, 0.95, 11.98, 0.018, RULE)
    if isinstance(title, dict) and "timeline" in title:
        _timeline_on_canvas(c, title, rows)
    elif isinstance(title, dict) and "figure" in title:
        _figure_on_canvas(c, title, rows)
    elif isinstance(title, dict) and "ranges" in title:
        _range_on_canvas(c, title, rows)
    elif isinstance(title, dict) and "folio" in title:
        _folio_on_canvas(c, title, rows)
    elif cover:
        name, body, meta = cover
        c.txt(0.65, 1.5, 9.0, 1.65, cut(name, 78), 43 if len(text(name)) < 40 else 34, INK, True)
        c.txt(0.68, 3.4, 8.35, 1.7, cut(body, 280), 21, INK)
        c.txt(0.68, 5.64, 10.7, 0.62, cut(meta, 110), 16, GREEN, True)
        for j, col in enumerate((GREEN, LEAF, TERRACOTTA)):
            c.box(10.07 + j * 0.63, 2 + j * 0.56, 0.42, 3.7 - j * 1.12, col)
    else:
        c.txt(0.67, 1.13, 12.0, 0.63, cut(title, 85), 29 if len(text(title)) < 62 else 23, INK, True)
        for j, (label, body, meta, href) in enumerate(rows):
            top = 1.98 + j * 1.52
            c.box(0.66, top, 0.05, 1.24, TERRACOTTA if j == 0 else RULE)
            c.txt(0.89, top - 0.015, 11.56, 0.29, cut(label, 95), 16, GREEN, True)
            c.txt(0.89, top + 0.34, 11.55, 0.62, cut(body, 202), 16, INK)
            c.txt(0.89, top + 0.99, 11.56, 0.25, cut(meta, 135), 11, MUTED, False, link(href))
    c.box(0.65, 6.81, 11.98, 0.012, RULE)
    c.txt(
        0.68,
        6.96,
        10.4,
        0.27,
        "Presentation summary. Read the full dossier for methods, complete text, and original evidence."
        if not cover or cover[0] != "Observed source changes"
        else "Retained excerpts only. No original research claims were changed.",
        10,
        MUTED,
    )
    c.txt(11.68, 6.94, 0.97, 0.30, f"{i} / {total}", 12, GREEN, True)
    return c


def _theme():
    colors = {
        "dk1": INK,
        "lt1": "FFFFFF",
        "dk2": GREEN,
        "lt2": PAPER,
        "accent1": GREEN,
        "accent2": TERRACOTTA,
        "accent3": LEAF,
        "accent4": "2554CE",
        "accent5": "C49957",
        "accent6": "AC7667",
        "hlink": "245E3B",
        "folHlink": "86452F",
    }
    scheme = (
        '<a:clrScheme name="DeepDive">'
        + ''.join(f'<a:{n}><a:srgbClr val="{c}"/></a:{n}>' for n, c in colors.items())
        + '</a:clrScheme>'
    )
    fonts = (
        '<a:fontScheme name="DeepDive">'
        + ''.join(
            f'<a:{n}><a:latin typeface="Avenir Next"/><a:ea typeface=""/><a:cs typeface=""/></a:{n}>'
            for n in ("majorFont", "minorFont")
        )
        + '</a:fontScheme>'
    )
    ink = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    fmt = (
        '<a:fmtScheme name="DeepDive"><a:fillStyleLst>'
        + ink * 3
        + '</a:fillStyleLst><a:lnStyleLst>'
        + ''.join(f'<a:ln w="{v}">{ink}<a:prstDash val="solid"/></a:ln>' for v in (6350, 12700, 19050))
        + '</a:lnStyleLst><a:effectStyleLst>'
        + ('<a:effectStyle><a:effectLst/></a:effectStyle>' * 3)
        + '</a:effectStyleLst><a:bgFillStyleLst>'
        + ink * 3
        + '</a:bgFillStyleLst></a:fmtScheme>'
    )
    return (
        XML
        + f'<a:theme xmlns:a="{DRAW}" name="DeepDive"><a:themeElements>{scheme}{fonts}{fmt}</a:themeElements><a:objectDefaults/><a:extraClrSchemeLst/></a:theme>'
    )


def _deck(cover, pages):
    if len(pages) > 320:
        raise ValueError("This report exceeds the 320-page presentation export limit.")
    total = len(pages) + 1
    out = io.BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED, compresslevel=6) as z:

        def put(k, s):
            z.writestr(k, s.encode("utf-8"))

        content = {
            "ppt/presentation.xml": "presentation.main",
            "ppt/slideMasters/slideMaster1.xml": "slideMaster",
            "ppt/slideLayouts/slideLayout1.xml": "slideLayout",
        }
        for i in range(1, total + 1):
            content[f"ppt/slides/slide{i}.xml"] = "slide"
        chart_indices = [
            i
            for i, (label, _) in enumerate(pages, 2)
            if isinstance(label, dict) and ("figure" in label or "ranges" in label)
        ]
        native_types = (
            '<Default Extension="xlsx" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"/>'
            + ''.join(
                f'<Override PartName="/ppt/charts/chart{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"/>'
                for i in chart_indices
            )
            if chart_indices
            else ''
        )
        put(
            "[Content_Types].xml",
            XML
            + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
            + ''.join(
                f'<Override PartName="/{p}" ContentType="application/vnd.openxmlformats-officedocument.presentationml.{n}+xml"/>'
                for p, n in content.items()
            )
            + native_types
            + '</Types>',
        )
        put("_rels/.rels", _rels([("rId1", "officeDocument", "ppt/presentation.xml", False)]))
        ids = ''.join(f'<p:sldId id="{255 + i}" r:id="rId{i + 1}"/>' for i in range(1, total + 1))
        put(
            "ppt/presentation.xml",
            XML
            + f'<p:presentation {NS}><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst><p:sldIdLst>{ids}</p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>',
        )
        put(
            "ppt/_rels/presentation.xml.rels",
            _rels(
                [("rId1", "slideMaster", "slideMasters/slideMaster1.xml", False)]
                + [(f"rId{i + 1}", "slide", f"slides/slide{i}.xml", False) for i in range(1, total + 1)]
            ),
        )
        cmap = 'accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" bg1="lt1" bg2="lt2" folHlink="folHlink" hlink="hlink" tx1="dk1" tx2="dk2"'
        put(
            "ppt/slideMasters/slideMaster1.xml",
            XML
            + f'<p:sldMaster {NS}><p:cSld><p:spTree>{_grp()}</p:spTree></p:cSld><p:clrMap {cmap}/><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst><p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles></p:sldMaster>',
        )
        put(
            "ppt/slideMasters/_rels/slideMaster1.xml.rels",
            _rels(
                [
                    ("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml", False),
                    ("rId2", "theme", "../theme/theme1.xml", False),
                ]
            ),
        )
        put(
            "ppt/slideLayouts/slideLayout1.xml",
            XML
            + f'<p:sldLayout {NS} type="blank" preserve="1"><p:cSld name="Blank"><p:spTree>{_grp()}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>',
        )
        put(
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels",
            _rels([("rId1", "slideMaster", "../slideMasters/slideMaster1.xml", False)]),
        )
        put("ppt/theme/theme1.xml", _theme())
        for i, (ttl, rows) in enumerate([("", [])] + pages, 1):
            canvas = _layout(i, total, ttl, rows, cover if i == 1 else None)
            put(f"ppt/slides/slide{i}.xml", canvas.xml())
            links = [(f"rId{n}", "hyperlink", u, True) for n, u in enumerate(canvas.links, 2)]
            if len(canvas.charts) > 1:
                raise ValueError("One chart per presentation page.")
            for rid, headers, values, columns, ceiling in canvas.charts:
                put(f"ppt/charts/chart{i}.xml", chartbook.chart_part(headers, values, columns, ceiling=ceiling))
                put(
                    f"ppt/charts/_rels/chart{i}.xml.rels",
                    _rels([("rIdWorkbook", "package", f"../embeddings/DeepDive-chart{i}.xlsx", False)]),
                )
                z.writestr(f"ppt/embeddings/DeepDive-chart{i}.xlsx", chartbook.workbook(headers, values))
                links.append((rid, "chart", f"../charts/chart{i}.xml", False))
            put(
                f"ppt/slides/_rels/slide{i}.xml.rels",
                _rels([("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml", False)] + links),
            )
    return out.getvalue()
