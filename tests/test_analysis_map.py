# SPDX-FileCopyrightText: 2024-2026 Knut Zoch
# SPDX-License-Identifier: GPL-3.0-only

"""The SVG and ongoing cards share one registry selection and link contract."""

import math
import unittest
from xml.etree import ElementTree

from bs4 import BeautifulSoup
from view_fixtures import analysis, snapshot

from grove.registry import CuratedRegistry
from grove.views.analysis_map import Bubble, place_unassociated, render_analysis_map
from grove.views.map_routing import GapRouter
from grove.views.prepare import prepare_group
from grove.views.profiles import GroupProfile


def record(number, subgroups, **kwargs):
    row = analysis(number, **kwargs)
    row["grove_groups"].update(leadingSubgroup=None, subgroups=subgroups)
    return row


def bounds(node):
    x, y = map(
        float, node["transform"].removeprefix("translate(").removesuffix(")").split()
    )
    return x, y, float(node.circle["r"])


class AnalysisMapTests(unittest.TestCase):
    def test_unassociated_analyses_fill_the_open_lower_corner(self):
        for occupied_side in (-1, 1):
            with self.subTest(occupied_side=occupied_side):
                network = [
                    Bubble(100, -200, 0),
                    Bubble(100, 200, 0),
                    Bubble(100, 200 * occupied_side, 250),
                ]
                isolated = [Bubble(45), Bubble(55)]
                x, y = place_unassociated(isolated, network, None)
                self.assertLess(x * occupied_side, 0)
                for n in isolated:
                    self.assertLess(n.y + n.radius, y)
                    self.assertLess(n.y, 350)  # Uses space alongside the network.
                    self.assertLessEqual(abs(n.x) + n.radius, 300)
                    for hub in network:
                        self.assertGreater(
                            math.hypot(n.x - hub.x, n.y - hub.y),
                            n.radius + hub.radius + 12,
                        )

    def test_uneven_clusters_pack_tightly_and_leave_room_for_edge_detours(self):
        groups = (
            [["DEMO-A"]] * 12
            + [["DEMO-B"]] * 4
            + [["DEMO-C", "EXT"]] * 2
            + [[], ["EXT-SOLO"]]
        )
        rows = [record(i, names) for i, names in enumerate(groups, start=1)]
        view = prepare_group(CuratedRegistry(snapshot(*rows)), GroupProfile("DEMO"))
        svg = BeautifulSoup(render_analysis_map(view), "html.parser")
        circles = [
            bounds(n) for n in svg.select(".analysis, .primary, .external, .core")
        ]
        area = int(svg.svg["width"]) * int(svg.svg["height"])
        self.assertGreater(sum(math.pi * r**2 for _, _, r in circles) / area, 0.40)
        for i, (x, y, r) in enumerate(circles):
            for xx, yy, rr in circles[:i]:
                # Two facing detours each use five units plus half a stroke.
                self.assertGreater(math.hypot(x - xx, y - yy) - r - rr, 12.4)

    def test_obstructed_connection_uses_a_clear_lane_and_direct_connection_stays_straight(
        self,
    ):
        hub = Bubble(48, -160, 0)
        far = Bubble(48, 160, 0)
        near = Bubble(35, -160, 155)
        obstacle = Bubble(45)
        router = GapRouter([hub, far, near, obstacle])
        routes = router.routes(hub, [far, near])
        self.assertEqual(routes[near], [(hub.x, hub.y), (near.x, near.y)])
        route = routes[far]
        self.assertGreater(len(route), 2)
        for start, end in zip(route, route[1:], strict=False):
            self.assertTrue(router.clear(start, end, (hub, far), 4))

    def test_smoothing_removes_grid_jogs_without_cutting_across_a_bubble(self):
        hub, node = Bubble(25, -150, 0), Bubble(25, 150, 0)
        obstacle = Bubble(40)
        router = GapRouter([hub, node, obstacle])
        route = [
            (-150, 0),
            (-60, 60),
            (-36, 60),
            (-23, 73),
            (0, 60),
            (55, 60),
            (150, 0),
        ]
        points = router.smooth_route(route, hub, node)
        self.assertEqual((points[0], points[-1]), (route[0], route[-1]))
        # The two abrupt direction changes in the middle of the lane should
        # become gentle turns without moving the curve into the obstacle.
        for a, b, c in zip(points, points[1:], points[2:], strict=False):
            incoming = math.atan2(b[1] - a[1], b[0] - a[0])
            outgoing = math.atan2(c[1] - b[1], c[0] - b[0])
            self.assertLess(
                abs(math.remainder(outgoing - incoming, math.tau)), math.radians(15)
            )
        for a, b in zip(points, points[1:], strict=False):
            self.assertTrue(router.clear(a, b, (hub, node), 4))
        self.assertIn("Q", router.rounded_path(points, hub, node))

    def test_footer_handles_unknown_timestamp_and_modified_or_unknown_revision(self):
        data = snapshot(record(1, []))
        data["fetched_at"] = None
        view = prepare_group(CuratedRegistry(data), GroupProfile("DEMO"))
        sha = "a1b2" * 10
        for revision in (sha + "-dirty", "unknown"):
            with self.subTest(revision=revision):
                svg = ElementTree.fromstring(
                    render_analysis_map(view, revision=revision)
                )
                footer = svg.find(".//{*}g[@class='caption map-source']")
                (credit,) = footer.findall("{*}text")
                expected = "GLANCE data extracted: unknown. Generated with GROVE"
                if revision.endswith("-dirty"):
                    expected += f", commit {sha[:12]} (modified checkout)"
                self.assertEqual("".join(credit.itertext()), expected + ".")
                self.assertEqual(
                    len(credit.findall("{*}a")), 2 if revision.endswith("-dirty") else 1
                )

    def test_zero_one_and_many_primary_hubs(self):
        for names in ([], ["DEMO-ONE"], [f"DEMO-{i}" for i in range(12)]):
            with self.subTest(names=names):
                view = prepare_group(
                    CuratedRegistry(snapshot(record(1, names))), GroupProfile("DEMO")
                )
                svg = BeautifulSoup(render_analysis_map(view), "html.parser")
                self.assertEqual(len(svg.select(".primary")), len(names))
                self.assertEqual(len(svg.select(".analysis")), 1)
        empty = prepare_group(
            CuratedRegistry(snapshot(record(1, [], status="Closed"))),
            GroupProfile("DEMO"),
        )
        svg = BeautifulSoup(render_analysis_map(empty), "html.parser")
        self.assertIsNotNone(svg.select_one(".core"))
        self.assertFalse(svg.select(".analysis, .primary, .external"))
