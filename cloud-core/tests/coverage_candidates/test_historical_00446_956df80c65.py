import json

import pytest

from app.api.v1 import clients


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("", []),
        ("   ", []),
        ('{"platform": "windows", "status": "AVAILABLE"}', []),
        ("null", []),
        ('[null, 1, "windows"]', []),
        (
            '[{"platform":"windows","status":"AVAILABLE",'
            '"version":"1.2.3","url":"https://downloads.example.test/app.exe"}]',
            [{
                "platform": "windows",
                "status": "AVAILABLE",
                "version": "1.2.3",
                "url": "https://downloads.example.test/app.exe",
            }],
        ),
        (
            '[{"platform":"ios","status":"COMING_SOON"}]',
            [{"platform": "ios", "status": "COMING_SOON", "version": None, "url": None}],
        ),
    ],
)
def test_releases_parses_only_list_of_release_objects(monkeypatch, raw, expected):
    monkeypatch.setattr(clients.settings, "CLIENT_RELEASES_JSON", raw)

    assert clients.releases() == expected


def test_releases_drops_unknown_platform_or_status_and_unavailable_url(monkeypatch):
    monkeypatch.setattr(
        clients.settings,
        "CLIENT_RELEASES_JSON",
        json.dumps([
            {"platform": "linux", "status": "AVAILABLE", "url": "https://dl.example.test/app"},
            {"platform": "windows", "status": "PUBLISHED", "url": "https://dl.example.test/app"},
            {"platform": "windows", "status": "AVAILABLE", "url": ""},
            {"platform": "ios", "status": "COMING_SOON", "url": "javascript:alert(1)"},
        ]),
    )

    assert clients.releases() == [{
        "platform": "ios", "status": "COMING_SOON", "version": None, "url": None,
    }]


@pytest.mark.parametrize("missing_or_invalid_url", [None, "", " javascript:alert(1) "])
def test_releases_omits_available_release_without_safe_url(monkeypatch, missing_or_invalid_url):
    item = {"platform": "macos", "status": "AVAILABLE", "version": "2.0"}
    if missing_or_invalid_url is not None:
        item["url"] = missing_or_invalid_url
    monkeypatch.setattr(clients.settings, "CLIENT_RELEASES_JSON", json.dumps([item]))

    assert clients.releases() == []
