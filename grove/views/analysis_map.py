# SPDX-FileCopyrightText: 2024-2026 Knut Zoch
# SPDX-License-Identifier: GPL-3.0-only

"""Lay out and render the prepared ongoing collection as a standalone, linked SVG."""

import math
from collections import deque
from html import escape
from textwrap import wrap
from urllib.parse import urlencode

from attrs import define

from ..provenance import generator_credit
from .map_routing import GapRouter
from .markdown.links import anchor

# Hub ink, analysis fill, and a line colour visible on both light and dark pages.
PALETTE = (
    ("#126868", "#c6e9dc", "#348c82"),
    ("#96472f", "#f7d6b9", "#b66b4e"),
    ("#64478b", "#e3d5f3", "#9473b3"),
    ("#345e89", "#cddff1", "#6086a8"),
    ("#7a3d61", "#eed1e0", "#a96d90"),
    ("#666028", "#e6e1b9", "#898044"),
)
GREY = ("#53616a", "#e2e6e4", "#798991")
ONGOING = "../ongoing/"
FOOTER_HEIGHT = 24


@define(eq=False)
class Bubble:
    radius: float
    x: float = 0
    y: float = 0


def label_radius(lines, *, reference=""):
    """Fit the corners of every line, including the displayed reference, inside a disc."""
    corners = [
        math.hypot(len(line) * 5.2, abs((i - (len(lines) - 1) / 2) * 17) + 16)
        for i, line in enumerate(lines)
    ]
    if reference:
        corners.append(math.hypot(len(reference) * 4.35, len(lines) * 8.5 + 19))
    return max(57, *corners) + 5


def orbit(center_radius, radii, start):
    """Place disjoint discs on one orbit, allocating each its angular diameter."""
    margin = 10
    padded = [r + margin for r in radii]
    low = center_radius + max(padded) + margin
    high = low + sum(padded)
    for _ in range(32):
        distance = (low + high) / 2
        if sum(math.asin(r / distance) for r in padded) > math.pi:
            low = distance
        else:
            high = distance
    angles = [math.asin(r / high) for r in padded]
    gap = (math.tau - 2 * sum(angles)) / len(radii)
    angle = start - angles[0]
    points = []
    for half in angles:
        angle += half
        points.append((high * math.cos(angle), high * math.sin(angle)))
        angle += half + gap
    return points


def pack_neighbours(hub, neighbours):
    """Use successive staggered rings as a subgroup grows."""
    extent = hub.radius
    start = 0
    ring = 1
    while start < len(neighbours):
        members = neighbours[start : start + 6 * ring]
        positions = orbit(extent, [n.radius for n in members], ring * 2.4)
        for node, position in zip(members, positions, strict=True):
            node.x, node.y = position
        extent = max(math.hypot(n.x, n.y) + n.radius for n in members)
        start += len(members)
        ring += 1
    return extent


def neighbourhoods(graph, primary):
    """Assign each bubble to its nearest primary hub along recorded edges."""
    owners = {hub: hub for hub in primary}
    clusters = {hub: [] for hub in primary}

    def spread(seeds):
        queue = deque(seeds)
        while queue:
            node = queue.popleft()
            owner = owners[node]
            for neighbour in graph[node]:
                if neighbour not in owners:
                    owners[neighbour] = owner
                    clusters[owner].append(neighbour)
                    queue.append(neighbour)

    spread(primary)
    # Hubs precede analyses. Keep each detached external network together.
    for node in graph:
        if node not in owners:
            owners[node] = node
            clusters[node] = []
            spread([node])
    return clusters


