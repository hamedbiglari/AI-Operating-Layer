import base64
import hashlib
from unittest.mock import Mock

import pytest

from app.core.config import settings
from app.services import support_channel_service as channels


@pytest.fixture
def transport(monkeypatch):
    metadata = Mock()
    download = Mock(return_value=(b"fixture media", "application/octet-stream"))
    monkeypatch.setattr(
        channels,
        "_secret",
        lambda name: "fixture-secret" if name == "WHATSAPP_ACCESS_TOKEN" else "phone / id",
    )
    monkeypatch.setattr(channels, "_provider_get_json", metadata)
    monkeypatch.setattr(channels, "_download_provider_bytes", download)
    monkeypatch.setattr(settings, "WHATSAPP_GRAPH_API_VERSION", "v27.0")
    return metadata, download


def test_unsupported_or_incomplete_message_returns_none_without_provider_calls(transport):
    metadata, download = transport
    assert channels.download_whatsapp_media({"type": "sticker", "sticker": {"id": "x"}}) is None
    assert channels.download_whatsapp_media({"type": "image", "image": {}}) is None
    metadata.assert_not_called()
    download.assert_not_called()


@pytest.mark.parametrize("version", ["v27", "27.0", "v27.0/path", "v27.0.1", "   "])
def test_invalid_graph_version_is_blocked_before_provider_calls(transport, version, monkeypatch):
    metadata, download = transport
    monkeypatch.setattr(settings, "WHATSAPP_GRAPH_API_VERSION", version)
    with pytest.raises(channels.ChannelDeliveryError, match="Graph API version is invalid") as exc:
        channels.download_whatsapp_media({"type": "image", "image": {"id": "media"}})
    assert exc.value.blocked
    metadata.assert_not_called()
    download.assert_not_called()


def test_empty_graph_version_falls_back_to_default(transport, monkeypatch):
    metadata, download = transport
    metadata.return_value = {"url": "https://media.example/file", "mime_type": "text/plain"}
    monkeypatch.setattr(settings, "WHATSAPP_GRAPH_API_VERSION", "")
    result = channels.download_whatsapp_media({"type": "image", "image": {"id": "media"}})
    assert "/v27.0/media" in metadata.call_args.args[0]
    assert result["data"] == b"fixture media"
    assert result["content_type"] == "text/plain"


@pytest.mark.parametrize("missing", ["WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_ACCESS_TOKEN"])
def test_missing_credentials_block_download(transport, monkeypatch, missing):
    metadata, download = transport
    monkeypatch.setattr(channels, "_secret", lambda name: "" if name == missing else "configured")
    with pytest.raises(channels.ChannelDeliveryError, match="not configured") as exc:
        channels.download_whatsapp_media({"type": "document", "document": {"id": "media"}})
    assert exc.value.blocked
    metadata.assert_not_called()
    download.assert_not_called()


def test_metadata_request_quotes_media_id_and_uses_authorization(transport):
    metadata, download = transport
    metadata.return_value = {"url": "https://media.example/file", "mime_type": "text/plain"}
    result = channels.download_whatsapp_media({"type": "document", "document": {"id": "a/b ?"}})
    request_url, = metadata.call_args.args
    assert "/v27.0/a%2Fb%20%3F" in request_url
    assert "phone_number_id=phone+%2F+id" in request_url
    expected_headers = {"Authorization": "Bearer fixture-secret"}
    assert metadata.call_args.kwargs == {"channel": "whatsapp", "headers": expected_headers}
    assert download.call_args.args[0] == "https://media.example/file"
    assert download.call_args.kwargs == {"channel": "whatsapp", "headers": expected_headers}
    assert result == {"data": b"fixture media", "filename": "b ?", "content_type": "text/plain"}


@pytest.mark.parametrize("url", [None, 42, {"href": "https://media.example/file"}])
def test_metadata_without_string_media_url_is_blocked(transport, url):
    metadata, download = transport
    metadata.return_value = {"url": url}
    with pytest.raises(channels.ChannelDeliveryError, match="did not provide the requested file URL") as exc:
        channels.download_whatsapp_media({"type": "image", "image": {"id": "media"}})
    assert exc.value.blocked
    download.assert_not_called()


@pytest.mark.parametrize("size", ["bad", 0, -1, channels.MAX_SUPPORT_ATTACHMENT_BYTES + 1])
def test_invalid_reported_size_blocks_before_binary_download(transport, size):
    metadata, download = transport
    metadata.return_value = {"url": "https://media.example/file", "file_size": size}
    with pytest.raises(channels.ChannelDeliveryError) as exc:
        channels.download_whatsapp_media({"type": "document", "document": {"id": "media"}})
    assert exc.value.blocked
    download.assert_not_called()


def test_download_allows_exact_max_reported_size_boundary(transport):
    metadata, download = transport
    metadata.return_value = {
        "url": "https://media.example/file",
        "file_size": channels.MAX_SUPPORT_ATTACHMENT_BYTES,
        "mime_type": "text/plain",
    }
    download.return_value = (b"1234", "application/octet-stream")
    result = channels.download_whatsapp_media({"type": "document", "document": {"id": "media"}})
    assert result["data"] == b"1234"
    assert result["content_type"] == "text/plain"


