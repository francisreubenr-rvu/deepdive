"""DeepDive assumption overlay, separate from strict saved dossiers. No network, credentials, LLM or disk writes."""

import json, math, re, hashlib
from decimal import Decimal as D, ROUND_FLOOR, ROUND_HALF_UP, ROUND_CEILING
from pathlib import Path
from datetime import date
from urllib.parse import urlsplit
import intelligence
import gs_mapping
from guesstimate_flow import decimal, span, transport, as_amount, MAX

SCHEMA = "fieldwork.guesstimate.v1"
SECTORS = {
    "healthcare": "Healthcare",
    "legal": "Legal",
    "engineering": "Engineering / CAD-CAM",
    "edtech": "Edtech",
    "other": "Other identified work",
    "unattributed": "Unattributed",
}
SAFE_STATES = {"observed", "lead", "metadata"}


def txt(v, n=220, required=False):
    return intelligence._text(v, n, "Text", required)


def bounds(v):
    a, b = span(v)
    return [as_amount(a), as_amount(b)]


def num(v):
    return int(v) if v == v.to_integral_value() else float(v)


def money(v):
    # Derived Decimal products/divisions can have repeating decimals; the input precision
    # policy applies to untrusted JSON values, not arithmetic on previously validated values.
    if type(v) is D:
        if not v.is_finite() or not 0 <= v <= MAX:
            raise ValueError("Derived amount outside supported range.")
        return v.quantize(D(".01"), rounding=ROUND_HALF_UP)
    return decimal(v).quantize(D(".01"), rounding=ROUND_HALF_UP)


def derived_bounds(l, h):
    from decimal import ROUND_CEILING

    if not l.is_finite() or not h.is_finite() or not 0 <= l <= h <= MAX:
        raise ValueError("Derived range outside supported magnitude.")
    return bounds([l.quantize(D(".01"), rounding=ROUND_FLOOR), h.quantize(D(".01"), rounding=ROUND_CEILING)])


def whole(v, lo, hi, k):
    return intelligence._whole(v, lo, hi, k)


def interval(v):
    if not isinstance(v, list) or len(v) != 2:
        raise ValueError("Enter a low and high bound.")
    l, h = map(decimal, v)
    if l > h:
        raise ValueError("Lower bound cannot exceed the upper bound.")
    return l, h


def compact(r):
    # No HTML rendering, dynamic imports, filesystem paths or external fetch from supplied records.
    if not isinstance(r, dict):
        raise ValueError("Every receipt must be an object.")
    rid = intelligence._id(r.get("id"), "source ID")
    url, ch = intelligence._url(r.get("url"))
    if r.get("channel", ch) != ch:
        raise ValueError("Receipt channel and public URL disagree.")
    acc = r.get("access", "lead")
    if acc not in SAFE_STATES:
        raise ValueError("Unknown receipt access.")
    out = {
        "id": rid,
        "url": url,
        "channel": ch,
        "access": acc,
        "title": txt(r.get("title"), 550) or urlsplit(url).hostname,
        "publisher": txt(r.get("publisher"), 200) or urlsplit(url).hostname,
        "observation": txt(r.get("observation"), 3500),
        "observed_at": _historical_date(r.get("observed_at")),
        "published_at": _historical_date(r.get("published_at")),
        "source_class": txt(r.get("source_class"), 160),
        "origin": txt(r.get("origin") or r.get("source_group") or r.get("publisher"), 300),
        "testimony": txt(r.get("testimony"), 120),
        "as_of": intelligence._date(r.get("as_of")),
    }
    if r.get("commercial_terms") is not None:
        terms = r["commercial_terms"]
        if not isinstance(terms, dict) or len(json.dumps(terms, ensure_ascii=False)) > 3500:
            raise ValueError("Invalid structured source terms.")
        out["commercial_terms"] = terms
    if r.get("retrieval_note"):
        out["retrieval_note"] = txt(r["retrieval_note"], 1100)
    if r.get("source_group"):
        out["source_group"] = txt(r["source_group"], 200)
    for k in ("recorded_at", "statement_at", "measure_at"):
        if r.get(k) is not None:
            out[k] = _historical_date(r[k])
    if r.get("date_source_ids") is not None:
        out["date_source_ids"] = [
            intelligence._id(x) for x in intelligence._list(r["date_source_ids"], 20, "Date source references")
        ]
    if r.get("locator"):
        out["locator"] = txt(r["locator"], 500)
    # Retain explicitly supplied document page anchors for provenance, not active loading.
    z = urlsplit(r["url"])
    if re.fullmatch("page=[0-9]{1,5}", z.fragment):
        out["url"] += "#" + z.fragment
    return out


