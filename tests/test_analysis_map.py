# SPDX-FileCopyrightText: 2024-2026 Knut Zoch
# SPDX-License-Identifier: GPL-3.0-only

"""The SVG and ongoing cards share one registry selection and link contract."""

import json
import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

from bs4 import BeautifulSoup
from view_fixtures import analysis, snapshot

from grove import cli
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
    def test_command_maps_every_card_and_preserves_real_connections(self):
        primary = ["DEMO-Old & retired", "DEMO-New"]
        records = [
            record(1, [*primary, "EXT-Bridge"]),
            record(2, ["EXT-Bridge"], group="OTHER", additional=["DEMO"]),
            record(3, ["EXT-Detached, with comma"]),
            record(4, []),
            record(5, [], status="Closed"),
        ]
        records[3]["referenceCode"] = "DEMO-2099-04"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.json"
            source.write_text(json.dumps(snapshot(*records)))
            output = root / "pages"
            args = [
                "render-group",
                "--group",
                "DEMO",
                "--snapshot",
                str(source),
                "--output-dir",
                str(output),
                "--quiet",
            ]
            asset = output / "assets/analysis-map.svg"
            cli.main(args)
            original = asset.read_bytes()
            mtime = asset.stat().st_mtime_ns
            cli.main(args)
            self.assertEqual(asset.stat().st_mtime_ns, mtime)
            ElementTree.fromstring(original)
            markdown = (output / "ongoing.md").read_text()
            self.assertIn("[View the analysis map](assets/analysis-map.svg)", markdown)
            page = BeautifulSoup(markdown, "html.parser")
            svg = BeautifulSoup(original, "html.parser")
            self.assertEqual(svg.svg["width"], svg.svg["height"])
            footer = svg.select_one(".map-source")
            fetched = page.select_one(".grove-snapshot-date").get_text()
            self.assertTrue(
                footer.select_one("text")
                .get_text()
                .startswith(f"GLANCE data extracted: {fetched}. Generated with GROVE")
            )
            revision = json.loads((output / "view-report.json").read_text())[
                "generator"
            ]["git_commit"]
            repository = "https://github.com/knutzk/glance-grove"
            self.assertEqual(footer.a["href"], repository)
            if revision != "unknown":
                sha = revision.removesuffix("-dirty")
                commit = footer.select("a")[1]
                self.assertEqual(
                    (commit.get_text(), commit["href"]),
                    (sha[:12], f"{repository}/commit/{sha}"),
                )
            cards = {
                json.loads(c["data-grove-metadata"])["reference"]: c
                for c in page.select("article[data-grove-item]")
            }
            nodes = {n["data-name"]: n for n in svg.select(".analysis")}
            self.assertEqual(set(nodes), set(cards))
            self.assertEqual(len(nodes), 4)
            for reference, node in nodes.items():
                self.assertEqual(
                    node.parent["href"], "../ongoing/#" + cards[reference]["id"]
                )
                self.assertEqual(
                    node.select_one(".ref").get_text(), reference.removeprefix("ANA-")
                )
                self.assertIn(reference, node.parent["aria-label"])
                self.assertIn(records[0]["shortTitle"], node.title.get_text())
            self.assertCountEqual(
                [n["data-name"] for n in svg.select(".primary")], primary
            )
            for n in svg.select(".primary"):
                self.assertEqual(
                    parse_qs(urlsplit(n.parent["href"]).query),
                    {"subgroup": [n["data-name"]]},
                )
            core = svg.select_one(".core")
            self.assertIs(svg.select_one("a"), core.parent)
            self.assertEqual(core.parent["href"], "../ongoing/")
            self.assertEqual(
                core.select_one(".core-caption").get_text(), "All ongoing analyses"
            )
            hubs = svg.select(".primary, .external")
            self.assertGreater(bounds(core)[2], max(bounds(h)[2] for h in hubs))
            self.assertGreater(
                min(bounds(h)[2] for h in hubs),
                max(bounds(n)[2] for n in nodes.values()),
            )
            self.assertEqual(len(svg.select(".branch")), len(primary))
            self.assertTrue(
                all(
                    core.parent["id"] in edge["class"] for edge in svg.select(".branch")
                )
            )
            self.assertFalse(svg.select("a .external"))
            self.assertEqual(len(svg.select(".edge")), 7)
            for ref, node in nodes.items():
                memberships = json.loads(cards[ref]["data-grove-metadata"])["subgroups"]
                incident = svg.select(".edge." + node.parent["id"])
                self.assertEqual(len(incident), len(memberships))
                highlighted = svg.select(".trace-ring." + node.parent["id"])
                self.assertCountEqual(
                    [ring.parent["data-name"] for ring in highlighted], memberships
                )
                for hub in svg.select(".primary"):
                    self.assertEqual(
                        hub.parent["id"] in node.select_one(".trace-ring")["class"],
                        hub["data-name"] in memberships,
                    )
                for name in set(memberships) & set(primary):
                    hub = next(
                        h for h in svg.select(".primary") if h["data-name"] == name
                    )
                    self.assertTrue(
                        any(hub.parent["id"] in e["class"] for e in incident)
                    )
            self.assertCountEqual(
                [n.get_text() for n in svg.select("g.caption:not(.map-source) text")],
                ["No subgroup", "Outside the main network"],
            )
            upper = [bounds(n) for n in svg.select("g.core, g.primary")]
            lower = []
            for n in svg.select(".external, .analysis"):
                dest = (
                    lower
                    if n["data-name"]
                    in {
                        records[2]["referenceCode"],
                        "EXT-Detached, with comma",
                    }
                    else upper
                )
                if n["data-name"] != records[3]["referenceCode"]:
                    dest.append(bounds(n))
            self.assertLess(
                max(y + r for _, y, r in upper), min(y - r for _, y, r in lower)
            )
            all_nodes = upper + lower + [bounds(nodes[records[3]["referenceCode"]])]
            for i, (x, y, r) in enumerate(all_nodes):
                for xx, yy, rr in all_nodes[:i]:
                    self.assertGreater(math.hypot(x - xx, y - yy), r + rr)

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
