# SPDX-FileCopyrightText: 2024-2026 Knut Zoch
# SPDX-License-Identifier: GPL-3.0-only

"""Check built distributions using only the installed wheel and synthetic data.

Run after building and installing the wheel in a clean environment:
    python -I scripts/check_distribution.py
"""

import json
import subprocess
import sys
import tarfile
from importlib.metadata import distribution
from importlib.resources import files
from importlib.util import find_spec
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import grove
from grove.citations.store import default_store_path, load_store
from grove.provenance import (
    asset_provenance,
    generator_fingerprint,
    generator_revision,
    json_fingerprint,
)
from grove.registry import CuratedRegistry
from grove.registry.public_identifiers import (
    default_identifiers_path,
    load_identifiers,
)
from grove.views.curation import (
    default_curation_path,
    load_publication_policy,
)


def check_public_paths(paths, artifact):
    """Reject known private/local outputs; this cannot establish data provenance."""
    forbidden_parts = {
        "AGENTS.md",
        "analysis_lister",
        ".python-version",
        "cookies.json",
        ".cache",
        ".venv",
        "__pycache__",
        ".git",
        "debug",
        "pages",
        "obsidian_output",
        "site",
        "site-src",
        "site-demo",
        "analyses",
        "coverage-report",
        "public-api-report",
        "browser-report",
        ".html-download-in-progress",
    }
    forbidden_paths = {
        "grove/events.py",
        "grove/event_labels.py",
        "tests/test_events.py",
    }
    public_json = {
        "grove/registry/schemas/curated.schema.json",
        "examples/synthetic_registry.json",
        "json/doi_metadata.json",
        "json/pubnote_identifiers.json",
    }
    rejected = []
    for raw in paths:
        path = PurePosixPath(str(raw))
        name = path.as_posix()
        allowed_json = (
            name in public_json
            or (
                path.parent.as_posix() == "tests/fixtures/curated"
                and path.suffix == ".json"
            )
            or name.endswith(
                (
                    "/share/glance-grove/doi_metadata.json",
                    "/share/glance-grove/pubnote_identifiers.json",
                )
            )
        )
        if (
            forbidden_parts.intersection(path.parts)
            or name in forbidden_paths
            or name == "examples/demo/work"
            or name.startswith("examples/demo/work/")
            or any(part.startswith(".refresh-") for part in path.parts)
            or path.suffix.lower() in {".csv", ".log", ".html", ".htm", ".pyc"}
            or (path.suffix.lower() == ".json" and not allowed_json)
        ):
            rejected.append(name)
    if rejected:
        raise AssertionError(
            f"Forbidden private/local paths in {artifact}: {', '.join(sorted(rejected))}"
        )