def _unique_rows(raw):
    rows = [compact(r) for r in intelligence._list(raw, 200, "Source receipts")]
    if len({r["id"] for r in rows}) != len(rows):
        raise ValueError("Duplicate source IDs; select exact revisions.")
    return {r["id"]: r for r in rows}


def _ids(ids, src, observed=True):
    return (
        isinstance(ids, list)
        and 0 < len(ids) <= 40
        and all(isinstance(i, str) and i in src and (not observed or src[i]["access"] == "observed") for i in ids)
    )


def pilot():
    return json.loads((Path(__file__).parent / "examples" / "guesstimate-pilot.json").read_text())


def _term_binding(a):
    public = (
        "seller",
        "buyer",
        "period",
        "scope",
        "currency",
        "kind",
        "unit",
        "value",
        "direction",
        "relationship",
        "claim_mode",
        "term_start",
        "term_end",
        "months",
        "level_schedule",
        "recurring_only",
        "components",
        "billing_unit",
        "scope_key",
    )
    return {k: a[k] for k in public if k in a}


def _bound_receipt(r, a):
    x = r.get("commercial_terms")
    if not isinstance(x, dict):
        return False
    raw = r["observation"].encode("utf-8")
    if x.get("observation_sha256") != hashlib.sha256(raw).hexdigest():
        return False
    return x.get("terms") == _term_binding(a)


