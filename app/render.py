"""Black-and-white SVG rendering for proof pages.

Each chart is rendered as one main panel containing the non-extracted series
plus one small side panel per extracted series appearing in that chart.
A legend (line style + marker + series name) is drawn above the panels.
"""

from __future__ import annotations

from xml.sax.saxutils import escape

from .solver import LINE_STYLES

# Distinct markers so series stay distinguishable in a pure black-and-white
# handout even where two lines happen to use the same style.
MARKERS = ("circle", "square", "triangle", "diamond", "cross", "plus")

STYLE_DASHARRAY = {
    "solid": None,
    "dashed": "9,6",
    "dotted": "2,5",
}


def _marker_def(marker, x, y, size=4):
    if marker == "circle":
        return f'<circle cx="{x}" cy="{y}" r="{size}" fill="none" stroke="#000" stroke-width="1.4"/>'
    if marker == "square":
        return (f'<rect x="{x - size}" cy="{y - size}" width="{2 * size}" '
                f'height="{2 * size}" fill="none" stroke="#000" stroke-width="1.4"/>')
    if marker == "triangle":
        d = f"M {x} {y - size - 1} L {x + size + 1} {y + size} L {x - size - 1} {y + size} Z"
        return f'<path d="{d}" fill="none" stroke="#000" stroke-width="1.4"/>'
    if marker == "diamond":
        d = f"M {x} {y - size - 1} L {x + size + 1} {y} L {x} {y + size + 1} L {x - size - 1} {y} Z"
        return f'<path d="{d}" fill="none" stroke="#000" stroke-width="1.4"/>'
    if marker == "cross":
        return (f'<path d="M {x - size} {y - size} L {x + size} {y + size} '
                f'M {x + size} {y - size} L {x - size} {y + size}" '
                f'stroke="#000" stroke-width="1.4"/>')
    # plus
    return (f'<path d="M {x - size} {y} L {x + size} {y} '
            f'M {x} {y - size} L {x} {y + size}" '
            f'stroke="#000" stroke-width="1.4"/>')


def _polyline_points(values, x0, w, y0, h, ymin, ymax):
    n = len(values)
    span = (ymax - ymin) or 1
    pts = []
    for i, v in enumerate(values):
        x = x0 + (w * i / (n - 1) if n > 1 else w / 2)
        y = y0 + h - (v - ymin) / span * h
        pts.append((x, y))
    return pts


def _draw_panel(values_by_series, width, height, title=None):
    """Render one coordinate panel; returns an SVG <g> snippet string."""
    pad_l, pad_r, pad_t, pad_b = 34, 12, 22, 26
    x0, y0 = pad_l, pad_t
    w = width - pad_l - pad_r
    h = height - pad_t - pad_b

    all_values = [
        v for entry in values_by_series.values() for v in entry[3]
    ]
    if not all_values:
        all_values = [0, 1]
    ymin, ymax = min(all_values), max(all_values)
    if ymin == ymax:
        ymin -= 1
        ymax += 1
    # pad the value range slightly so markers are not clipped
    margin = (ymax - ymin) * 0.08
    ymin -= margin
    ymax += margin

    parts = [
        f'<rect x="{x0}" y="{y0}" width="{w}" height="{h}" '
        f'fill="#fff" stroke="#000" stroke-width="1.2"/>',
    ]
    # y gridlines + labels (up to 5)
    steps = 4
    for k in range(steps + 1):
        val = ymin + (ymax - ymin) * k / steps
        gy = y0 + h - h * k / steps
        parts.append(
            f'<line x1="{x0}" y1="{gy:.1f}" x2="{x0 + w}" y2="{gy:.1f}" '
            f'stroke="#bbb" stroke-width="0.6" stroke-dasharray="3,4"/>'
        )
        parts.append(
            f'<text x="{x0 - 5}" y="{gy + 3.5:.1f}" text-anchor="end" '
            f'font-size="10" fill="#000">{val:.0f}</text>'
        )
    # x ticks
    n = max((len(entry[3]) for entry in values_by_series.values()),
            default=2)
    n = max(n, 2)
    for i in range(n):
        gx = x0 + w * i / (n - 1)
        parts.append(
            f'<line x1="{gx:.1f}" y1="{y0 + h}" x2="{gx:.1f}" y2="{y0 + h + 4}" '
            f'stroke="#000" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{gx:.1f}" y="{y0 + h + 16}" text-anchor="middle" '
            f'font-size="10" fill="#000">{i + 1}</text>'
        )

    for sid, (name, style, marker, values) in values_by_series.items():
        pts = _polyline_points(values, x0, w, y0, h, ymin, ymax)
        pstr = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        dash = STYLE_DASHARRAY.get(style)
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        parts.append(
            f'<polyline points="{pstr}" fill="none" stroke="#000" '
            f'stroke-width="1.8"{dash_attr}/>'
        )
        for x, y in pts:
            parts.append(_marker_def(marker, x, y))

    if title:
        parts.append(
            f'<text x="{x0}" y="{y0 - 7}" font-size="12" '
            f'font-weight="bold" fill="#000">{escape(title)}</text>'
        )
    return "".join(parts)