def compact_axis(nodes, axis, across):
    """Move discs closer on one axis without changing their order or clearance."""
    ordered = sorted(nodes, key=lambda node: getattr(node, axis))
    positions = [getattr(node, axis) * 0.75 for node in ordered]
    transverse = [getattr(node, across) for node in ordered]
    # Leave a corridor that a connection can use between neighbouring discs.
    padded = [node.radius + 9 for node in ordered]
    before = [[] for _ in ordered]
    active = []
    for i in sorted(range(len(ordered)), key=lambda j: transverse[j] - padded[j]):
        lower = transverse[i] - padded[i]
        active = [j for j in active if transverse[j] + padded[j] > lower]
        for j in active:
            # Overlapping projections require this much space along the packing axis.
            radius = padded[i] + padded[j]
            delta = transverse[i] - transverse[j]
            gap = math.sqrt(max(0, radius**2 - delta**2))
            before[max(i, j)].append((min(i, j), gap))
        active.append(i)

    # Average two feasible placements to avoid pushing every row to one side.
    forward, backward = positions.copy(), positions.copy()
    for i, neighbours in enumerate(before):
        for j, gap in neighbours:
            forward[i] = max(forward[i], forward[j] + gap)
    for i in reversed(range(len(ordered))):
        for j, gap in before[i]:
            backward[j] = min(backward[j], backward[i] - gap)
    for node, low, high in zip(ordered, forward, backward, strict=True):
        setattr(node, axis, (low + high) / 2)


def compact(nodes):
    # The initial orbits reserve room for each entire subgroup. Pack their actual
    # outlines so that neighbouring clusters can share the empty parts of a ring.
    if len(nodes) > 1:
        for _ in range(8):
            compact_axis(nodes, "y", "x")
            compact_axis(nodes, "x", "y")


def rotate(nodes, angle):
    c, s = math.cos(angle), math.sin(angle)
    for node in nodes:
        node.x, node.y = c * node.x - s * node.y, s * node.x + c * node.y


def orient(nodes, angle):
    """Align the longest axis of the bubble centres with the given direction."""
    mean_x = sum(n.x for n in nodes) / len(nodes)
    mean_y = sum(n.y for n in nodes) / len(nodes)
    cross = sum(2 * (n.x - mean_x) * (n.y - mean_y) for n in nodes)
    diff = sum((n.x - mean_x) ** 2 - (n.y - mean_y) ** 2 for n in nodes)
    theta = angle - math.atan2(cross, diff) / 2
    rotate(nodes, theta)


def pack_cloud(nodes, aspect):
    """Let outer bubbles settle diagonally into gaps, keeping the best fit for the available space."""
    if len(nodes) < 2:
        return

    def canvas_width():
        width = max(n.x + n.radius for n in nodes) - min(n.x - n.radius for n in nodes)
        height = max(n.y + n.radius for n in nodes) - min(n.y - n.radius for n in nodes)
        return max(width, height / aspect)

    compact(nodes)
    best_width = canvas_width()
    best = [(n.x, n.y) for n in nodes]
    angle = math.pi / 9
    for _ in range(12):
        # Alternating shallow diagonals lets neighbours stagger while preserving
        # their local order. Measure each candidate back in the page orientation.
        for turn in (angle, -angle):
            rotate(nodes, turn)
            compact_axis(nodes, "x", "y")
            compact_axis(nodes, "y", "x")
        width = canvas_width()
        if width < best_width:
            best_width = width
            best = [(n.x, n.y) for n in nodes]
        angle = -angle
    for node, position in zip(nodes, best, strict=True):
        node.x, node.y = position


def total_link_length(position, neighbours):
    return sum(math.hypot(position.x - n.x, position.y - n.y) for n in neighbours)