def test_non_404_download_error_is_propagated_without_refresh(transport):
    metadata, download = transport
    metadata.return_value = {"url": "https://media.example/file"}
    download.side_effect = channels.ChannelDeliveryError("provider unavailable")
    with pytest.raises(channels.ChannelDeliveryError, match="provider unavailable"):
        channels.download_whatsapp_media({"type": "image", "image": {"id": "media"}})
    metadata.assert_called_once()
    download.assert_called_once()


def test_404_refresh_without_a_string_url_is_blocked(transport):
    metadata, download = transport
    metadata.side_effect = [{"url": "https://media.example/expired"}, {"url": None}]
    download.side_effect = channels.ChannelDeliveryError("download failed (HTTP 404)")
    with pytest.raises(channels.ChannelDeliveryError, match="did not provide a refreshed media URL") as exc:
        channels.download_whatsapp_media({"type": "audio", "audio": {"id": "media"}})
    assert exc.value.blocked
    assert metadata.call_count == 2
    download.assert_called_once()


def test_404_refresh_validates_refreshed_size_before_second_download(transport):
    metadata, download = transport
    metadata.side_effect = [
        {"url": "https://media.example/expired"},
        {"url": "https://media.example/fresh", "file_size": channels.MAX_SUPPORT_ATTACHMENT_BYTES + 1},
    ]
    download.side_effect = channels.ChannelDeliveryError("download failed (HTTP 404)")
    with pytest.raises(channels.ChannelDeliveryError) as exc:
        channels.download_whatsapp_media({"type": "video", "video": {"id": "media"}})
    assert exc.value.blocked
    assert metadata.call_count == 2
    download.assert_called_once()


def test_404_refresh_retries_with_refreshed_url_and_metadata(transport):
    metadata, download = transport
    payload = b"fresh"
    metadata.side_effect = [
        {"url": "https://media.example/expired", "mime_type": "text/plain"},
        {"url": "https://media.example/fresh", "mime_type": "text/plain", "filename": "fresh.txt"},
    ]
    download.side_effect = [
        channels.ChannelDeliveryError("download failed (HTTP 404)"),
        (payload, "application/octet-stream"),
    ]
    result = channels.download_whatsapp_media({"type": "document", "document": {"id": "media"}})
    assert metadata.call_count == 2
    assert download.call_count == 2
    assert download.call_args_list[1].args[0] == "https://media.example/fresh"
    assert result == {"data": payload, "filename": "fresh.txt", "content_type": "text/plain"}


def test_valid_sha256_base64_and_response_content_type_are_returned(transport):
    metadata, download = transport
    payload = b"fixture media"
    digest = base64.b64encode(hashlib.sha256(payload).digest()).decode("ascii")
    metadata.return_value = {"url": "https://media.example/file", "sha256": digest}
    download.return_value = (payload, "text/plain; charset=utf-8")
    result = channels.download_whatsapp_media({"type": "document", "document": {"id": "media"}})
    assert result == {
        "data": payload,
        "filename": "whatsapp-document-media",
        "content_type": "text/plain",
    }


@pytest.mark.parametrize(
    "reference_hash,metadata_hash",
    [
        (hashlib.sha256(b"different").hexdigest(), hashlib.sha256(b"fixture media").hexdigest()),
        ("", hashlib.sha256(b"different").hexdigest()),
    ],
)
def test_reference_digest_precedes_metadata_digest_and_mismatch_is_blocked(
    transport, reference_hash, metadata_hash
):
    metadata, download = transport
    metadata.return_value = {"url": "https://media.example/file", "sha256": metadata_hash}
    with pytest.raises(channels.ChannelDeliveryError, match="integrity verification failed") as exc:
        channels.download_whatsapp_media(
            {"type": "image", "image": {"id": "media", "sha256": reference_hash}}
        )
    assert exc.value.blocked
    download.assert_called_once()


def test_matching_reference_digest_takes_precedence_over_metadata_digest(transport):
    metadata, download = transport
    payload = b"fixture media"
    reference_hash = hashlib.sha256(payload).hexdigest()
    metadata.return_value = {
        "url": "https://media.example/file",
        "sha256": hashlib.sha256(b"different").hexdigest(),
    }
    download.return_value = (payload, "application/octet-stream")
    result = channels.download_whatsapp_media(
        {"type": "image", "image": {"id": "media", "sha256": reference_hash}}
    )
    assert result["data"] == payload
    assert result["content_type"] == "application/octet-stream"


def test_metadata_type_filename_and_response_type_are_sanitized(transport):
    metadata, download = transport
    metadata.return_value = {
        "url": "https://media.example/file",
        "mime_type": "invalid/type/extra",
        "filename": "../../private.txt",
    }
    download.return_value = (b"fixture media", "Application/JSON; charset=utf-8")
    result = channels.download_whatsapp_media({"type": "document", "document": {"id": "media"}})
    assert result == {
        "data": b"fixture media",
        "filename": "private.txt",
        "content_type": "application/json",
    }
