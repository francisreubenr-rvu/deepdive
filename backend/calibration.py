"""Read-only calibration utilities: frozen, versioned pre-cutoff features, held-out outcomes and honest metrics.
No network, files, scheduled work, model keys, outcome fetching or training during scoring.
Currency conversion and aggregation of incompatible price measures are intentionally unsupported."""

from __future__ import annotations
from datetime import datetime, timezone
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from math import ceil, exp, isfinite, log
import hashlib, json, re, statistics
from difflib import SequenceMatcher
from urllib.parse import urlsplit

VERSION = "fieldwork.procurement.calibration.v1"


class CalibrationError(ValueError):
    pass


def fail_if(b, s):
    if b:
        raise CalibrationError(s)


def canon(v):
    return json.dumps(v, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def digest(v):
    return hashlib.sha256(canon(v)).hexdigest()


def date(s):
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, TypeError, AttributeError):
        raise CalibrationError("A full dated source chronology is required.") from None
    fail_if(d.tzinfo is None, "A timezone offset is required for as-of values.")
    return d.astimezone(timezone.utc)


def value(n):
    fail_if(type(n) not in (int, float, str, Decimal) or len(str(n)) > 72, "Expected positive price.")
    try:
        v = Decimal(str(n))
    except InvalidOperation:
        raise CalibrationError("Invalid price.") from None
    fail_if(
        not v.is_finite() or v <= 0 or v > 10**15 or v.as_tuple().exponent < -8,
        "Positive finite price with reasonable units is required.",
    )
    return v