def layout(center, graph, primary, *, angle=0):
    clusters = neighbourhoods(graph, primary)
    radii = {hub: pack_neighbours(hub, nodes) for hub, nodes in clusters.items()}

    def translate(hub, x, y):
        for node in [hub, *clusters[hub]]:
            node.x += x
            node.y += y

    if primary:
        for hub, (x, y) in zip(
            primary,
            orbit(center.radius, [radii[h] for h in primary], -math.pi / 2),
            strict=True,
        ):
            translate(hub, x, y)

    # Put shared analyses on the side facing their other affiliations. Single-hub
    # neighbours can take the remaining positions around the same subgroup.
    for hub in primary:
        members = clusters[hub]
        for node in sorted(members, key=lambda n: -len(graph[n])):
            if graph[node] == [hub]:
                continue

            old = total_link_length(node, graph[node])
            best = node
            saving = 0
            for candidate in members:
                if candidate is node or candidate in graph[node]:
                    continue
                gain = (
                    old
                    - total_link_length(candidate, graph[node])
                    + total_link_length(candidate, graph[candidate])
                    - total_link_length(node, graph[candidate])
                )
                if gain > saving:
                    best, saving = candidate, gain
            node.x, best.x = best.x, node.x
            node.y, best.y = best.y, node.y

    main = [center, *primary, *(n for h in primary for n in clusters[h])]
    # Spread the cloud horizontally to leave room for the footer and detached rows.
    orient(main, angle)
    detached = [h for h in clusters if h not in primary]
    pack_cloud(main, 0.9 if detached else 1.0)
    bottom = max(n.y + n.radius for n in main)
    if not detached:
        return None
    left = min(n.x - n.radius for n in main)
    right = max(n.x + n.radius for n in main)
    middle = (left + right) / 2
    # Use each detached component's actual bounds. A lone neighbour can occupy
    # just one side of its hub, especially common for external-only subgroups.
    bounds = {}
    for hub in detached:
        nodes = [hub, *clusters[hub]]
        orient(nodes, 0)
        compact(nodes)
        bounds[hub] = (
            min(n.x - n.radius for n in nodes),
            max(n.x + n.radius for n in nodes),
            min(n.y - n.radius for n in nodes),
            max(n.y + n.radius for n in nodes),
        )
    widths = [x1 - x0 + 14 for x0, x1, _, _ in bounds.values()]
    width = max(right - left, max(widths), math.sqrt(sum(w * w for w in widths) * 0.8))
    rows = [[]]
    used = 0
    for hub, size in zip(detached, widths, strict=True):
        if used and used + size > width:
            rows.append([])
            used = 0
        rows[-1].append(hub)
        used += size
    top = bottom + 47
    for row in rows:
        row_width = sum(bounds[h][1] - bounds[h][0] + 14 for h in row) - 14
        x = middle - row_width / 2
        height = max(bounds[h][3] - bounds[h][2] for h in row)
        for hub in row:
            x0, x1, y0, y1 = bounds[hub]
            y = top + (height - (y1 - y0)) / 2
            translate(hub, x - x0, y - y0)
            x += x1 - x0 + 14
        top += height + 14
    return middle, bottom + 28


def place_unassociated(nodes, network, detached_label):
    """Tuck a compact block beneath the lower outline of the less occupied corner."""
    columns = math.ceil(math.sqrt(len(nodes)))
    rows = [nodes[i : i + columns] for i in range(0, len(nodes), columns)]
    gap = 18
    block_width = 108  # Include the caption.
    height = 0
    for row in rows:
        width = sum(2 * n.radius for n in row) + gap * (len(row) - 1)
        block_width = max(block_width, width)
        radius = max(n.radius for n in row)
        x = -width / 2
        for node in row:
            node.x, node.y = x + node.radius, height + radius
            x += 2 * node.radius + gap
        height += 2 * radius + gap

    left = min(n.x - n.radius for n in network)
    right = max(n.x + n.radius for n in network)
    bottom = max(n.y + n.radius for n in network)

    # Keep the block at the bottom even if a corner is entirely empty. When it
    # extends past the cloud, grow the square only by the clearance it needs.
    def top_at(x):
        top = bottom - height
        for n in network:
            dx = max(0, abs(n.x - x) - block_width / 2)
            radius = n.radius + gap
            if dx < radius:
                top = max(top, n.y + math.sqrt(radius**2 - dx**2))
        if detached_label:
            cx, cy = detached_label
            if abs(cx - x) < block_width / 2 + 97 + gap:
                top = max(top, cy + 9 + gap)
        return top

    inset = min(block_width, right - left) / 2
    top, x = min((top_at(x), x) for x in (left + inset, right - inset))
    for node in nodes:
        node.x += x
        node.y += top
    return x, top + height + 12


