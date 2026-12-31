import pytest


@pytest.fixture(scope="module")
def profile_update():
    with pytest.MonkeyPatch.context() as environment:
        from app.api.v1.preferences import ProfileUpdate

    return ProfileUpdate


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("", None),
        (" \t\r\n\u00a0", None),
        ("Researcher", "Researcher"),
        ("\tAda  Lovelace\n", "Ada  Lovelace"),
        ("\u00a0IR\u00a0", "IR"),
        (" 0 ", "0"),
    ],
)
def test_normalize_strips_outer_whitespace_and_collapses_blank_values(
    profile_update, value, expected
):
    assert profile_update._normalize(value) == expected


@pytest.mark.parametrize("value", [None, "", " \t\r\n\u00a0"])
def test_website_treats_missing_or_blank_values_as_none(profile_update, value):
    assert profile_update._website(value) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://example.org/profile", "https://example.org/profile"),
        ("\tHTTP://Example.org:7?tab=about\n", "HTTP://Example.org:7?tab=about"),
        (
            " https://example.org:65535/profile?tab=about#bio ",
            "https://example.org:65535/profile?tab=about#bio",
        ),
        ("https://example.org#bio", "https://example.org#bio"),
    ],
)
def test_website_returns_trimmed_http_url_without_rewriting_it(
    profile_update, value, expected
):
    assert profile_update._website(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        " javascript:alert(1) ",
        "ftp://example.org/profile",
        "example.org/profile",
        "https://localhost/profile",
        "https://example.org:123456/profile",
        "https://example.org:/profile",
        "https://user@example.org/profile",
        "https://example.org/about me",
    ],
)
def test_website_rejects_urls_outside_the_accepted_format(profile_update, value):
    with pytest.raises(ValueError) as error:
        profile_update._website(value)

    assert str(error.value) == "Enter a website starting with https:// or http://."