def _strict(target, anchors, src, *, trusted=False):
    valid = []
    excluded = []
    for a in intelligence._list(anchors, 100, "Evidence anchors"):
        if not isinstance(a, dict):
            raise ValueError("Each evidence anchor must be an object.")
        rid = intelligence._id(a.get("id"), "anchor ID")
        try:
            if not all(
                isinstance(target.get(k), str) and target[k] and a.get(k) == target[k]
                for k in ("seller", "buyer", "period", "scope", "currency")
            ):
                raise ValueError("Seller, buyer, scope, currency and full target period must match.")
            if (
                target["currency"] != "USD"
                or a.get("direction") != "buyer_to_seller"
                or a.get("relationship") != "signed"
                or a.get("claim_mode") != "observed"
            ):
                raise ValueError(
                    "Require signed buyer consideration, not a scenario, list, payment to a supplier or run rate."
                )
            ids = a.get("source_ids")
            if not _ids(ids, src) or not all(
                src[i]["testimony"] in ("signed_document", "buyer_disclosure", "seller_contract_disclosure")
                and src[i]["origin"]
                and src[i]["observation"]
                for i in ids
            ):
                raise ValueError("Matching observed contract receipts with excerpts are required.")
            if not any(_bound_receipt(src[i], a) for i in ids):
                raise ValueError(
                    "Amount, buyer, term and scope are not explicitly bound to the same typed source revision. A source link alone is insufficient."
                )
            # Full target-year coverage, not just a point-in-time subscription compared with a short pilot.
            year_span = target.get("year_start"), target.get("year_end")
            try:
                t0, t1 = [date.fromisoformat(v) for v in year_span]
                tstart, tend = [date.fromisoformat(a.get(k)) for k in ("term_start", "term_end")]
            except (ValueError, TypeError):
                raise ValueError("State start and end dates for the target year and signed coverage.") from None
            if (t1 - t0).days not in (365, 366) or tstart > t0 or tend < t1:
                raise ValueError("Contract does not cover the entire target year.")
            k = a.get("kind")
            if k == "contracted_annual_amount" and a.get("unit") == "USD/year":
                val = bounds(a.get("value"))
            elif k == "committed_term_total" and a.get("unit") == "USD/term":
                m = whole(a.get("months"), 12, 240, "Signed months")
                if not a.get("level_schedule") is True or not a.get("recurring_only") is True:
                    raise ValueError("A level recurring-only schedule must be disclosed.")
                # Month count is checked against contract dates, including month-end cases.
                import calendar

                target_month = tstart.month - 1 + m
                endyear = tstart.year + target_month // 12
                endmonth = target_month % 12 + 1
                if tend != date(endyear, endmonth, min(tstart.day, calendar.monthrange(endyear, endmonth)[1])):
                    raise ValueError("Term date window conflicts with signed month count.")
                l, h = interval(a.get("value"))
                val = derived_bounds(l * 12 / m, h * 12 / m)
            elif k == "committed_unit_economics":
                parts = a.get("components", {})
                rate = parts.get("rate", {})
                qty = parts.get("quantity", {})
                u = txt(a.get("billing_unit"), 70, True)
                sk = txt(a.get("scope_key"), 100, True)
                if (
                    rate.get("unit") != "USD/" + u
                    or qty.get("unit") != u + "/year"
                    or rate.get("basis") != "agreed_buyer_price"
                    or qty.get("basis") != "contractually_committed"
                    or any(
                        p.get("scope_key") != sk
                        or not _ids(p.get("source_ids"), src)
                        or not all(
                            src[i]["testimony"] in ("signed_document", "buyer_disclosure", "seller_contract_disclosure")
                            and src[i]["origin"]
                            and src[i]["observation"]
                            for i in p["source_ids"]
                        )
                        for p in (rate, qty)
                    )
                ):
                    raise ValueError("Compatible committed volume and price receipts are missing.")
                r0, r1 = interval(rate.get("value"))
                q0, q1 = interval(qty.get("value"))
                val = derived_bounds(r0 * q0, r1 * q1)
            else:
                raise ValueError("Not a compatible signed annual buyer obligation.")
            if val[1] is None:
                raise ValueError("Unbounded or open-ended total cannot identify a finite contract range.")
            valid.append(
                {"id": rid, "range": val, "source_ids": ids, "origin_families": sorted({src[i]["origin"] for i in ids})}
            )
        except (ValueError, TypeError, AttributeError, KeyError) as e:
            excluded.append({"id": rid, "reason": str(e)[:300]})
    if len({a.get("id") for a in anchors}) != len(anchors):
        raise ValueError("Duplicate estimate anchor IDs.")
    reason = "No reviewed, scope-matched disclosure of signed annual buyer consideration. A missing amount does not mean zero sales."
    status = "not_identified"
    amount = None
    if valid:
        lo = max(a["range"][0] for a in valid)
        hi = min(a["range"][1] for a in valid)
        if lo > hi:
            status = "conflict"
            reason = "Matching receipts conflict; reconcile them rather than averaging."
        else:
            status = "reviewer_attributed_bound"
            amount = [lo, hi]
            reason = "Bound derived from reviewer-supplied, scope-matched receipts; not independently audited."
    reviewer = {"status": "unavailable", "range": None, "reason": "No compatible, revision-linked reviewer model."}
    if amount is not None:
        reviewer = {
            "status": "reviewer_attested_model",
            "range": amount,
            "reason": "Typed values were supplied by the reviewer for the cited revision; not an independent verification of the documentary meaning.",
        }
        if not trusted:
            amount = None
            status = "not_independently_verified"
            reason = "Imported attestations cannot populate a factual contract amount. The separate reviewer model is conditional."
    return {
        "status": status,
        "annual_buyer_acv_usd": amount,
        "reason": reason,
        "reviewer_model": reviewer,
        "accepted": valid,
        "excluded": excluded,
        "origin_families": len({v for r in valid for v in r["origin_families"]}),
    }


def _share_alloc(pool_d, shares, keys):
    if not isinstance(shares, dict) or not set(shares) <= set(keys):
        raise ValueError("Unknown allocation label. Use explicit exclusive categories or anonymous slots.")
    pct = {k: decimal(x, 100) for k, x in shares.items()}
    total = sum(pct.values(), D(0))
    if total > 100:
        raise ValueError("Shares exceed 100%; reconcile overlaps, do not silently renormalize them.")
    raw = {k: pool_d * 100 * v / 100 for k, v in pct.items()}
    wholec = {k: int(val.to_integral_value(rounding=ROUND_FLOOR)) for k, val in raw.items()}
    target = int((pool_d * total).to_integral_value(rounding=ROUND_HALF_UP))
    extra = target - sum(wholec.values())
    for k in sorted(raw, key=lambda x: (-(raw[x] - wholec[x]), x))[:extra]:
        wholec[k] += 1
    amounts = {k: D(v) / 100 for k, v in wholec.items()}
    rest = pool_d - sum(amounts.values(), D(0))
    return pct, amounts, rest