def layout_map(center, graph, primary):
    connected = {n: neighbours for n, neighbours in graph.items() if neighbours}
    isolated = [n for n in graph if not graph[n]]
    if not isolated:
        return layout(center, connected, primary), None

    # Try two starting orientations. Score the complete square, including the
    # corner and footer, so a narrower cloud only wins if the whole map shrinks.
    network = [center, *connected]
    nodes = [center, *graph]
    best_side = math.inf
    for angle in (0, math.pi / 12):
        for n in nodes:
            n.x = n.y = 0
        detached = layout(center, connected, primary, angle=angle)
        corner = place_unassociated(isolated, network, detached)
        left = min(n.x - n.radius for n in nodes)
        right = max(n.x + n.radius for n in nodes)
        top = min(n.y - n.radius for n in nodes)
        bottom = max(max(n.y + n.radius for n in nodes), corner[1] + 9)
        side = max(right - left, bottom - top + FOOTER_HEIGHT + 4)
        if side < best_side:
            best_side = side
            positions = [(n.x, n.y) for n in nodes]
            labels = detached, corner
    for n, position in zip(nodes, positions, strict=True):
        n.x, n.y = position
    return labels


def text_lines(lines, *, offset=0, leading=16):
    return "".join(
        f'<text y="{(i - (len(lines) - 1) / 2) * leading + offset + 4:g}">{escape(line)}</text>'
        for i, line in enumerate(lines)
    )


def link(node_id, url, name, content):
    return f'<a id="{node_id}" href="{escape(url)}" target="_top" aria-label="{escape(name)}">{content}</a>'


def bubble(node, kind, name, ink, fill, content, neighbours):
    return (
        f'<g class="{kind}" data-name="{escape(name)}" transform="translate({node.x:.2f} {node.y:.2f})">'
        f'<circle r="{node.radius:.2f}" fill="{fill}" stroke="{ink}"/>'
        f'<circle class="trace-ring {neighbours}" r="{node.radius - 6:.2f}" fill="none" aria-hidden="true"/>{content}</g>'
    )


def narrow_gap_path(start, end, obstacles):
    """Replace each obstructed part of a straight link with a short circular arc.

    Layout leaves a gap between discs, so each expanded outline stays clear of
    its neighbours. Detours never introduce a crossing through another bubble.
    """
    dx, dy = end.x - start.x, end.y - start.y
    length = math.hypot(dx, dy)
    ux, uy = dx / length, dy / length
    detours = []
    for other in obstacles:
        if other is start or other is end:
            continue
        x, y = other.x - start.x, other.y - start.y
        along = x * ux + y * uy
        across = y * ux - x * uy
        radius = other.radius + 5
        if 0 < along < length and abs(across) < radius:
            half = math.sqrt(radius**2 - across**2)
            detours.append((along - half, along + half, radius, int(across >= 0)))
    path = [f"M{start.x:.2f},{start.y:.2f}"]
    for enter, leave, radius, sweep in sorted(detours):
        path.append(f"L{start.x + ux * enter:.2f},{start.y + uy * enter:.2f}")
        path.append(
            f"A{radius:.2f},{radius:.2f} 0 0 {sweep} {start.x + ux * leave:.2f},{start.y + uy * leave:.2f}"
        )
    path.append(f"L{end.x:.2f},{end.y:.2f}")
    return " ".join(path)


def map_footer(view, revision, right, top):
    fetched = view.source_metadata.get("fetched_at") or "unknown"
    date_line = f"GLANCE data extracted: {fetched}."
    plain_credit = generator_credit(revision, lambda label, url: label)
    credit = generator_credit(
        revision, lambda label, url: f'<a href="{url}" target="_top">{label}</a>'
    )
    # Leave room for the entire monospace line, including on an empty map.
    width = math.ceil(len(f"{date_line} {plain_credit}") * 7.3) + 20
    footer = (
        f'<g class="caption map-source" transform="translate({right:.2f} {top:.2f})">'
        f'<rect x="{-width}" width="{width}" height="{FOOTER_HEIGHT}" rx="7"/>'
        f'<text x="-10" y="16">{escape(date_line)} {credit}</text></g>'
    )
    return footer, width