def _legend_svg(items, width):
    """items: list of (name, style, marker)."""
    line_h = 18
    height = line_h * max(1, (len(items) + 3) // 4) + 8
    col_w = width / 4
    parts = [f'<rect x="0" y="0" width="{width}" height="{height}" fill="#fff"/>']
    for idx, (name, style, marker) in enumerate(items):
        col, row = idx % 4, idx // 4
        bx = col * col_w + 6
        by = row * line_h + 12
        dash = STYLE_DASHARRAY.get(style)
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        parts.append(
            f'<line x1="{bx}" y1="{by}" x2="{bx + 34}" y2="{by}" '
            f'stroke="#000" stroke-width="1.8"{dash_attr}/>'
        )
        parts.append(_marker_def(marker, bx + 17, by, size=3.5))
        parts.append(
            f'<text x="{bx + 42}" y="{by + 4}" font-size="11" '
            f'fill="#000">{escape(str(name))}</text>'
        )
    return f'<g>{"".join(parts)}</g>', height


def render_chart_svg(chart_name, rows, proof, n_points, width=760):
    """rows: list of dicts with series_id, series_name, y_values (this chart).
    proof: proof payload containing styles/extracted/markers.
    """
    styles = {int(k): v for k, v in proof["styles"].items()}
    extracted_styles = {int(k): v for k, v in proof.get("extracted_styles", {}).items()}
    extracted = set(proof["extracted"])
    markers = {int(k): v for k, v in proof["markers"].items()}

    main, sides = {}, {}
    legend_items = []
    unknown = []
    for row in rows:
        sid = row["series_id"]
        name = row["series_name"]
        values = row["y_values"]
        marker = markers.get(sid, MARKERS[sid % len(MARKERS)])
        if sid in extracted:
            style = extracted_styles.get(sid, LINE_STYLES[0])
            sides[sid] = (name, style, marker, values)
        else:
            # Series added after the current proof: render with a safe default
            # until the next proof assigns a real style.
            if sid not in styles:
                unknown.append(name)
            style = styles.get(sid, LINE_STYLES[0])
            main[sid] = (name, style, marker, values)
        legend_items.append((name, style, marker))

    legend_g, legend_h = _legend_svg(legend_items, width)

    panel_h = 300
    side_h = 170
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" '
        f'viewBox="0 0 {width} 1000" role="img">',
        f'<g transform="translate(0,0)">{legend_g}</g>',
        f'<g transform="translate(0,{legend_h + 6})">',
        _draw_panel(main, width, panel_h, title=f"{chart_name}（合绘）"),
    ]
    y_cursor = panel_h + 12
    for sid, (name, style, marker, values) in sides.items():
        parts.append(
            f'<g transform="translate(0,{y_cursor})">'
            + _draw_panel(
                {sid: (name, style, marker, values)},
                width, side_h,
                title=f"拆出：{name}",
            )
            + "</g>"
        )
        y_cursor += side_h + 12

    total_h = legend_h + 6 + y_cursor
    parts.append("</g>")
    parts.append(f'<rect x="0" y="0" width="{width}" height="{total_h}" fill="none"/>')
    parts.append("</svg>")
    svg = "".join(parts)
    # Set the real height now that all panels are known.
    return svg.replace('viewBox="0 0 760 1000" height="1000"',
                       f'viewBox="0 0 {width} {total_h}" height="{total_h}"')
