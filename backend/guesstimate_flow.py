"""Pure constrained allocation solver. Both tests and UI inputs are bounded; no network or filesystem access."""

from __future__ import annotations
from collections import defaultdict, deque
from decimal import Decimal as D, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from typing import NamedTuple

MAX = D("10000000000000")


class Conflict(ValueError):
    pass


def decimal(x, limit=MAX):
    if type(x) not in (int, float, str, D):
        raise ValueError("Expected a finite nonnegative number.")
    if len(str(x)) > 80:
        raise ValueError("Numeric input is too long.")
    try:
        d = D(str(x))
    except InvalidOperation:
        raise ValueError("Invalid number; supply value and unit separately.") from None
    if not d.is_finite() or d < 0 or d > limit or d.as_tuple().exponent < -12:
        raise ValueError("Invalid numeric scale, precision, unit, or magnitude.")
    return d


def idx(v, what):
    if (
        not isinstance(v, (tuple, list))
        or not 1 <= len(v) <= 16
        or any(not isinstance(k, str) or not k or len(k) > 100 for k in v)
        or len(set(v)) != len(v)
    ):
        raise ValueError("Invalid or repeated " + what + " labels.")
    return list(v)


def span(pair):
    if not isinstance(pair, (tuple, list)) or len(pair) != 2:
        raise ValueError("Supply [low,high]; high may be null for a one-sided bound.")
    l = decimal(pair[0])
    h = None if pair[1] is None else decimal(pair[1])
    if h is not None and h < l:
        raise ValueError("Bounds reversed.")
    # Outward rounding to the smallest displayed unit: one hundredth of the planning currency/unit.
    return int((l * 100).to_integral_value(rounding=ROUND_FLOOR)), None if h is None else int(
        (h * 100).to_integral_value(rounding=ROUND_CEILING)
    )


class Edge(NamedTuple):
    u: object
    v: object
    lo: int
    hi: object
    key: object


class Residual:
    def __init__(self):
        self.g = defaultdict(list)

    def add(self, u, v, c):
        f = [v, int(c), None]
        b = [u, 0, f]
        f[2] = b
        self.g[u].append(f)
        self.g[v].append(b)
        return f

    def send(self, s, t, cap):
        amount = 0
        while amount < cap:
            seen = {s: None}
            q = deque([s])
            while q and t not in seen:
                u = q.popleft()
                for a in self.g[u]:
                    if a[1] > 0 and a[0] not in seen:
                        seen[a[0]] = (u, a)
                        q.append(a[0])
            if t not in seen:
                break
            d = cap - amount
            v = t
            while v != s:
                u, a = seen[v]
                d = min(d, a[1])
                v = u
            v = t
            while v != s:
                u, a = seen[v]
                a[1] -= d
                a[2][1] += d
                v = u
            amount += d
        return amount


def feasible(edges):
    budget = 1 + sum(e.lo + (e.hi or 0) for e in edges)
    r = Residual()
    balance = defaultdict(int)
    ptr = []
    for e in edges:
        if e.hi is not None and e.hi < e.lo:
            raise Conflict("disjoint observations for " + str(e.key))
        a = r.add(e.u, e.v, (e.hi if e.hi is not None else budget) - e.lo)
        ptr.append(a)
        balance[e.u] -= e.lo
        balance[e.v] += e.lo
    total = 0
    for u, b in balance.items():
        if b > 0:
            r.add("+", u, b)
            total += b
        if b < 0:
            r.add(u, "-", -b)
    if r.send("+", "-", total) != total:
        raise Conflict("no coherent allocation satisfies the active cross-slice constraints")
    return [e.lo + a[2][1] for e, a in zip(edges, ptr)]


def max_unlimited_path(edges, s, t, exclude):
    g = defaultdict(list)
    for i, e in enumerate(edges):
        if i != exclude and e.hi is None:
            g[e.u].append(e.v)
    seen = {s}
    q = deque([s])
    while q:
        for v in g[q.popleft()]:
            if v == t:
                return True
            if v not in seen:
                seen.add(v)
                q.append(v)
    return False


def extremum(edges, base, i, increase=False):
    tgt = edges[i]
    s, t = (tgt.v, tgt.u) if increase else (tgt.u, tgt.v)
    if increase and tgt.hi is None and max_unlimited_path(edges, s, t, i):
        return None, None
    big = 1 + sum((e.hi or 0) + f for e, f in zip(edges, base))
    head = (tgt.hi - base[i] if tgt.hi is not None else big) if increase else base[i] - tgt.lo
    r = Residual()
    pairs = []
    for j, (e, f) in enumerate(zip(edges, base)):
        if j == i:
            pairs.append(None)
            continue
        a = r.add(e.u, e.v, e.hi - f if e.hi is not None else big)
        b = r.add(e.v, e.u, f - e.lo)
        pairs.append((a, b))
    delta = r.send(s, t, head)
    w = [f + (ab[0][2][1] - ab[1][2][1] if ab else 0) for f, ab in zip(base, pairs)]
    w[i] += delta if increase else -delta
    return w[i], w


def as_amount(i):
    if i is None:
        return None
    return i // 100 if i % 100 == 0 else i / 100


def transport(pool, rows, cols, row_limits=None, col_limits=None, cell_limits=None):
    rows = idx(rows, "buyer")
    cols = idx(cols, "sector")
    rset = set(rows)
    cset = set(cols)
    row_limits = row_limits or {}
    col_limits = col_limits or {}
    cell_limits = cell_limits or {}
    if (
        not all(isinstance(m, dict) for m in (row_limits, col_limits, cell_limits))
        or set(row_limits) - rset
        or set(col_limits) - cset
        or any(not isinstance(k, tuple) or len(k) != 2 or k[0] not in rset or k[1] not in cset for k in cell_limits)
    ):
        raise ValueError("Constraint refers to an unknown or invalid dimension.")
    all_edges = []

    def edge(u, v, pair, key):
        l, h = span(pair)
        all_edges.append(Edge(u, v, l, h, key))

    edge("sink", "source", pool, ("p",))
    for r in rows:
        edge("source", ("r", r), row_limits.get(r, [0, None]), ("r", r))
    for c in cols:
        edge(("c", c), "sink", col_limits.get(c, [0, None]), ("c", c))
    for r in rows:
        for c in cols:
            edge(("r", r), ("c", c), cell_limits.get((r, c), [0, None]), ("x", r, c))
    try:
        base = feasible(all_edges)
    except Conflict as err:
        return {"state": "conflicting_constraints", "intervals": None, "reason": str(err)}
    all_bounds = {}
    for i, e in enumerate(all_edges):
        lo, _ = extremum(all_edges, base, i, False)
        hi, _ = extremum(all_edges, base, i, True)
        all_bounds[e.key] = [as_amount(lo), as_amount(hi)]
    # A witness only proves feasibility, never an expected split.
    return {
        "state": "feasible",
        "pool": all_bounds["p",],
        "rows": [{"buyer": r, "bounds": all_bounds["r", r]} for r in rows],
        "columns": [{"sector": c, "bounds": all_bounds["c", c]} for c in cols],
        "cells": [
            {
                "buyer": r,
                "sector": c,
                "bounds": all_bounds["x", r, c],
                "informative": all_bounds["x", r, c] != [0, all_bounds["p",][1]],
            }
            for r in rows
            for c in cols
        ],
        "warning": "Each interval is a separate sharp projection of one feasible set. Its endpoints cannot be added, and a zero lower bound is not a zero sale.",
    }
