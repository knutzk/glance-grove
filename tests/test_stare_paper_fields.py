# SPDX-FileCopyrightText: 2026 Knut Zoch
# SPDX-License-Identifier: GPL-3.0-only

"""Check compatibility with paper fields returned by the GLANCE API."""

import unittest

from stare.models.paper import PaperPhase1, PaperPhase2


class StarePaperFieldsTest(unittest.TestCase):
    def test_draft_cds_urls_are_preserved(self):
        for model, field in (
            (PaperPhase1, "draft1CdsUrl"),
            (PaperPhase2, "draft2CdsUrl"),
        ):
            with self.subTest(field=field):
                value = "https://example.org/synthetic-draft"
                parsed = model.model_validate({field: value})
                self.assertEqual(
                    parsed.model_dump(mode="json", by_alias=True)[field], value
                )
                parsed_null = model.model_validate({field: None})
                self.assertIsNone(
                    parsed_null.model_dump(mode="json", by_alias=True)[field]
                )