def _ui_basis(c, src):
    a = c.get("planning_basis") or {}
    nominal = a.get("amount")
    if nominal is None:
        return None
    if (
        not _ids(a.get("source_ids"), src, False)
        or not any(src[i]["access"] == "observed" for i in a["source_ids"])
        or a.get("currency") != "USD"
        or a.get("unit") not in ("USD/year", "USD/month")
    ):
        return None
    amount = decimal(nominal)
    if amount == 0:
        return None
    return {
        "label": txt(a.get("label"), 400) or "Reported company measure",
        "metric": txt(a.get("metric"), 180) or "company run-rate signal",
        "period": txt(a.get("period") or a.get("reported_at"), 220) or "Period not independently established",
        "original_amount": num(amount),
        "original_unit": a["unit"],
        "bound_kind": txt(a.get("bound_kind"), 80) or "reported_reference",
        "source_ids": a["source_ids"],
        "observed_source_ids": [i for i in a["source_ids"] if src[i]["access"] == "observed"],
        "supplementary_source_ids": [i for i in a["source_ids"] if src[i]["access"] != "observed"],
        "limitations": txt(a.get("qualification") or a.get("limitations"), 1100)
        or "Company-wide source signal, not buyer commitment.",
    }


def signed_number(x):
    if type(x) not in (int, float, str, D) or len(str(x)) > 80:
        raise ValueError("Invalid signed measurement.")
    try:
        v = D(str(x))
    except Exception:
        raise ValueError("Invalid signed measurement.") from None
    if not v.is_finite() or abs(v) > MAX or v.as_tuple().exponent < -12:
        raise ValueError("Invalid signed magnitude or precision.")
    return v


def _custom_generic(s, src):
    keys = ("metric_label", "metric_unit", "metric_range")
    touched = "metric_range" in s
    if touched:
        lab = txt(s.get("metric_label"), 120, True)
        u = txt(s.get("metric_unit"), 80, True)
        vals = s["metric_range"]
        if not isinstance(vals, list) or len(vals) != 2:
            raise ValueError("Supply a metric low and high.")
        l, h = map(signed_number, vals)
        if l > h:
            raise ValueError("Metric lower bound cannot exceed upper bound.")
        field = {
            "label": lab,
            "unit": u,
            "range": [num(l), num(h)],
            "status": "user_assumption",
            "reason": "User-set scenario range, not an observed fact.",
        }
    else:
        field = {
            "label": txt(s.get("metric_label"), 120) or "Custom field",
            "unit": txt(s.get("metric_unit"), 80) or "Not specified",
            "range": None,
            "status": "not_applicable",
            "reason": "No typed range supplied. Non-numeric or unknown fields stay unchanged.",
        }
    fs = {"unit_rate_low", "unit_rate_high", "volume", "rate_unit", "volume_unit"}
    active = set(s) & fs
    if active:
        if active != fs:
            raise ValueError("Provide both rates, volume and matching numerator/denominator units.")
        ru = txt(s.get("rate_unit"), 100, True)
        vu = txt(s.get("volume_unit"), 75, True)
        if ru.count("/") != 1 or ru.split("/")[1].strip() != vu or not ru.split("/")[0].strip():
            raise ValueError("Rate unit must be numerator/denominator matching volume unit, e.g. USD/task × task.")
        lo, hi = interval([s["unit_rate_low"], s["unit_rate_high"]])
        v = decimal(s["volume"])
        if v * hi > MAX:
            raise ValueError("Scenario exceeds supported magnitude.")
        unit = {
            "label": "User-entered unit model",
            "status": "conditional",
            "result_unit": ru.split("/")[0].strip(),
            "volume_unit": vu,
            "rate_low": num(lo),
            "rate_high": num(hi),
            "volume": num(v),
            "range": [num(lo * v), num(hi * v)],
            "reason": "Compatible rate × supplied volume, not a contract. No term or renewal assumed.",
        }
    else:
        unit = {
            "status": "needs_inputs",
            "range": None,
            "reason": "Input rate bounds and matching billable quantity to calculate a conditional total.",
        }
    for obj, refkey in ((field, "metric_source_ids"), (unit, "unit_source_ids")):
        refs = s.get(refkey, [])
        if not isinstance(refs, list) or (refs and not _ids(refs, src)):
            raise ValueError("Scenario receipt reference must be present and observed in this packet.")
        obj["source_ids"] = list(dict.fromkeys(refs))
        obj["source_role"] = "User-linked context for the assumption; actual amount not independently established."
    return field, unit