def render_analysis_map(view, *, revision=None):
    group = view.profile.group
    primary_names = [name for name, _ in view.controls["ongoing"]["subgroups"]]
    palette = {name: PALETTE[i % len(PALETTE)] for i, name in enumerate(primary_names)}
    names = sorted({name for row in view.ongoing for name in row.metadata["subgroups"]})
    hub_lines = {name: wrap(name, width=19) or [name] for name in names}
    hubs = {
        name: Bubble(
            max(120 if name in palette else 110, 1.2 * label_radius(hub_lines[name]))
        )
        for name in names
    }
    core_lines = wrap(group, width=10) or [group]
    # Keep the name and destination comfortably inside the main hub, including
    # when a longer group name wraps across multiple lines.
    core_radius = max(
        math.hypot(len(line) * 21, abs((i - (len(core_lines) - 1) / 2) * 44) + 27)
        for i, line in enumerate(core_lines)
    )
    caption_y = (len(core_lines) - 1) * 22 + 34
    center = Bubble(max(150, core_radius + 6, math.hypot(82, caption_y + 4) + 6))
    graph = {hub: [] for hub in hubs.values()}
    analyses = []
    for row in view.ongoing:
        lines = wrap(row.title, width=15) or [""]
        display_reference = row.reference.removeprefix("ANA-")
        node = Bubble(label_radius(lines, reference=display_reference))
        members = row.metadata["subgroups"]
        graph[node] = [hubs[name] for name in members]
        for hub in graph[node]:
            graph[hub].append(node)
        analyses.append((row, node, lines, display_reference))

    nodes = [center, *graph]
    detached_label, corner_label = layout_map(
        center, graph, [hubs[n] for n in primary_names]
    )
    ids = {node: f"bubble-{i}" for i, node in enumerate(nodes)}
    graph[center] = [hubs[name] for name in primary_names]
    for hub in graph[center]:
        graph[hub].append(center)
    neighbours = {n: " ".join(ids[other] for other in graph[n]) for n in nodes}
    router = GapRouter(nodes)
    bends = []
    core_heading = text_lines(core_lines, offset=-5, leading=44)
    core_caption = (
        f'<text class="core-caption" y="{caption_y}">All ongoing analyses</text>'
    )
    core = bubble(
        center,
        "core",
        group,
        "#72898d",
        "#183f49",
        core_heading + core_caption,
        neighbours[center],
    )
    # The visual starting point is also the first link in keyboard navigation.
    shapes = [link(ids[center], ONGOING, f"All ongoing {group} analyses", core)]
    edges = []
    gradients = []
    for name, hub in hubs.items():
        ink, tint, line_colour = palette.get(name, GREY)
        primary = name in palette
        symbol = bubble(
            hub,
            "primary" if primary else "external",
            name,
            ink,
            ink if primary else tint,
            text_lines(hub_lines[name], leading=21),
            neighbours[hub],
        )
        destinations = graph[hub]
        routes = router.routes(hub, destinations)
        for route in routes.values():
            bends.extend(route[1:-1])
        for node in destinations:
            path = (
                router.rounded_path(routes[node], hub, node)
                if node in routes
                else narrow_gap_path(hub, node, nodes)
            )
            branch = " branch" if node is center else ""
            edges.append(
                f'<path class="edge{branch} {ids[hub]} {ids[node]}" d="{path}" fill="none" stroke="{line_colour}"/>'
            )
        if primary:
            symbol = link(
                ids[hub],
                ONGOING + "?" + urlencode({"subgroup": name}),
                f"{name} ongoing analyses",
                symbol,
            )
        shapes.append(symbol)
    for i, (row, node, lines, display_reference) in enumerate(analyses):
        members = row.metadata["subgroups"]
        colours = [palette[name] for name in members if name in palette] or [GREY]
        ink, fill, _ = colours[0]
        if len(colours) > 1:
            stops = "".join(
                f'<stop offset="{j / (len(colours) - 1):.3f}" stop-color="{tint}"/>'
                for j, (_, tint, _) in enumerate(colours)
            )
            gradients.append(
                f'<linearGradient id="wash-{i}" x2="100%" y2="100%">{stops}</linearGradient>'
            )
            fill = f"url(#wash-{i})"
        title = f"{row.reference} — {row.title}"
        content = f"<title>{escape(title)}</title>" + text_lines(
            lines, offset=-8, leading=17
        )
        content += f'<text class="ref" y="{len(lines) * 8.5 + 11:g}">{escape(display_reference)}</text>'
        symbol = bubble(
            node, "analysis", row.reference, ink, fill, content, neighbours[node]
        )
        shapes.append(
            link(ids[node], ONGOING + "#" + anchor(group, row.reference), title, symbol)
        )
    left = min(n.x - n.radius for n in nodes) - 8
    right = max(n.x + n.radius for n in nodes) + 8
    top = min(n.y - n.radius for n in nodes) - 8
    bottom = max(n.y + n.radius for n in nodes) + 8
    for x, y in bends:
        left, right = min(left, x - 8), max(right, x + 8)
        top, bottom = min(top, y - 8), max(bottom, y + 8)
    for position, caption, half_width in (
        (detached_label, "Outside the main network", 97),
        (corner_label, "No subgroup", 54),
    ):
        if position is None:
            continue
        x, y = position
        shapes.append(
            f'<g class="caption" transform="translate({x:.2f} {y:.2f})"><rect x="{-half_width}" y="-16" width="{2 * half_width}" height="25" rx="12"/><text>{caption}</text></g>'
        )
        left, right = min(left, x - half_width - 8), max(right, x + half_width + 8)
        bottom = max(bottom, y + 17)
    footer, footer_width = map_footer(view, revision, right - 4, bottom)
    shapes.append(footer)
    left = min(left, right - footer_width - 8)
    bottom += FOOTER_HEIGHT + 4
    width = height = math.ceil(max(right - left, bottom - top))
    left, top = (left + right - width) / 2, (top + bottom - height) / 2
    trace_selectors = ",\n".join(
        f"svg:has(#{ids[node]}:is(:hover,:focus-visible)) .{ids[node]}"
        for node in [
            center,
            *(hubs[n] for n in primary_names),
            *(n for _, n, _, _ in analyses),
        ]
    )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="{left:.2f} {top:.2f} {width} {height}" role="group" aria-labelledby="map-title">