def rounded(x):
    return format(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")


def group(v):
    return ' '.join(
        {"ltd": "limited", "plc": "publiclimitedcompany"}.get(k, k)
        for k in re.findall(r"[a-z0-9]+", str(v).casefold())
        if k not in ("the",)
    )


def valid_source(s, case):
    if not isinstance(s, dict):
        return False
    try:
        u = urlsplit(s.get("url", ""))
    except ValueError:
        return False
    return (
        u.scheme == "https"
        and bool(u.hostname)
        and not u.username
        and not u.password
        and s.get("ocid") == case
        and re.fullmatch("[a-f0-9]{64}", s.get("release_sha256", "") or "") is not None
        and bool(s.get("notice_id"))
        and u.path.rstrip("/").split("/")[-1] == s["notice_id"]
        and s.get("date_role") == "original_notice_publication"
    )


PRE_KEYS = {
    "case_id",
    "split",
    "family",
    "title",
    "buyer",
    "authority_key",
    "tender_ref",
    "classification",
    "category",
    "currency",
    "measure",
    "vat_basis",
    "estimate",
    "estimate_locator",
    "as_of",
    "source",
    "dataset_license",
}
SRC_KEYS = {"url", "ocid", "notice_id", "date", "release_sha256", "date_role"}


def check_pre(x):
    fail_if(
        not isinstance(x, dict) or set(x) - PRE_KEYS,
        "Only allowlisted pre-award fields may enter a prediction; later labels are forbidden.",
    )
    required = {
        "case_id",
        "split",
        "title",
        "buyer",
        "authority_key",
        "currency",
        "measure",
        "estimate",
        "as_of",
        "source",
    }
    fail_if(
        not required <= x.keys() or not valid_source(x["source"], x["case_id"]) or set(x["source"]) - SRC_KEYS,
        "Pre-award receipt identity, target, digest or scope missing.",
    )
    fail_if(not x["title"] or not group(x["buyer"]) or not group(x["authority_key"]), "Unknown authority or project.")
    fail_if(x["split"] not in ("development", "validation", "test"), "Unrecognized fixed fold.")
    fail_if(date(x["source"]["date"]) > date(x["as_of"]), "Post-cutoff release supplied.")
    fail_if(
        x["currency"] != "GBP" or x["measure"] != "single procurement estimated total, not annualized",
        "Incompatible monetary scope.",
    )
    return value(x["estimate"])


def check_pair(x, g):
    check_pre(x)
    fail_if(
        not isinstance(g, dict)
        or g.get("case_id") != x["case_id"]
        or g.get("split") != x["split"]
        or g.get("currency") != x["currency"],
        "Case/fold/currency identity does not match.",
    )
    fail_if(
        not valid_source(g.get("source"), x["case_id"]), "Award reference belongs to another process or is unversioned."
    )
    fail_if(
        g["source"]["notice_id"] == x["source"]["notice_id"]
        or g["source"]["release_sha256"] == x["source"]["release_sha256"],
        "Outcome release is the same snapshot as the prior.",
    )
    fail_if(
        date(g.get("publication_date")) != date(g["source"]["date"]) or date(g["publication_date"]) <= date(x["as_of"]),
        "Outcome is not first disclosed after the frozen cutoff.",
    )
    fail_if(
        group(x["buyer"]) != group(g.get("buyer", "")) or not group(g.get("supplier", "")) or not g.get("award_id"),
        "Buyer, winner or award identity incomplete/mismatched.",
    )
    fail_if(
        not str(g["award_id"]).startswith(g["source"]["notice_id"] + "-"), "Award ID belongs to another notice/version."
    )
    fail_if(
        not g.get("title") or SequenceMatcher(None, group(x["title"]), group(g["title"]), autojunk=False).ratio() < 0.8,
        "Project title or scope differs from matched prior.",
    )
    fail_if(
        g.get("measure") != "published award face value, not cash paid or recurring buyer ACV",
        "Outcome measure not comparable.",
    )
    return value(g.get("outcome"))


def validate_frame(pre, gold):
    fail_if(
        not isinstance(pre, list) or not isinstance(gold, list) or not pre or len(pre) > 1500 or len(gold) > 1500,
        "Invalid frame.",
    )
    by = {x.get("case_id"): x for x in pre}
    gy = {g.get("case_id"): g for g in gold}
    fail_if(
        None in by or len(by) != len(pre) or len(gy) != len(gold) or set(by) != set(gy),
        "Nonunique or incomplete process join.",
    )
    roles = defaultdict(set)
    programs = defaultdict(set)
    clocks = defaultdict(list)
    cutoffs = defaultdict(list)
    for k, x in by.items():
        g = gy[k]
        check_pair(x, g)
        sp = x['split']
        for org in [group(x['buyer']), group(g['supplier'])]:
            roles[org].add(sp)
        prog = (group(x["buyer"]), group(x["title"]))
        programs[prog].add(sp)
        clocks[sp].append(date(g["publication_date"]))
        cutoffs[sp].append(date(x["as_of"]))
    fail_if(
        any(len(s) > 1 for s in roles.values()) or any(len(s) > 1 for s in programs.values()),
        "Organization/program reused across time splits.",
    )
    ordered = [s for s in ("development", "validation", "test") if s in clocks]
    for earlier, later in zip(ordered, ordered[1:]):
        fail_if(
            max(clocks[earlier]) >= min(cutoffs[later]),
            "Training/calibration label published after next cohort starts.",
        )
    return by, gy


def fit(pre_dev, gold_dev, pre_val, gold_val):
    if len(pre_dev) < 5 or len(pre_val) < 4:
        return {
            "version": VERSION,
            "status": "abstain",
            "reason": "Minimum 5 training and 4 validation events required.",
        }
    fail_if(
        any(x.get("split") != "development" for x in pre_dev) or any(x.get("split") != "validation" for x in pre_val),
        "Never fit using held-out labels.",
    )
    by, gy = validate_frame(pre_dev + pre_val, gold_dev + gold_val)
    ratios = [log(float(value(gy[x['case_id']]['outcome']) / check_pre(x))) for x in pre_dev]
    shift = statistics.median(ratios) / 2  # fixed half-shrink, no post-hoc weight selection
    errors = sorted(abs(log(float(value(gy[x['case_id']]['outcome']) / check_pre(x))) - shift) for x in pre_val)
    k = ceil((len(errors) + 1) * 0.8)
    if k > len(errors):
        return {"version": VERSION, "status": "abstain", "reason": "No finite predeclared residual order statistic."}
    return {
        "version": VERSION,
        "status": "trained",
        "shift": shift,
        "radius": errors[k - 1],
        "target_nominal_coverage": 0.8,
        "order": k,
        "n_development": len(pre_dev),
        "n_validation": len(pre_val),
        "latest_training_or_validation_disclosure": max((g['publication_date'] for g in gy.values()), key=date),
        "actor_groups": sorted({group(x['buyer']) for x in by.values()} | {group(g['supplier']) for g in gy.values()}),
        "training_case_ids": sorted(by),
        "training_snapshot_digest": digest({"pre": pre_dev + pre_val, "labels": gold_dev + gold_val}),
        "method": "predeclared log-ratio median, 1/2 shrink to prior estimate, log-absolute residual order statistic; no guaranteed calibration under distribution shift or complete-case sampling.",
    }


def freeze(pre, protocol_hash, model=None):
    amt = check_pre(pre)
    fail_if(re.fullmatch(r"[0-9a-f]{64}", protocol_hash or '') is None, "Frozen protocol digest required.")
    predictor = {
        "kind": "advertised-estimate",
        "point": rounded(amt),
        "interval": [rounded(amt * Decimal(".75")), rounded(amt * Decimal("1.25"))],
        "interval_kind": "illustrative stress band, not a calibrated confidence interval",
    }
    challenger = {"status": "abstain", "reason": "Separate historical fit unavailable"}
    if model and model.get('status') == 'trained':
        fail_if(
            model.get('version') != VERSION
            or pre["split"] != "test"
            or pre["case_id"] in model.get("training_case_ids", [])
            or group(pre['buyer']) in model.get('actor_groups', []),
            "Held-out subject overlaps training or fold is not held out.",
        )
        fail_if(
            date(model["latest_training_or_validation_disclosure"]) >= date(pre["as_of"]),
            "Training labels not available at cutoff.",
        )
        shift, radius = model.get('shift'), model.get('radius')
        fail_if(
            not all(type(x) in (int, float) and isfinite(x) for x in [shift, radius])
            or not 0 <= radius <= 55
            or abs(shift) > 40,
            "Invalid fitted state",
        )
        point = float(amt) * exp(shift)
        challenger = {
            "status": "issued",
            "point": rounded(point),
            "interval": [rounded(point * exp(-radius)), rounded(point * exp(radius))],
            "interval_kind": "predeclared validation-residual envelope; coverage must be measured on held-out outcomes",
            "fit_digest": digest(model),
        }
    raw = {
        "version": VERSION,
        "case_id": pre["case_id"],
        "split": pre["split"],
        "as_of": pre["as_of"],
        "pre_digest": digest(pre),
        "protocol_digest": protocol_hash,
        "currency": pre["currency"],
        "baseline": predictor,
        "challenger": challenger,
        "strict_actual_before_disclosure": None,
    }
    return {**raw, "prediction_digest": digest(raw)}


def metrics(pre, gold, preds, protocol_hash):
    by, gy = validate_frame(pre, gold)
    pp = {p["case_id"]: p for p in preds}
    fail_if(len(pp) != len(preds) or set(pp) != set(by), "Prediction IDs do not match unique case IDs.")
    result = []
    for k, x in by.items():
        p = pp[k]
        raw = {a: b for a, b in p.items() if a != "prediction_digest"}
        fail_if(
            p['prediction_digest'] != digest(raw)
            or p['pre_digest'] != digest(x)
            or p['protocol_digest'] != protocol_hash
            or p['case_id'] != x['case_id']
            or p['as_of'] != x['as_of']
            or p['split'] != x['split'],
            "Prediction is not bound to original data, cutoff and frozen methods.",
        )
        y = check_pair(x, gy[k])
        entry = {"case_id": k, "split": x['split'], "observed": rounded(y), "baseline": None, "challenger": None}
        for kind in ['baseline', 'challenger']:
            v = p[kind]
            if v.get('status') == 'abstain':
                continue
            v0 = value(v['point'])
            lo, hi = [Decimal(n) for n in v['interval']]
            fail_if(not lo.is_finite() or not hi.is_finite() or min(lo, hi) < 0 or hi < lo, "Invalid interval.")
            entry[kind] = {
                "point_error_pct": float(100 * abs(v0 - y) / y),
                "absolute_error": float(abs(v0 - y)),
                "covered": bool(lo <= y <= hi),
                "width": float(hi - lo),
                "width_relative_to_outcome_pct": float(100 * (hi - lo) / y),
                "point_equal_to_disclosure": v0 == y,
            }
        result.append(entry)

    def summary(rs, k):
        vals = [r[k] for r in rs if r[k] is not None]
        out = dict(n=len(rs), issued=len(vals), abstentions=len(rs) - len(vals))
        if not vals:
            return {**out, "coverage": None, "median_absolute_percentage_error": None, "mean_absolute_error_gbp": None}
        return {
            **out,
            "covered": sum(x["covered"] for x in vals),
            "coverage": sum(x["covered"] for x in vals) / len(vals),
            "median_absolute_percentage_error": statistics.median(x["point_error_pct"] for x in vals),
            "mean_absolute_error_gbp": statistics.mean(x["absolute_error"] for x in vals),
            "median_width_gbp": statistics.median(x["width"] for x in vals),
            "median_width_relative_to_outcome_pct": statistics.median(x["width_relative_to_outcome_pct"] for x in vals),
            "exact_point_matches": sum(x["point_equal_to_disclosure"] for x in vals),
        }

    agg = {
        sp: {k: summary([r for r in result if r["split"] == sp], k) for k in ['baseline', 'challenger']}
        for sp in ['development', 'validation', 'test']
    }
    return {
        "schema": VERSION,
        "scope": "UK public civil procurement award face values in GBP on a deliberately disclosure-matched cohort; not signed individual annual RL contract values.",
        "summary": agg,
        "scored": result,
        "limitations": [
            "Later contracting-authority disclosures are separate releases, not an independent third-party audit of money paid.",
            "Numerical test results are not calibration of unrelated frontier-lab sales. Selection on available paired amounts can bias results; read frame/exclusions.",
            "Exact matches may be administrative reuse of estimated value. No synthetic records count toward the field denominator.",
        ],
    }
