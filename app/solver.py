"""Line-style / extraction solver.

Domain rules (from the brief):

* Three line styles only; one series uses the SAME style in every chart.
* Two lines drawn together that intersect or merely touch must use different
  styles (a "touch" conflict).
* If two lines share a coincident segment, at least one of the two series must
  be extracted ("coincident" conflict). Extracted series are pulled out of the
  combined plot and drawn separately beside every chart they appear in.
* Extraction is series-global, so the number of extracted series across the
  whole manuscript must be minimal.
* An approved ("signed-off") chart freezes the style and extraction flag of
  every series appearing in it.

The search is exhaustive over the <= 10 series: extraction masks are tried in
increasing pop-count order, and for each mask the remaining conflict graph is
3-coloured with a backtracking search that respects frozen variables. The first
feasible mask therefore gives the minimum number of extracted series, and the
colouring gives globally consistent styles.
"""

from __future__ import annotations

from collections import defaultdict

LINE_STYLES = ("solid", "dashed", "dotted")
STYLE_INDEX = {name: i for i, name in enumerate(LINE_STYLES)}

TOUCH = "touch"          # intersect or touch -> different styles needed
COINCIDENT = "coincident"  # overlapping segment -> at least one extracted


def pair_relation(ys_a, ys_b):
    """Return the strongest geometric conflict between two series in one chart.

    Both value lists have the same length N (equidistant shared abscissae).
    Returns COINCIDENT, TOUCH or None.

    Geometric meaning on each interval [i, i+1] of the piecewise-linear
    polylines, using d = y_a - y_b at the endpoints:

    * d0 == 0 and d1 == 0 -> coincident segment (both lines overlap);
    * d0 == 0 or d1 == 0 -> they touch at an endpoint;
    * d0 and d1 have strict opposite signs -> they cross inside;
    * d0 == d1 != 0 -> parallel distinct segments, no conflict;
    * otherwise (same sign, different magnitude) -> no meeting point.
    """
    n = len(ys_a)
    strongest = None
    for i in range(n - 1):
        d0 = ys_a[i] - ys_b[i]
        d1 = ys_a[i + 1] - ys_b[i + 1]
        if d0 == 0 and d1 == 0:
            return COINCIDENT
        if d0 == 0 or d1 == 0 or (d0 > 0 > d1) or (d0 < 0 < d1):
            strongest = TOUCH
    # Single-point charts can still touch at the only point.
    if n == 1 and ys_a[0] == ys_b[0]:
        strongest = TOUCH
    return strongest


def build_edges(charts):
    """Build conflict edges from chart data.

    ``charts`` maps chart_id -> {series_id: [int y-values]}.
    Returns a dict ``(a, b) -> set of chart ids`` keyed by the edge kind,
    i.e. {"touch": {frozenset({a,b}): {charts...}}, "coincident": {...}}.
    """
    edges = {TOUCH: defaultdict(set), COINCIDENT: defaultdict(set)}
    for chart_id, series_values in charts.items():
        ids = sorted(series_values)
        for x in range(len(ids)):
            for y in range(x + 1, len(ids)):
                a, b = ids[x], ids[y]
                kind = pair_relation(series_values[a], series_values[b])
                if kind is not None:
                    edges[kind][frozenset((a, b))].add(chart_id)
                    if kind == COINCIDENT:
                        # A coincident segment also touches at its endpoints,
                        # but once one side is extracted that edge is moot too.
                        edges[TOUCH][frozenset((a, b))].add(chart_id)
    return edges


