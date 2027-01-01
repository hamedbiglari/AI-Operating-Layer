from unittest import TestCase
from unittest.mock import Mock, call

from app.integrations.llm.catalog import (
    MAX_MODEL_CATALOG_PAGES,
    check_selected_models,
    fetch_cursor_model_catalog,
)


class TestModelCatalog(TestCase):
    def test_malformed_followup_preserves_models_and_aliases(self):
        for malformed in (
            {"models": []},
            {"data": [{"id": " "}]},
            {"data": [], "has_more": "true"},
        ):
            with self.subTest(payload=malformed):
                client = Mock()
                client.get.side_effect = [
                    Mock(status_code=200, json=Mock(return_value={
                        "data": [{"id": "alpha", "aliases": ["alpha-latest"]}],
                        "has_more": True,
                        "last_id": "first-page",
                    })),
                    Mock(status_code=200, json=Mock(return_value=malformed)),
                ]

                catalog = fetch_cursor_model_catalog(client, "https://models.example", {})

                self.assertEqual(catalog["result"], "PARTIAL")
                self.assertEqual(catalog["http_status"], 200)
                self.assertIs(catalog["complete"], False)
                self.assertEqual(catalog["model_ids"], {"alpha"})
                self.assertEqual(catalog["model_aliases"], {"alpha-latest"})
                self.assertEqual(client.get.call_args_list, [
                    call("https://models.example", headers={}, params=None),
                    call("https://models.example", headers={}, params={"after": "first-page"}),
                ])
                self.assertEqual(
                    check_selected_models(catalog, ["unseen", "alpha-latest"]),
                    ([
                        {"model": "alpha-latest", "status": "listed"},
                        {"model": "unseen", "status": "unverified"},
                    ], "partial"),
                )

    def test_page_limit_leaves_unseen_models_unverified(self):
        client = Mock()
        client.get.side_effect = [
            Mock(status_code=200, json=Mock(return_value={
                "data": [{"id": f"model-{page}"}],
                "next_cursor": f"cursor-{page}",
            }))
            for page in range(MAX_MODEL_CATALOG_PAGES)
        ]

        catalog = fetch_cursor_model_catalog(client, "https://models.example", {})

        self.assertEqual(client.get.call_count, MAX_MODEL_CATALOG_PAGES)
        self.assertEqual(catalog["result"], "PARTIAL")
        self.assertIs(catalog["complete"], False)
        self.assertEqual(catalog["model_ids"], {
            f"model-{page}" for page in range(MAX_MODEL_CATALOG_PAGES)
        })
        self.assertEqual(
            check_selected_models(catalog, ["unseen"]),
            ([{"model": "unseen", "status": "unverified"}], "unverified"),
        )

    def test_absent_model_is_mismatch_for_complete_catalog(self):
        catalog = {"model_ids": {"alpha"}, "complete": True}

        self.assertEqual(
            check_selected_models(catalog, ["alpha-v2"]),
            ([{"model": "alpha-v2", "status": "not_listed"}], "mismatch"),
        )
