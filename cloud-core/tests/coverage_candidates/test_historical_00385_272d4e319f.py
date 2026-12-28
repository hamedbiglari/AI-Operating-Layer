"""Regression tests for the CORS policy installed by app.main."""

from importlib.util import module_from_spec, spec_from_file_location

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.core import logging as app_logging
from app.core.config import settings


PRIMARY_ORIGIN = "https://dashboard.example"
SECONDARY_ORIGIN = "https://website.example"
UNLISTED_ORIGIN = "https://dashboard.example.invalid"


@pytest.fixture(autouse=True)
def _reset_signin_throttles():
    """Shadow the Redis-backed reset because these tests never touch sign-in."""


@pytest.fixture
def make_client(monkeypatch):
    def create_client(allowed_origins, *, allow_credentials=False):
        monkeypatch.setattr(settings, "CORS_ALLOWED_ORIGINS", allowed_origins)
        monkeypatch.setattr(settings, "CORS_ALLOW_CREDENTIALS", allow_credentials)
        # Avoid replacing the root logger's handlers during isolated bootstrap.
        monkeypatch.setattr(app_logging, "configure_logging", lambda: None)
        spec = spec_from_file_location("_cors_regression_main", main.__file__)
        assert spec is not None and spec.loader is not None
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        return TestClient(module.app)

    return create_client


@pytest.mark.parametrize("origin", [PRIMARY_ORIGIN, SECONDARY_ORIGIN])
@pytest.mark.parametrize("allow_credentials", [False, True])
def test_configured_origins_receive_cors_headers(make_client, origin, allow_credentials):
    origins = f"  {PRIMARY_ORIGIN}, , {SECONDARY_ORIGIN}  ,"
    with make_client(origins, allow_credentials=allow_credentials) as client:
        preflight = client.options(
            "/",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "PATCH",
                "Access-Control-Request-Headers": "Authorization, X-Request-ID",
            },
        )
        response = client.get(
            "/", headers={"Origin": origin, "X-Request-ID": "cors-regression"}
        )

    for result in (preflight, response):
        assert result.status_code == 200
        assert result.headers["access-control-allow-origin"] == origin
        if allow_credentials:
            assert result.headers["access-control-allow-credentials"] == "true"
        else:
            assert "access-control-allow-credentials" not in result.headers

    assert "PATCH" in preflight.headers["access-control-allow-methods"].split(", ")
    permitted_headers = {
        header.strip().lower()
        for header in preflight.headers["access-control-allow-headers"].split(",")
    }
    assert {"authorization", "x-request-id"} <= permitted_headers
    exposed_headers = {
        header.strip().lower()
        for header in response.headers["access-control-expose-headers"].split(",")
    }
    assert "x-request-id" in exposed_headers
    assert response.headers["x-request-id"] == "cors-regression"


def test_configured_cors_rejects_an_unlisted_origin(make_client):
    with make_client(PRIMARY_ORIGIN, allow_credentials=True) as client:
        response = client.options(
            "/",
            headers={
                "Origin": UNLISTED_ORIGIN,
                "Access-Control-Request-Method": "GET",
            },
        )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize("allowed_origins", ["", " \t "])
def test_blank_origin_configuration_does_not_enable_cors(make_client, allowed_origins):
    with make_client(allowed_origins) as client:
        response = client.get("/", headers={"Origin": PRIMARY_ORIGIN})

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
    assert "access-control-expose-headers" not in response.headers