def _historical_date(s):
    if not s:
        return None
    if isinstance(s, str) and re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", s):
        return s
    if isinstance(s, str) and re.fullmatch(r"[0-9]{4}", s):
        return s
    return intelligence._date(s)


def _cohort(c, src):
    rc = c.get("reported_lab_count") or {}
    if (
        type(rc.get("value")) is int
        and 1 <= rc["value"] <= 12
        and _ids(rc.get("source_ids"), src, False)
        and any(src[i]["access"] == "observed" for i in rc["source_ids"])
    ):
        return rc
    return {}


def _comps(pack, settings, src):
    out = []
    chosen = settings.get("comparable_id")
    volume = whole(settings.get("task_volume", 1), 1, 1000000, "Comparable quantity")
    for r in pack.get("market_comparables", []):
        if not _ids(r.get("source_ids"), src):
            continue
        k = r["type"]
        compatible = (
            k in ("per_task", "per_deal")
            and r.get("currency") == "USD"
            and r.get("unit") == k
            and r.get("low") is not None
            and r.get("high") is not None
        )
        # One control is quantity for the currently selected type only; a task count never gets reused as a deal count.
        active = (chosen or "epoch-task") == r["id"]
        v = volume if active and compatible else 1 if compatible else None
        lo = hi = None
        if compatible:
            l, h = interval([r["low"], r["high"]])
            lo = num(l * v)
            hi = num(h * v)
        out.append(
            {
                **r,
                "volume": v,
                "scenario_low": lo,
                "scenario_high": hi,
                "selected": active,
                "can_scale": compatible,
                "reason": "One-off procurement sensitivity at the cited unit and supplied quantity; not a measured contract or annual fee."
                if compatible
                else "Different unit or missing price; cannot apply this multiplier or qualitative range automatically.",
            }
        )
    if chosen is not None and not any(r["id"] == chosen and r["can_scale"] for r in out):
        raise ValueError("Choose a compatible per-task or per-deal example; cannot mix pricing bases.")
    return out


def _generic_records(body):
    out = []
    for r in intelligence._list(body.get("records", []), 200, "Records"):
        if not isinstance(r, dict):
            raise ValueError("Invalid source record.")
        # Legacy report adapters can omit unknown dates; receipt state remains importer-attested.
        out.append(r)
    return _unique_rows(out)


def _report_records(body):
    # A malformed optional import row should not prevent planning from the rest of an approved report.
    src = {}
    ambiguous = set()
    notes = []
    for idx, row in enumerate(intelligence._list(body.get("records", []), 200, "Records")):
        try:
            r = compact(row)
            r["input_revision"] = gs_mapping.dig(row)
        except (TypeError, ValueError, KeyError, AttributeError):
            # Do not copy rejected URLs, credentials, or arbitrary exception strings into the response.
            notes.append("Skipped unavailable or noncanonical source record at position " + str(idx + 1) + ".")
            if isinstance(row, dict) and isinstance(row.get("id"), str):
                ambiguous.add(row["id"])
                src.pop(row["id"], None)
            continue
        if r["id"] in ambiguous:
            continue
        if r["id"] in src and src[r["id"]] != r:
            ambiguous.add(r["id"])
            src.pop(r["id"], None)
            notes.append("Excluded conflicting revisions with duplicate source ID " + r["id"] + ".")
            continue
        src[r["id"]] = r
    return src, notes