def main():
    root = Path(__file__).resolve().parents[1]
    installed = Path(grove.__file__).resolve()
    if installed.is_relative_to(root):
        raise RuntimeError("Check must import the installed wheel, not the checkout")

    package = distribution("glance-grove")
    assert package.metadata["Name"] == "glance-grove"
    assert find_spec("analysis_lister") is None, "Old Python package must not ship"
    entry_points = {
        entry.name: entry.value
        for entry in package.entry_points
        if entry.group == "console_scripts"
    }
    assert entry_points == {"grove": "grove.cli:main"}
    assert not (Path(sys.executable).parent / "analysis-lister").exists()
    ruff_configs = [
        path
        for path in package.files or []
        if str(path).endswith("/share/glance-grove/ruff.toml")
    ]
    assert len(ruff_configs) == 1, "Wheel must install the Ruff configuration"
    assert (
        package.locate_file(ruff_configs[0]).read_bytes()
        == (root / "ruff.toml").read_bytes()
    )
    assert not any(
        str(path).startswith((".github/", "docs/", "examples/", "scripts/"))
        or str(path).endswith((".png", "zensical.toml"))
        for path in package.files
    ), "Documentation and screenshots belong in the source archive, not the wheel"
    wheels = list((root / "dist").glob("*.whl"))
    assert len(wheels) == 1, "Expected one wheel"
    # Inspect the archive, before pip adds legitimate __pycache__ entries.
    with ZipFile(wheels[0]) as wheel:
        check_public_paths(wheel.namelist(), "wheel")
    retired = (
        "grove/download.py",
        "grove/certs/",
        "grove/configs/",
        "grove/glance/",
        "grove/markdown/",
        "grove/lookup_dicts/",
        "grove/render.py",
        "grove/obsidian.py",
        "grove/lookup_review.py",
        "grove/lookup_validation.py",
        "grove/citation_store.py",
        "grove/doi_resolver.py",
        "grove/registry/doi.py",
        "grove/views/selection.py",
        "grove/views/semantics.py",
        "grove/views/markdown/cards.py",
        "grove/views/markdown/archive.py",
        "grove/views/markdown/filtering.py",
        "grove/views/markdown/publication_filtering.py",
    )
    assert not any(path.name.startswith("gal-") for path in package.files), (
        "Retired browser asset names must not ship in the wheel"
    )
    assert not any(str(path).startswith(retired) for path in package.files), (
        "Retired modules must not ship in the wheel"
    )
    assert "html" in package.metadata.get_all("Provides-Extra", [])
    browser_requirements = [
        item
        for item in package.requires or []
        if item.startswith(("selenium", "beautifulsoup4"))
    ]
    assert browser_requirements and all(
        "extra ==" in item for item in browser_requirements
    )
    from grove.downloaders.http import INTERMEDIATE_CA

    assert INTERMEDIATE_CA.is_file()
    assert (
        INTERMEDIATE_CA.read_bytes()
        == (root / "grove/downloaders/certs" / INTERMEDIATE_CA.name).read_bytes()
    )
    assert INTERMEDIATE_CA.with_name("README.md").is_file()
    assert package.metadata["License-Expression"] == "GPL-3.0-only"
    assert package.metadata["License-File"] == "LICENCE"
    licences = [
        path
        for path in package.files or []
        if str(path).endswith(".dist-info/licenses/LICENCE")
    ]
    assert len(licences) == 1, "Wheel must contain LICENCE"
    licence = (root / "LICENCE").read_bytes()
    assert package.locate_file(licences[0]).read_bytes() == licence
    revision = generator_revision()
    assert generator_fingerprint() == generator_fingerprint(root / "grove")
    assert revision != "unknown", "Installed wheel must retain its source Git commit"
    citation_path = default_store_path()
    bundled_citations_before = citation_path.read_bytes()
    assert not citation_path.is_relative_to(root), "Must load installed citation data"
    assert citation_path.read_bytes() == (root / "json/doi_metadata.json").read_bytes()
    assert load_store(citation_path), "Installed citation dictionary must not be empty"
    identifiers_path = default_identifiers_path()
    assert not identifiers_path.is_relative_to(root)
    assert (
        identifiers_path.read_bytes()
        == (root / "json/pubnote_identifiers.json").read_bytes()
    )
    assert load_identifiers(identifiers_path)
    policy_path = default_curation_path()
    assert not policy_path.is_relative_to(root), (
        "Must load installed publication policy"
    )
    assert policy_path.read_bytes() == (root / "publication-curation.toml").read_bytes()
    assert load_publication_policy(policy_path, "TOPQ") is not None

    schema_path = "grove/registry/schemas/curated.schema.json"
    assert (
        files("grove.registry").joinpath("schemas/curated.schema.json").read_bytes()
        == (root / schema_path).read_bytes()
    )
    for fixture in (root / "tests/fixtures/curated").glob("*.json"):
        if fixture.name.startswith("grove-"):
            CuratedRegistry.from_json(fixture)
        else:
            try:
                CuratedRegistry.from_json(fixture)
            except ValueError as error:
                assert "unsupported gal_" in str(error)
            else:
                raise AssertionError(f"Retired fixture was accepted: {fixture.name}")

    archives = list((root / "dist").glob("*.tar.gz"))
    assert len(archives) == 1, "Expected one source distribution"
    with tarfile.open(archives[0]) as archive:
        names = [name for name in archive.getnames() if name.endswith("/LICENCE")]
        assert len(names) == 1, "Source distribution must contain LICENCE"
        assert archive.extractfile(names[0]).read() == licence
        prefix = names[0].removesuffix("LICENCE")
        check_public_paths(
            (name.removeprefix(prefix) for name in archive.getnames()), "source archive"
        )
        assert not any(
            name.removeprefix(prefix).startswith(retired) for name in archive.getnames()
        ), "Retired modules must not ship in the source distribution"
        assert (
            archive.extractfile(prefix + "publication-curation.toml").read()
            == (root / "publication-curation.toml").read_bytes()
        )
        assert (
            archive.extractfile(prefix + "json/pubnote_identifiers.json").read()
            == (root / "json/pubnote_identifiers.json").read_bytes()
        )
        for contract_file in (
            schema_path,
            "ruff.toml",
            "docs/file-reference.md",
            "docs/contributing.md",
            "docs/images/command-flow.svg",
            ".github/release-notes/v0.1.0.txt",
            ".github/release-notes/v0.2.0.txt",
            ".github/release-notes/v0.3.0.txt",
            ".github/release-notes/v0.4.0.txt",
            ".github/release-notes/v0.5.0.txt",
            ".github/release-notes/v0.5.1.txt",
            ".github/release-notes/v0.5.2.txt",
            "examples/demo/zensical.toml",
            "examples/demo/index.md",
            "examples/demo/publication-curation.toml",
            "tests/fixtures/curated/grove-baseline.json",
            "tests/fixtures/curated/grove-milestones.json",
            "tests/fixtures/curated/grove-local-paper-timestamps.json",
            "tests/fixtures/curated/v2-baseline.json",
            "tests/fixtures/curated/v2-milestones.json",
        ):
            assert (
                archive.extractfile(prefix + contract_file).read()
                == (root / contract_file).read_bytes()
            )
        assert not any(
            name.removeprefix(prefix).startswith(
                ("examples/demo/work/", "examples/demo/.cache/")
            )
            for name in archive.getnames()
        ), "Generated demo output must not ship in the source distribution"
        sample = "examples/synthetic_registry.json"
        assert (
            archive.extractfile(prefix + sample).read() == (root / sample).read_bytes()
        )
        assert (
            archive.extractfile(prefix + "json/doi_metadata.json").read()
            == (root / "json/doi_metadata.json").read_bytes()
        )

    with TemporaryDirectory() as directory:
        work = Path(directory)
        commands = [
            ["--help"],
            ["download-api", "--help"],
            ["refresh", "--help"],
            ["download-html", "--help"],
            ["compare-snapshots", "--help"],
            [
                "compare-snapshots",
                str(root / "examples/synthetic_registry.json"),
                str(root / "examples/synthetic_registry.json"),
                "--output",
                str(work / "comparison.json"),
            ],
            ["render-group", "--help"],
            [
                "resolve-dois",
                "--doi",
                "10.1007/JHEP07(2099)999",
                "--method",
                "infer",
                "--doi-cache",
                str(work / "citations.json"),
            ],
            ["format-citations", "--doi-cache", str(work / "citations.json")],
        ]
        executable = Path(sys.executable).parent / "grove"
        for invocation in (
            [str(executable)],
            [sys.executable, "-m", "grove"],
        ):
            reported = subprocess.run(
                [*invocation, "--version"], cwd=work, capture_output=True, text=True
            )
            assert reported.returncode == 0, reported.stderr
            assert reported.stdout == f"grove {package.version}\n"
            assert not reported.stderr
        for command in (
            ["resolve-dois", "--doi", "10.1007/JHEP07(2099)999"],
            ["format-citations"],
        ):
            rejected = subprocess.run(
                [str(executable), *command], cwd=work, capture_output=True, text=True
            )
            assert rejected.returncode == 2
            assert "--doi-cache" in rejected.stderr
            assert not rejected.stdout
        assert not list(work.iterdir()), "Rejected writes must not create a local store"
        for command in commands:
            subprocess.run([str(executable), *command], cwd=work, check=True)
        comparison = json.loads((work / "comparison.json").read_text())
        assert all(not item["changed"] for item in comparison["resources"].values())
        for command in ("render", "export-obsidian", "validate-lookups"):
            rejected = subprocess.run(
                [str(executable), command], cwd=work, capture_output=True
            )
            assert rejected.returncode == 2, "Retired commands must be rejected"
        example_output = work / "example-pages"
        subprocess.run(
            [
                str(executable),
                "render-group",
                "--group",
                "DEMO",
                "--snapshot",
                str(root / "examples/synthetic_registry.json"),
                "--output-dir",
                str(example_output),
            ],
            cwd=work,
            check=True,
        )
        example_report = json.loads((example_output / "view-report.json").read_text())
        assert example_report["counts"]["ongoing_analyses"] == 4
        assert example_report["counts"]["archive_publications"] == 12
        api_input = work / "api.json"
        resources = ("analyses", "papers", "confnotes", "pubnotes")
        raw = {
            "schema": "glance-api-registry",
            "fetched_at": "2099-01-01T00:00:00+00:00",
            "source": {
                "selection": "all-accessible",
                "base_url": "https://example.test/api",
            },
            "counts": dict.fromkeys(resources, 1),
        }
        for resource, prefix in zip(
            resources, ("ANA-", "", "CONF-", "PUB-"), strict=True
        ):
            key = (
                "temporaryReferenceCode"
                if resource in {"confnotes", "pubnotes"}
                else "referenceCode"
            )
            raw[resource] = [
                {
                    key: prefix + "DEMO-2099-01",
                    "analysisTeam": [
                        {
                            "firstName": "Invented",
                            "lastName": "Editor",
                            "isContactEditor": True,
                        }
                    ],
                    "metadata": {"keywords": [{"name": "Synthetic"}]},
                }
            ]
        raw["papers"][0]["publicationPhase"] = {
            "finalJournalPublicationUrls": [
                {"url": "https://doi.org/10.1007/JHEP07(2099)999"}
            ],
        }
        raw["analyses"][0]["status"] = "Phase 0 Active"
        raw["analyses"][0]["groups"] = {
            "leadingGroup": {"name": "DEMO"},
            "leadingSubgroup": None,
            "otherGroups": [],
            "subgroups": [],
        }
        raw["analyses"][0]["phase0"] = {"startDate": "2099-01-01"}
        api_input.write_text(json.dumps(raw))
        curated_path = work / "curated.json"
        subprocess.run(
            [
                str(executable),
                "build-registry",
                "--api-snapshot",
                str(api_input),
                "--output",
                str(curated_path),
                "--doi-cache",
                str(work / "citations.json"),
            ],
            cwd=work,
            check=True,
        )
        reader = CuratedRegistry.from_json(curated_path)
        assert len(reader.records("papers")) == 1
        assert reader.get("analyses", "ANA-DEMO-2099-01") is not None
        curated = json.loads(curated_path.read_text())
        assert curated["schema"] == "glance-curated-registry"
        assert curated["analyses"][0]["grove_contactEditors"] == ["Invented Editor"]
        assert curated["analyses"][0]["metadata"]["grove_keywords"] == ["Synthetic"]
        assert "analysisTeam" not in curated["analyses"][0]
        assert (
            curated["papers"][0]["publicationPhase"]["grove_dois"][0]["citation"]
            == "JHEP 07 (2099) 999"
        )
        group_output = work / "group-pages"
        subprocess.run(
            [
                str(executable),
                "render-group",
                "--group",
                "DEMO",
                "--snapshot",
                str(curated_path),
                "--output-dir",
                str(group_output),
            ],
            cwd=work,
            check=True,
        )
        assert not (group_output / "index.md").exists()
        assert not (group_output / "publications.md").exists()
        assert (group_output / "assets/analysis-map.svg").is_file()
        assert (group_output / "ongoing.md").is_file()
        assert "grove-papers" in (group_output / "papers.md").read_text()
        assert (group_output / "confnotes.md").is_file()
        assert (group_output / "pubnotes.md").is_file()
        assert "data-grove-item" in (group_output / "ongoing.md").read_text()
        for name in (
            "grove-common.js",
            "grove-ongoing.js",
            "grove-common.css",
            "grove-ongoing.css",
            "grove-papers.js",
            "grove-papers.css",
            "grove-notes.js",
            "grove-notes.css",
        ):
            assert (group_output / "assets" / name).read_text() == asset_provenance(
                (root / "grove/views/assets" / name).read_text(),
                revision=revision,
            )
        report = json.loads((group_output / "view-report.json").read_text())
        assert report["counts"]["ongoing_analyses"] == 1
        assert report["generator"]["git_commit"] == revision
        assert report["generator"]["content_sha256"] == generator_fingerprint()
        assert report["profile_sha256"] == json_fingerprint(report["profile"])
        for page in group_output.glob("*.md"):
            assert "Generator Git commit: " + revision in page.read_text()
            assert (
                "Registry SHA-256: " + report["snapshot"]["sha256"] in page.read_text()
            )
        subprocess.run(
            [sys.executable, "-I", "-m", "grove", "--help"],
            cwd=work,
            check=True,
        )
        citation = json.loads((work / "citations.json").read_text())[
            "10.1007/jhep07(2099)999"
        ]
        assert citation["citation"] == "JHEP 07 (2099) 999"
        assert citation["source"] == "doi-pattern:jhep"
        assert "locked" not in citation

    assert citation_path.read_bytes() == bundled_citations_before
    print("Installed CLI, synthetic rendering and licences verified.")


if __name__ == "__main__":
    main()
