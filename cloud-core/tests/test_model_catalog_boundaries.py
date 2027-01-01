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

    def test_provider_error_distinguishes_unverified_login_from_partial_catalog(self):
        for first_page in (True, False):
            with self.subTest(first_page=first_page):
                page = Mock(status_code=200, json=Mock(return_value={
                    "data": [{"id": "alpha"}], "next_cursor": "next",
                }))
                failure = Mock(status_code=503)
                client = Mock()
                client.get.side_effect = [failure] if first_page else [page, failure]

                catalog = fetch_cursor_model_catalog(client, "https://models.example", {})

                self.assertEqual(catalog["result"], "FAIL" if first_page else "PARTIAL")
                self.assertEqual(catalog["http_status"], 503)
                self.assertEqual(catalog["model_ids"], set() if first_page else {"alpha"})
                self.assertIs(catalog["complete"], False)
                failure.json.assert_not_called()

    def test_invalid_json_cannot_establish_model_compatibility(self):
        client = Mock()
        client.get.return_value = Mock(status_code=200, json=Mock(side_effect=ValueError("invalid JSON")))

        catalog = fetch_cursor_model_catalog(client, "https://models.example", {})

        self.assertEqual(catalog["result"], "PARTIAL")
        self.assertEqual(catalog["http_status"], 200)
        self.assertEqual(
            check_selected_models(catalog, ["model"]),
            ([{"model": "model", "status": "unverified"}], "unverified"),
        )

    def test_repeated_provider_cursor_is_not_requested_again(self):
        client = Mock()
        client.get.return_value = Mock(status_code=200, json=Mock(return_value={
            "data": [{"id": "alpha"}], "has_more": True, "last_id": "same",
        }))

        catalog = fetch_cursor_model_catalog(client, "https://models.example", {}, cursor_param="cursor")

        self.assertEqual(catalog["result"], "PARTIAL")
        self.assertIs(catalog["complete"], False)
        self.assertEqual(catalog["model_ids"], {"alpha"})
        self.assertEqual(client.get.call_args_list, [
            call("https://models.example", headers={}, params=None),
            call("https://models.example", headers={}, params={"cursor": "same"}),
        ])

    def test_terminal_page_and_normalized_aliases_determine_model_compatibility(self):
        client = Mock()
        client.get.return_value = Mock(status_code=200, json=Mock(return_value={
            "data": [{"id": " alpha ", "aliases": [" current ", 7, ""]}],
            "has_more": False,
            "last_id": "terminal-page-id",
        }))

        catalog = fetch_cursor_model_catalog(client, "https://models.example", {})

        self.assertEqual(catalog["result"], "PASS")
        self.assertEqual(catalog["model_ids"], {"alpha"})
        self.assertEqual(catalog["model_aliases"], {"current"})
        client.get.assert_called_once()
        self.assertEqual(check_selected_models(catalog, [" "]), ([], "no_models_selected"))
        self.assertEqual(
            check_selected_models(catalog, [" current ", "current"]),
            ([{"model": "current", "status": "listed"}], "verified"),
        )
        self.assertEqual(
            check_selected_models(catalog, ["alpha", "alpha-next"]),
            ([
                {"model": "alpha", "status": "listed"},
                {"model": "alpha-next", "status": "not_listed"},
            ], "mismatch"),
        )