def solve(charts, series_ids, frozen=None):
    """Find a minimum-extraction, globally consistent style assignment.

    ``frozen`` maps series_id -> {"extracted": bool, "style": name-or-None}.
    Frozen series come from already signed-off charts.

    Returns a dict:
      {"ok": True, "extracted": [ids], "styles": {id: style_name}}
    or:
      {"ok": False, "conflicts": [ {kind, series, chart_ids, reason}, ... ]}
    """
    frozen = frozen or {}
    edges = build_edges(charts)
    touch_edges = dict(edges[TOUCH])
    coincident_edges = dict(edges[COINCIDENT])

    forced_extracted = sorted(
        sid for sid, f in frozen.items() if f.get("extracted")
    )
    forced_kept = sorted(
        sid for sid, f in frozen.items() if not f.get("extracted")
    )
    free_ids = sorted(sid for sid in series_ids if sid not in frozen)

    # Reject masks that contradict a frozen extraction flag, and masks that
    # leave a coincident edge with neither endpoint extracted.
    def mask_allowed(mask):
        extracted = set(forced_extracted)
        for pos, sid in enumerate(free_ids):
            if mask & (1 << pos):
                extracted.add(sid)
        if any(sid in extracted for sid in forced_kept):
            return False
        for edge in coincident_edges:
            if edge.isdisjoint(extracted):
                return False
        return True

    solutions = []
    # Pop-count order guarantees the first feasible mask minimises extraction.
    for count in range(len(free_ids) + 1):
        for mask in range(1 << len(free_ids)):
            if mask.bit_count() != count or not mask_allowed(mask):
                continue
            extracted = set(forced_extracted)
            for pos, sid in enumerate(free_ids):
                if mask & (1 << pos):
                    extracted.add(sid)
            adjacency = defaultdict(set)
            for edge in touch_edges:
                if edge & extracted:
                    continue
                a, b = tuple(edge)
                adjacency[a].add(b)
                adjacency[b].add(a)
            domains = {}
            for sid in series_ids:
                if sid in extracted:
                    continue
                f = frozen.get(sid)
                if f and f.get("style") is not None:
                    domains[sid] = [STYLE_INDEX[f["style"]]]
                else:
                    domains[sid] = [0, 1, 2]
            colouring = _colour(adjacency, domains)
            if colouring is not None:
                solutions.append((extracted, colouring))
        if solutions:
            break

    if not solutions:
        return {"ok": False, "conflicts": _diagnose(
            charts, series_ids, frozen, touch_edges, coincident_edges
        )}

    # Deterministic pick among equally-good masks: fewest conflicts on frozen
    # colour constraints cannot occur (all feasible), so prefer the mask whose
    # colouring is lexicographically smallest by series id.
    def solution_key(solution):
        extracted, colouring = solution
        return tuple(colouring.get(sid, -1) for sid in sorted(series_ids))

    extracted, colouring = min(solutions, key=solution_key)
    return {
        "ok": True,
        "extracted": sorted(extracted),
        "styles": {
            sid: LINE_STYLES[colouring[sid]]
            for sid in series_ids
            if sid not in extracted
        },
        # Extracted series still need *a* style (they are drawn solo too);
        # frozen ones keep theirs, free ones default to solid.
        "extracted_styles": {
            sid: (
                frozen.get(sid, {}).get("style")
                or LINE_STYLES[0]
            )
            for sid in sorted(extracted)
        },
    }


def _colour(adjacency, domains):
    """3-colouring backtracking with MRV; frozen variables have singleton
    domains. Returns {node: colour} or None."""
    nodes = set(domains)
    assignment = {}

    def backtrack(unassigned):
        if not unassigned:
            return dict(assignment)
        # Minimum remaining values, tie-break on highest degree then id.
        node = min(
            unassigned,
            key=lambda v: (
                len([c for c in domains[v] if c not in
                     {assignment[u] for u in adjacency[v] if u in assignment}]),
                -len(adjacency[v]),
                v,
            ),
        )
        used = {assignment[u] for u in adjacency[node] if u in assignment}
        for colour in domains[node]:
            if colour in used:
                continue
            assignment[node] = colour
            result = backtrack(unassigned - {node})
            if result is not None:
                return result
            del assignment[node]
        return None

    return backtrack(set(nodes))


def _diagnose(charts, series_ids, frozen, touch_edges, coincident_edges):
    """Explain why no feasible proof exists, naming charts and series."""
    conflicts = []

    # 1) Coincident edges blocked because both ends are frozen non-extracted.
    for edge, chart_ids in sorted(coincident_edges.items(),
                                  key=lambda kv: sorted(kv[0])):
        a, b = tuple(sorted(edge))
        fa, fb = frozen.get(a), frozen.get(b)
        if (fa and not fa.get("extracted")) and (fb and not fb.get("extracted")):
            conflicts.append({
                "kind": COINCIDENT,
                "series": [a, b],
                "chart_ids": sorted(chart_ids),
                "reason": "重合线段要求至少拆出一条，但两个系列都已被签样固定为不拆出",
            })

    # 2) Touch graph among the forced-kept (frozen non-extracted) vertices.
    #    Any non-3-colourable component is an unresolvable style conflict.
    kept = {sid for sid, f in frozen.items() if not f.get("extracted")}
    adjacency = defaultdict(set)
    edge_charts = {}
    for edge, chart_ids in touch_edges.items():
        if edge <= kept:
            a, b = tuple(edge)
            adjacency[a].add(b)
            adjacency[b].add(a)
            edge_charts[frozenset((a, b))] = sorted(chart_ids)

    remaining = set(adjacency)
    while remaining:
        start = min(remaining)
        component, stack = set(), [start]
        while stack:
            node = stack.pop()
            if node in component:
                continue
            component.add(node)
            stack.extend(adjacency[node] - component)
        remaining -= component

        comp_edges = [
            (edge, cids) for edge, cids in edge_charts.items()
            if edge <= component
        ]
        comp_domains = {}
        for sid in component:
            style = frozen[sid].get("style")
            comp_domains[sid] = (
                [STYLE_INDEX[style]] if style is not None else [0, 1, 2]
            )
        comp_adj = {sid: adjacency[sid] for sid in component}
        if _colour(comp_adj, comp_domains) is None:
            conflicts.append({
                "kind": TOUCH,
                "series": sorted(component),
                "chart_ids": sorted({
                    cid for _, cids in comp_edges for cid in cids
                }),
                "reason": "相交/相触系列在三种线型内无法互不相同，"
                          "且相关系列均已被签样固定、不能拆出",
                "edges": [
                    {"series": sorted(edge), "chart_ids": cids}
                    for edge, cids in sorted(
                        comp_edges, key=lambda kv: sorted(kv[0])
                    )
                ],
            })
    return conflicts
