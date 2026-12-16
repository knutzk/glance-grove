# SPDX-FileCopyrightText: 2024-2026 Knut Zoch
# SPDX-License-Identifier: GPL-3.0-only

"""Route SVG connections through the free space between analysis bubbles."""

import math
from heapq import heappop, heappush

STEP = 10
CLEARANCE = 18
TILE_SIZE = 128
MOVES = tuple(
    (x, y, math.hypot(x, y)) for x in (-1, 0, 1) for y in (-1, 0, 1) if x or y
)


class GapRouter:
    def __init__(self, bubbles):
        self.limits = (
            math.ceil((min(b.x - b.radius for b in bubbles) - CLEARANCE) / STEP),
            math.floor((max(b.x + b.radius for b in bubbles) + CLEARANCE) / STEP),
            math.ceil((min(b.y - b.radius for b in bubbles) - CLEARANCE) / STEP),
            math.floor((max(b.y + b.radius for b in bubbles) + CLEARANCE) / STEP),
        )
        self.cost = {}
        self.ports = {}
        self.tiles = {}
        for bubble in bubbles:
            self.mark_disc(bubble)

    def mark_disc(self, bubble):
        # Index the padded discs for exact line-of-sight checks.
        x, y, radius = bubble.x, bubble.y, bubble.radius
        for i in range(
            math.floor((x - radius - CLEARANCE) / TILE_SIZE),
            math.floor((x + radius + CLEARANCE) / TILE_SIZE) + 1,
        ):
            for j in range(
                math.floor((y - radius - CLEARANCE) / TILE_SIZE),
                math.floor((y + radius + CLEARANCE) / TILE_SIZE) + 1,
            ):
                self.tiles.setdefault((i, j), []).append(bubble)
        reach = radius + 2 * CLEARANCE
        # A diagonal grid step is the longest possible chord. Its midpoint
        # must stay at least four units outside the circle.
        blocked = math.hypot(radius + 4, STEP / math.sqrt(2)) - radius
        for i in range(
            math.ceil((x - reach) / STEP), math.floor((x + reach) / STEP) + 1
        ):
            for j in range(
                math.ceil((y - reach) / STEP), math.floor((y + reach) / STEP) + 1
            ):
                gap = math.hypot(i * STEP - x, j * STEP - y) - radius
                if gap < 2 * CLEARANCE:
                    cost = (
                        math.inf
                        if gap < blocked
                        else 1 + (1 - gap / (2 * CLEARANCE)) ** 2 * 1.3
                    )
                    self.cost[i, j] = max(cost, self.cost.get((i, j), 1))

    def clear(self, start, end, terminals, padding):
        x, y = start
        dx, dy = end[0] - x, end[1] - y
        length2 = dx * dx + dy * dy
        # Every tile crossed by the segment lies in this rectangle.
        obstacles = set()
        for i in range(
            math.floor(min(x, end[0]) / TILE_SIZE),
            math.floor(max(x, end[0]) / TILE_SIZE) + 1,
        ):
            for j in range(
                math.floor(min(y, end[1]) / TILE_SIZE),
                math.floor(max(y, end[1]) / TILE_SIZE) + 1,
            ):
                obstacles.update(self.tiles.get((i, j), ()))
        for b in obstacles:
            if b in terminals:
                continue
            t = min(1, max(0, ((b.x - x) * dx + (b.y - y) * dy) / (length2 or 1)))
            if (b.x - x - t * dx) ** 2 + (b.y - y - t * dy) ** 2 < (
                b.radius + padding
            ) ** 2:
                return False
        return True

    def exits(self, bubble):
        """Free grid cells close enough to join directly to a bubble."""
        if bubble in self.ports:
            return self.ports[bubble]
        ports = {}
        x, y = bubble.x, bubble.y
        reach = bubble.radius + 1.8 * STEP
        for i in range(
            math.ceil((x - reach) / STEP), math.floor((x + reach) / STEP) + 1
        ):
            for j in range(
                math.ceil((y - reach) / STEP), math.floor((y + reach) / STEP) + 1
            ):
                cell = i, j
                point = i * STEP, j * STEP
                distance = math.dist((x, y), point)
                if (
                    distance <= reach
                    and self.cost.get(cell, 1) < math.inf
                    and self.clear((x, y), point, (bubble,), 4)
                ):
                    ports[cell] = distance / STEP
        self.ports[bubble] = ports
        return ports

    def routes(self, hub, neighbours):
        """Search once from a hub for all destinations that need a bend."""
        start = hub.x, hub.y
        result = {}
        targets = {}
        for node in neighbours:
            end = node.x, node.y
            if self.clear(start, end, (hub, node), CLEARANCE):
                result[node] = [start, end]
            else:
                for cell in self.exits(node):
                    targets.setdefault(cell, []).append(node)
        if not targets:
            return result
        distances = self.exits(hub).copy()
        parent = {}
        queue = []
        for cell, dist in distances.items():
            heappush(queue, (dist, cell))
        remaining = {n for nodes in targets.values() for n in nodes}
        xmin, xmax, ymin, ymax = self.limits
        while queue and remaining:
            dist, cell = heappop(queue)
            if dist != distances[cell]:
                continue
            for node in targets.get(cell, ()):
                if node in remaining:
                    path = [(node.x, node.y)]
                    cur = cell
                    while True:
                        path.append((cur[0] * STEP, cur[1] * STEP))
                        if cur not in parent:
                            break
                        cur = parent[cur]
                    path.append(start)
                    route = self.simplify(path[::-1], hub, node)
                    result[node] = self.smooth_route(route, hub, node)
                    remaining.remove(node)
            for dx, dy, length in MOVES:
                nxt = cell[0] + dx, cell[1] + dy
                if xmin <= nxt[0] <= xmax and ymin <= nxt[1] <= ymax:
                    cost = (
                        dist
                        + length * (self.cost.get(cell, 1) + self.cost.get(nxt, 1)) / 2
                    )
                    if cost < distances.get(nxt, math.inf):
                        distances[nxt] = cost
                        parent[nxt] = cell
                        heappush(queue, (cost, nxt))
        return result

    def simplify(self, points, hub, node):
        result = [points[0]]
        i = 0
        while i < len(points) - 1:
            # Preserve wide lanes when possible. A narrow passage can still be
            # represented by a single straight segment between its two mouths.
            for padding in (CLEARANCE, 7):
                j = i + 1
                while j + 1 < len(points):
                    terminals = (
                        hub if i == 0 else None,
                        node if j + 1 == len(points) - 1 else None,
                    )
                    if not self.clear(points[i], points[j + 1], terminals, padding):
                        break
                    j += 1
                if j > i + 1:
                    break
            result.append(points[j])
            i = j
        return result

    def smooth_route(self, route, hub, node):
        """Smooth short changes in direction while preserving the route through the gaps."""
        if len(route) == 2:
            return route
        terminals = (hub, node)
        points = [route[0]]
        for a, b in zip(route, route[1:], strict=False):
            count = max(1, math.ceil(math.dist(a, b) / 25))
            points.extend(interpolate(a, b, k / count) for k in range(1, count + 1))

        # Give long legs and short grid steps comparable influence. Alternating
        # the direction of relaxation avoids favouring either end of the link.
        interior = range(1, len(points) - 1)
        for iteration in range(10):
            for i in interior if iteration % 2 == 0 else reversed(interior):
                a, b, c = points[i - 1 : i + 2]
                x, y = interpolate(b, interpolate(a, c, 0.5), 0.5)
                shift_x = shift_y = 0.0
                tile = math.floor(x / TILE_SIZE), math.floor(y / TILE_SIZE)
                for obstacle in self.tiles.get(tile, ()):
                    if obstacle in terminals:
                        continue
                    dx, dy = x - obstacle.x, y - obstacle.y
                    distance = math.hypot(dx, dy)
                    push = obstacle.radius + 13 - distance
                    if push > 0 and distance:
                        shift_x += dx * push / distance
                        shift_y += dy * push / distance
                candidate = x + shift_x, y + shift_y
                if self.clear(a, candidate, terminals, 4) and self.clear(
                    candidate, c, terminals, 4
                ):
                    points[i] = candidate
        return points

    def rounded_path(self, points, hub, node):
        """Join adjacent midpoints with tangent curves, tightening only near a disc."""
        path = [f"M{points[0][0]:.2f},{points[0][1]:.2f}"]
        previous = points[0]
        for a, b, c in zip(points, points[1:], points[2:], strict=False):
            fraction = 0.5
            while fraction >= 1 / 64:
                left, right = interpolate(b, a, fraction), interpolate(b, c, fraction)
                # This bounds the distance of the quadratic from its chord.
                # The tile index covers obstacle padding up to CLEARANCE.
                padding = (
                    3
                    + math.hypot(
                        left[0] - 2 * b[0] + right[0], left[1] - 2 * b[1] + right[1]
                    )
                    / 4
                )
                if padding <= CLEARANCE and self.clear(
                    left, right, (hub, node), padding
                ):
                    if math.dist(previous, left) > 0.005:
                        path.append(f"L{left[0]:.2f},{left[1]:.2f}")
                    path.append(f"Q{b[0]:.2f},{b[1]:.2f} {right[0]:.2f},{right[1]:.2f}")
                    previous = right
                    break
                fraction /= 2
            else:
                path.append(f"L{b[0]:.2f},{b[1]:.2f}")
                previous = b
        path.append(f"L{points[-1][0]:.2f},{points[-1][1]:.2f}")
        return " ".join(path)


def interpolate(a, b, t):
    return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