def run(body, pack=None):
    if not isinstance(body, dict):
        raise ValueError("Expected JSON object.")
    is_pilot = body.get("pilot", False)
    if type(is_pilot) is not bool:
        raise ValueError("pilot must be a boolean.")
    settings = body.get("settings", {})
    if not isinstance(settings, dict):
        raise ValueError("Invalid scenario settings.")
    allowed = {
        "budget_usd",
        "share_pct",
        "months",
        "buyer_count",
        "sector_shares",
        "buyer_shares",
        "task_volume",
        "comparable_id",
        "sector_labels",
        "align_periods",
        "pool_amount",
        "pool_unit",
        "metric_source_ids",
        "unit_source_ids",
        "metric_label",
        "metric_unit",
        "metric_range",
        "unit_rate_low",
        "unit_rate_high",
        "volume",
        "rate_unit",
        "volume_unit",
    }
    if set(settings) - allowed:
        raise ValueError("Unsupported scenario setting; use explicit typed controls.")
    mapping = None
    if is_pilot:
        if set(body) - {"pilot", "company_id", "settings", "mapping_selection"}:
            raise ValueError("Pilot evidence is pinned; use generic mode for imported records or anchors.")
        pack = pilot() if pack is None else pack
        c = next((x for x in pack["companies"] if x["id"] == body.get("company_id", "arcfront")), None)
        if c is None:
            raise ValueError("Unknown pilot company.")
        # The bundled source pack has human-reviewed origin and time precision. Don't force dates to an invented day.
        src = _unique_rows(pack["records"])
        subject = c["name"]
        topic = pack.get("topic") or subject
        rel = c["relationships"]
        sectors = c["sectors"]
        anchor = _ui_basis(c, src)
        reported = _cohort(c, src)
        strict = _strict({}, [], src)
        mapping = gs_mapping.curated_mapping(c, pack, whole(settings.get("months", 12), 1, 12, "Planning months"))
        if body.get("mapping_selection") is not None:
            # A manual additional selection replaces, never supplements, the default
            # company reference and count. Choosing only a cohort cannot backdoor a default USD reference.
            anchor, selected = gs_mapping.choose(mapping, body["mapping_selection"], settings)
            reported = selected or {}
        if c.get("undisclosed_reason"):
            strict["reason"] = txt(c["undisclosed_reason"], 1200)
        general_target = {}
    else:
        subject = txt(body.get("subject") or body.get("topic"), 200, True)
        topic = txt(body.get("topic") or subject, 400, True)
        src, skip_notes = _report_records(body) if "report_context" in body else (_generic_records(body), [])
        pack = {}
        c = {}
        rel = []
        sectors = []
        anchor = None
        reported = {}
        if "report_context" in body:
            mapping = gs_mapping.analyze(
                subject,
                topic,
                body["report_context"],
                src,
                pilot(),
                whole(settings.get("months", 12), 1, 12, "Planning months"),
                skip_notes,
            )
            anchor, cohort = gs_mapping.choose(mapping, body.get("mapping_selection"), settings)
            reported = cohort or {}
        elif body.get("mapping_selection"):
            raise ValueError("A source selection must be bound to the report context.")
        if "task_volume" in settings:
            whole(settings["task_volume"], 1, 1000000, "Comparable quantity")
        if settings.get("comparable_id") is not None or settings.get("task_volume", 1) != 1:
            raise ValueError(
                "Market-comparable controls are available only for the curated pilot. Use a typed unit model for other reports."
            )
        general_target = body.get("target", {})
        if not isinstance(general_target, dict):
            raise ValueError("Expected a typed target object.")
        if general_target.get("seller") not in (None, subject):
            raise ValueError("Target seller disagrees with selected report subject.")
        strict = _strict({**general_target, "seller": subject}, body.get("evidence_anchors", []), src)
    agree = settings.get("align_periods", False)
    if type(agree) is not bool:
        raise ValueError("Period alignment must be explicitly true or false.")
    if not is_pilot and "align_periods" in settings:
        raise ValueError("For report evidence, approve time alignment on the reviewed source selection.")
    if agree and (not reported or "buyer_count" in settings):
        raise ValueError("Choose a single cohort basis: align the reported cohort or supply a hypothetical count.")
    if agree and set(settings) & {"budget_usd", "pool_amount", "pool_unit"}:
        raise ValueError("A custom budget cannot silently borrow the dated cohort; set an explicit hypothetical count.")
    use_reported = bool(reported and (agree or reported.get("candidate_id")))
    labs = reported.get("value") if use_reported else None
    n = settings.get("buyer_count", labs)
    if n is not None:
        n = whole(n, 1, 12, "Assumed buyer count")
    months = whole(settings.get("months", 12), 1, 12, "Planning months")
    share = decimal(settings.get("share_pct", 50), 100)
    labels = SECTORS.copy()
    if "sector_labels" in settings:
        if is_pilot:
            raise ValueError("Pilot sector definitions are fixed. Use a generic analysis for alternate categories.")
        l = settings["sector_labels"]
        if not isinstance(l, dict) or set(l) - set(labels):
            raise ValueError("Invalid category labels.")
        for k, val in l.items():
            labels[k] = txt(val, 70, True)
        if len({x.casefold() for x in labels.values()}) != len(labels):
            raise ValueError("Categories must be distinct; put overlapping work in the residual category.")
    if not anchor:
        anchor = {
            "label": "No compatible public scale anchor",
            "metric": "not_identified",
            "period": "Not established",
            "original_amount": None,
            "original_unit": "Not established",
            "source_ids": [],
            "bound_kind": "unknown",
            "limitations": "Set a personal planning budget or use the normalized scale. Neither is evidence of sales.",
        }
    if "pool_amount" in settings or "pool_unit" in settings:
        if is_pilot or "budget_usd" in settings or "pool_amount" not in settings or "pool_unit" not in settings:
            raise ValueError(
                "A custom generic planning pool needs both amount and unit and cannot be combined with USD budget."
            )
        pool = money(settings["pool_amount"])
        unit = txt(settings["pool_unit"], 70, True)
        basis = "User's hypothetical additive planning quantity; no observed measurement is implied."
        basis_code = "user_quantity"
    elif "budget_usd" in settings:
        pool = money(settings["budget_usd"])
        unit = "USD"
        basis = "User-defined hypothetical budget for the selected period; not a reported company figure."
        basis_code = "user_budget"
    elif anchor["original_amount"] is not None:
        nominal = decimal(anchor["original_amount"])
        pool = nominal * months if anchor["original_unit"] == "USD/month" else nominal * months / 12
        if pool > MAX:
            raise ValueError("Scenario exceeds maximum supported magnitude.")
        pool = money(pool)
        unit = "USD"
        basis = "Company-scale sensitivity only: " + (
            "reported monthly reference × assumed months held unchanged."
            if anchor["original_unit"] == "USD/month"
            else "reported annualized reference × assumed months / 12."
        )
        if anchor.get("bound_kind") == "lower_bound":
            basis += " The cited threshold is used as a hypothetical reference point only; it is not an upper bound."
        basis_code = "company_reference"
    else:
        pool = D(100)
        unit = "planning units"
        basis = "Normalized planning pool of 100 units; not currency, sales or contract value."
        basis_code = "normalized"
    if anchor.get("mapping_kind") == "product_line" and basis_code == "company_reference":
        basis = "Product-line sensitivity only: hold the selected finite endpoint of the reported product range unchanged. Subset of the company, not incremental revenue or a lab contract."
        basis_code = "product_reference"
    if mapping and is_pilot:
        if basis_code in ("user_budget", "normalized", "user_quantity"):
            mapping["applied"]["scale_id"] = None
        if use_reported and "buyer_count" not in settings:
            mapping["applied"]["cohort_id"] = mapping["recommendation"]["cohort_id"]
    current = money(pool * share / 100)
    rows = ["Lab slot " + str(i) for i in range(1, n + 1)] if n else ["Unknown buyer"]
    pcts, ra, rr = _share_alloc(current, settings.get("buyer_shares", {}), rows)
    sector_input = settings.get("sector_shares", {})
    if isinstance(sector_input, dict) and "unattributed" in sector_input:
        raise ValueError("Unattributed is a calculated residual, not an editable sector share. Remove that key.")
    pcs, ca, cr = _share_alloc(current, sector_input, list(labels))
    rowc = {r: [a, a] for r, a in ra.items()}
    colc = {k: [a, a] for k, a in ca.items()}
    # Exhaustive known count → every lab dollar belongs to one of N slots, even if its ID/share is unknown.
    if len(rowc) == len(rows) and rr or len(colc) == len(labels) and cr:
        raise ValueError("Fully specified margin does not add to 100%. Clear a field or assign the residual.")
    flow = transport([current, current], rows, list(labels), rowc, colc)
    if flow["state"] != "feasible":
        raise ValueError("No joint allocation matches these assumptions; check the margins.")
    for col in flow["columns"]:
        col["label"] = labels[col["sector"]]
    for cell in flow["cells"]:
        cell["sector_label"] = labels[cell["sector"]]
    assigned = []
    for k in labels:
        assigned.append(
            {
                "sector": k,
                "label": labels[k],
                "amount": num(ca.get(k, D(0)) + (cr if k == "unattributed" else D(0))),
                "share_pct": num(pcs.get(k, D(0)) + (100 - sum(pcs.values(), D(0)) if k == "unattributed" else D(0))),
                "status": "assumption"
                if k in pcs
                else "unallocated"
                if k == "unattributed"
                else "no_named_share_assumed",
            }
        )
    flow.update(
        {
            "sector_assignments": assigned,
            "unattributed": assigned[-1]["amount"],
            "unassigned_buyer": num(rr),
            "interpretation": "Assigned amounts are one user planning view; no assigned share is not evidence of zero paid activity. The residual is included once, never added twice.",
        }
    )

    # Largest for active assumption set: fixed buyer amounts plus remaining mass across unspecified slots.
    def rank_for(t):
        if n is None:
            return (None, None, None)
        pp, am, rem = _share_alloc(t, settings.get("buyer_shares", {}), rows)
        fixed = max(am.values(), default=D(0))
        open_n = n - len(am)
        if open_n:
            return (
                num(t / n),
                num(max(fixed, (rem / open_n).quantize(D(".01"), rounding=ROUND_CEILING))),
                num(max(fixed, rem)),
            )
        return (num(t / n), num(fixed), num(fixed))

    avg, lle, lhi = rank_for(current)
    sensitivity = []
    for mix in sorted({D(25), D(50), D(75), share}):
        t = money(pool * mix / 100)
        mean, lo, hi = rank_for(t)
        sensitivity.append(
            {
                "share_pct": num(mix),
                "lab_pool": num(t),
                "average_if_n": mean,
                "largest_low": lo,
                "largest_high": hi,
                "assumptions": "Same period, scale and buyer count; selected percentage is hypothetical, not measured.",
            }
        )
    field, unit_model = _custom_generic(settings, src)
    comps = _comps(pack, settings, src) if is_pilot else []
    assumptions = [
        "Scale is a scenario and is not a disclosed contract.",
        "Target-segment share is an editable hypothesis, not a prevalence estimate.",
        "Only explicitly entered exclusive shares are assigned. Other supported offerings have no inferred dollar split.",
        (
            "For this scenario only, the in-scope pool is exhausted by "
            + str(n)
            + " anonymous buyers; the mean is an arithmetic summary, not any buyer’s value."
            if n
            else "Buyer count undisclosed. Enter a hypothetical count to calculate an anonymous mean and largest-buyer range."
        ),
    ]
    if reported:
        assumptions.append(
            txt(reported.get("qualification"), 1000)
            or "Cohort is historically reported; same-period comparability is a separate assumption."
        )
    if n is not None and n == 1:
        assumptions.append("One hypothetical buyer exhausts the assumed segment; this does not identify a company.")
    gaps = [
        strict["reason"],
        "No source-derived buyer-by-sector weighting unless supported by matched pricing, volume, rights, term and buyer receipts.",
    ]
    return {
        "schema_version": SCHEMA,
        "mode": "assumption_overlay",
        "mapping": mapping,
        "topic": topic,
        "subject": subject,
        "company_id": c.get("id"),
        "strict": strict,
        "anchor": anchor,
        "scenario": {
            "unit": unit,
            "basis": basis,
            "basis_code": basis_code,
            "scope_kind": "product_line"
            if basis_code == "product_reference"
            else "company"
            if basis_code == "company_reference"
            else "assumption",
            "scope_pool": num(pool),
            "company_pool": None if basis_code == "product_reference" else num(pool),
            "lab_pool": num(current),
            "share_pct": num(share),
            "months": months,
            "buyer_count": n,
            "average_if_n": avg,
            "largest_low": lle,
            "largest_high": lhi,
            "labels": labels,
            "assumptions": assumptions,
            "sensitivity": sensitivity,
            "reported_cohort": (
                {
                    k: reported[k]
                    for k in ("value", "reported_at", "source_ids", "qualification", "reference_set_size")
                    if k in reported
                }
                if reported
                else None
            ),
            "buyer_count_sources": reported.get("source_ids", []) if use_reported else [],
            "formula": "Company reference or chosen budget × assumed target share; divide by N only for a conditional group mean.",
            "buyer_count_basis": "User-selected observed cohort; demographic coverage and same-period alignment are scenario assumptions"
            if reported.get("candidate_id")
            else "User assumption"
            if "buyer_count" in settings
            else "Historical cohort, explicitly aligned and assumed exhaustive"
            if use_reported
            else "Historical count not applied; select period alignment or enter a distinct hypothetical count"
            if reported
            else "Not disclosed",
        },
        "allocation": flow,
        "generic_field": field,
        "unit_model": unit_model,
        "comparables": comps,
        "relationships": rel,
        "sectors": sectors,
        "records": list(src.values()),
        "gaps": gaps,
        "output_policy": "Private local calculation; guesses are an opt-in sidecar, never saved as verified facts. Unknown dates, sources, ranges and counts remain explicit.",
    }