<title id="map-title">{escape(group)} ongoing analyses</title>
<desc>Start at {escape(group)} and follow the heavier lines to its subgroup hubs. The smaller bubbles are analyses. Hover or focus a linked bubble to highlight its connections and outline the bubbles they lead to. Select it to open its analysis card or list.</desc>
<style>
:root {{ color-scheme:light dark; }}
text {{ text-anchor:middle; font:12.625pt system-ui,sans-serif; fill:#193740; }}
circle {{ stroke-width:1.7; }}
.primary text,.core text {{ fill:white; font-weight:650; }}
.primary text,.external text {{ font-size:14.5pt; font-weight:650; }}
.core circle {{ stroke-width:4; }}
.core text {{ font:bold 34pt Georgia,serif; }}
.core .core-caption {{ font:12.25pt system-ui,sans-serif; fill:#dfebea; }}
.edge.branch {{ stroke-width:3.6; }}
.ref {{ font:10.75pt ui-monospace,monospace; }}
.edge {{ stroke-width:2.4; stroke-linecap:round; stroke-linejoin:round; }}
.trace-ring {{ opacity:0; stroke:#193740; pointer-events:none; }}
.primary .trace-ring,.core .trace-ring {{ stroke:white; }}
svg:has(a[id]:is(:hover,:focus-visible)) .edge {{ opacity:.15; }}
{trace_selectors} {{ opacity:1; stroke-width:3.6; }}
.caption rect {{ fill:#e9edeb; stroke:#82918f; }}
.caption text {{ font:12px system-ui,sans-serif; fill:#425856; }}
.map-source text {{ text-anchor:end; font:12px ui-monospace,monospace; }}
.map-source a {{ fill:#245869; text-decoration:underline; }}
a {{ cursor:pointer; text-decoration:none; }}
a:is(:hover,:focus-visible) circle:first-child {{ stroke:#17252c; stroke-width:4; }}
</style>
<defs>{"".join(gradients)}</defs>
{"".join(edges)}
{"".join(shapes)}
</svg>
"""
