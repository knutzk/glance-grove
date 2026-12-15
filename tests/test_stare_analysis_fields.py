# SPDX-FileCopyrightText: 2026 Knut Zoch
# SPDX-License-Identifier: GPL-3.0-only

"""Check compatibility with analysis fields returned by the GLANCE API."""

import unittest

from stare.models.search import AnalysisSearchResult


class StareAnalysisFieldsTest(unittest.TestCase):
    def test_search_result_preserves_cloned_from(self):
        for source in (None, {"referenceCode": "ANA-DEMO-2099-01"}):
            with self.subTest(source=source):
                analysis = {
                    "referenceCode": "ANA-DEMO-2099-02",
                    "status": "Created",
                    "clonedFrom": source,
                }
                page = AnalysisSearchResult.model_validate(
                    {"numberOfResults": 1, "results": [analysis]}
                )
                record = page.results[0].model_dump(mode="json", by_alias=True)
                self.assertEqual(record["clonedFrom"], source)
