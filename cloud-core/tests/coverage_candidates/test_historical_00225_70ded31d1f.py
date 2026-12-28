import io
import json
from datetime import datetime, timedelta, timezone
from email.message import Message
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from app.services import support_channel_service as channels


NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
ATTACHMENT = {'filename': 'proof.txt', 'content_type': 'text/plain', 'data': b'proof bytes'}


class Response(io.BytesIO):
    def __init__(self, data, *, url='', content_type='application/json'):
        super().__init__(data)
        self.url = url
        self.headers = Message()
        self.headers['Content-Type'] = content_type

    def geturl(self):
        return self.url


def json_response(value, **kwargs):
    return Response(json.dumps(value).encode('utf-8'), **kwargs)


@pytest.fixture(autouse=True)
def provider_config(monkeypatch):
    config = SimpleNamespace(
        PUBLIC_BASE_URL='https://support.example.test',
        TELEGRAM_BOT_USERNAME='fixture_bot',
        TELEGRAM_BOT_TOKEN='fixture-token',
        TELEGRAM_WEBHOOK_SECRET='s' * 32,
        WHATSAPP_ACCESS_TOKEN='fixture-access',
        WHATSAPP_APP_SECRET='fixture-app-secret',
        WHATSAPP_VERIFY_TOKEN='fixture-verify',
        WHATSAPP_PHONE_NUMBER_ID='1234567890',
        WHATSAPP_BUSINESS_PHONE='+12025550100',
        WHATSAPP_GRAPH_API_VERSION='v27.0',
        WHATSAPP_SUPPORT_TEMPLATE_NAME='support_reply',
        WHATSAPP_SUPPORT_TEMPLATE_LANGUAGE='en_US',
    )
    monkeypatch.setattr(channels, 'settings', config)
    return config


@pytest.fixture(autouse=True)
def transport(monkeypatch):
    opener = Mock()
    opener.open.side_effect = AssertionError('Unexpected provider request')
    monkeypatch.setattr(channels.urllib.request, 'build_opener', Mock(return_value=opener))
    return opener.open


def whatsapp_link(age):
    return SimpleNamespace(channel='whatsapp', external_chat_id='15550102030', last_inbound_at=NOW - age)


@pytest.mark.parametrize('age,expected', [
    (timedelta(hours=24), {'type': 'text', 'text': {'preview_url': False, 'body': 'reply'}}),
    (timedelta(hours=24, microseconds=1), {
        'type': 'template',
        'template': {'name': 'support_reply', 'language': {'code': 'en_US'}, 'components': [
            {'type': 'body', 'parameters': [{'type': 'text', 'text': 'reply'}]},
        ]},
    }),
])
def test_whatsapp_switches_payload_after_service_window(transport, age, expected):
    transport.side_effect = [json_response({'messages': [{'id': 'wa-17'}]})]
    link = whatsapp_link(age)
    assert channels._whatsapp_send(link, 'reply', NOW) == 'wa-17'
    request, = transport.call_args.args
    assert urlsplit(request.full_url).path == '/v27.0/1234567890/messages'
    assert request.get_header('Authorization') == 'Bearer fixture-access'
    assert json.loads(request.data) == {'messaging_product': 'whatsapp', 'to': link.external_chat_id, **expected}
    assert transport.call_count == 1


def test_whatsapp_rejects_bad_graph_version_during_configuration(provider_config, transport):
    provider_config.WHATSAPP_GRAPH_API_VERSION = 'v27/0'
    with pytest.raises(channels.ChannelNotConfigured, match=r'WHATSAPP_GRAPH_API_VERSION \(invalid\)'):
        channels._whatsapp_send(whatsapp_link(timedelta(0)), 'reply', NOW)
    transport.assert_not_called()


def test_whatsapp_blocks_invalid_graph_version_after_configuration_check(monkeypatch, provider_config, transport):
    configure = channels._require_configured

    def configure_then_change_version(channel):
        configured = configure(channel)
        provider_config.WHATSAPP_GRAPH_API_VERSION = 'v27/0'
        return configured

    monkeypatch.setattr(channels, '_require_configured', configure_then_change_version)
    with pytest.raises(channels.ChannelDeliveryError, match=r'^WhatsApp Graph API version is invalid\.$') as error:
        channels._whatsapp_send(whatsapp_link(timedelta(0)), 'reply', NOW)
    assert error.value.blocked is True
    transport.assert_not_called()


@pytest.mark.parametrize('messages,reason', [
    ([], 'did not accept the message'),
    ({'id': 'wrong shape'}, 'did not accept the message'),
    (['wrong shape'], 'did not return a message identifier'),
    ([{}], 'did not return a message identifier'),
    ([{'id': ''}], 'did not return a message identifier'),
])
def test_whatsapp_rejects_invalid_provider_acknowledgment(transport, messages, reason):
    transport.side_effect = [json_response({'messages': messages})]
    with pytest.raises(channels.ChannelDeliveryError, match=reason) as error:
        channels._whatsapp_send(whatsapp_link(timedelta(0)), 'reply', NOW)
    assert error.value.blocked is True
    assert transport.call_count == 1


@pytest.mark.parametrize('send_document', [False, True], ids=['text', 'document'])
@pytest.mark.parametrize('reply,reason', [
    ({'ok': False, 'result': {'message_id': 17}}, 'did not accept'),
    ({'ok': 1, 'result': {'message_id': 17}}, 'did not accept'),
    ({'ok': True}, 'did not return'),
    ({'ok': True, 'result': {'message_id': None}}, 'did not return'),
])
def test_telegram_requires_acceptance_and_identifier(transport, send_document, reply, reason):
    transport.side_effect = [json_response(reply)]
    with pytest.raises(channels.ChannelDeliveryError, match=reason) as error:
        if send_document:
            channels._telegram_send_document('chat-1', ATTACHMENT)
        else:
            channels._telegram_send('chat-1', 'reply')
    assert error.value.blocked is True
    assert transport.call_count == 1


@pytest.mark.parametrize('identifier,text', [(0, 'hello'), (17, 'سلام 🌍'), ('opaque', 'first\nsecond')])
def test_telegram_text_preserves_payload_and_stringifies_id(transport, identifier, text):
    transport.side_effect = [json_response({'ok': True, 'result': {'message_id': identifier}})]
    assert channels._telegram_send('chat-1', text) == str(identifier)
    request, = transport.call_args.args
    assert request.get_method() == 'POST'
    assert urlsplit(request.full_url).path == '/botfixture-token/sendMessage'
    assert json.loads(request.data) == {'chat_id': 'chat-1', 'text': text, 'disable_web_page_preview': True}
    assert transport.call_count == 1


@pytest.mark.parametrize('text,endpoints,ids', [
    ('  \n', ['sendDocument'], ['17']),
    ('reply', ['sendMessage', 'sendDocument'], ['17', '18']),
    ('x' * 3501, ['sendMessage', 'sendMessage', 'sendDocument'], ['17', '18', '19']),
])
def test_deliver_telegram_preserves_order_and_handles_attachment_only(transport, text, endpoints, ids):
    responses = [json_response({'ok': True, 'result': {'message_id': int(identifier)}}) for identifier in ids]
    transport.side_effect = responses
    link = SimpleNamespace(channel='telegram', external_chat_id='chat-1')
    assert channels._deliver(link, text, NOW, [ATTACHMENT]) == ids
    requests = [call.args[0] for call in transport.call_args_list]
    assert [urlsplit(request.full_url).path.rsplit('/', 1)[-1] for request in requests] == endpoints
    text_payloads = [json.loads(request.data) for request in requests[:-1]]
    assert ''.join(payload['text'] for payload in text_payloads) == text.strip()
    assert all(len(payload['text']) <= 3500 for payload in text_payloads)
    document = requests[-1]
    assert document.get_header('Content-type').startswith('multipart/form-data; boundary=')
    assert b'name="chat_id"\r\n\r\nchat-1\r\n' in document.data
    assert b'name="document"; filename="proof.txt"' in document.data
    assert ATTACHMENT['data'] in document.data
    assert all(response.closed for response in responses)


def test_deliver_rejects_empty_reply_before_network(transport):
    link = SimpleNamespace(channel='telegram', external_chat_id='chat-1')
    with pytest.raises(channels.ChannelDeliveryError, match='has no text or attachment') as error:
        channels._deliver(link, ' \n', NOW)
    assert error.value.blocked is True
    transport.assert_not_called()


def test_download_checks_for_media_before_checking_token(provider_config, transport):
    provider_config.TELEGRAM_BOT_TOKEN = ''
    assert channels.download_telegram_media({'text': 'hello'}) is None
    with pytest.raises(channels.ChannelDeliveryError, match='Telegram support is not configured') as error:
        channels.download_telegram_media({'document': {'file_id': 'file-1'}})
    assert error.value.blocked is True
    transport.assert_not_called()


def test_download_telegram_uses_metadata_then_returns_file(transport):
    metadata_url = 'https://api.telegram.org/botfixture-token/getFile'
    file_url = 'https://api.telegram.org/file/botfixture-token/documents/proof.txt'
    metadata = json_response({'ok': True, 'result': {'file_path': 'documents/proof.txt', 'file_size': 5}}, url=metadata_url)
    binary = Response(b'proof', url=file_url, content_type='text/plain')
    transport.side_effect = [metadata, binary]
    assert channels.download_telegram_media({'document': {'file_id': 'file+1&2'}}) == {
        'data': b'proof', 'filename': 'proof.txt', 'content_type': 'text/plain',
    }
    requests = [call.args[0] for call in transport.call_args_list]
    assert [request.get_method() for request in requests] == ['GET', 'GET']
    assert urlsplit(requests[0].full_url).path == '/botfixture-token/getFile'
    assert parse_qs(urlsplit(requests[0].full_url).query) == {'file_id': ['file+1&2']}
    assert requests[1].full_url == file_url
    assert metadata.closed and binary.closed


@pytest.mark.parametrize('size', [0, -1, 'invalid', 5 * 1024 * 1024 + 1])
def test_download_telegram_rejects_invalid_reported_size_before_file_request(transport, size):
    metadata = json_response(
        {'ok': True, 'result': {'file_path': 'documents/proof.txt', 'file_size': size}},
        url='https://api.telegram.org/botfixture-token/getFile',
    )
    transport.side_effect = [metadata]
    with pytest.raises(channels.ChannelDeliveryError) as error:
        channels.download_telegram_media({'document': {'file_id': 'file-1'}})
    assert error.value.blocked is True
    assert transport.call_count == 1
    assert metadata.closed


def test_request_json_posts_utf8_and_closes_response(transport):
    url = 'https://provider.example.test/send'
    response = json_response({'ok': True})
    transport.side_effect = [response]
    assert channels._request_json(url, {'text': 'سلام'}, {'X-Test': 'yes'}) == {'ok': True}
    request, = transport.call_args.args
    assert request.full_url == url
    assert request.get_method() == 'POST'
    assert request.data == '{"text":"سلام"}'.encode('utf-8')
    assert request.get_header('Content-type') == 'application/json'
    assert request.get_header('Accept') == 'application/json'
    assert request.get_header('X-test') == 'yes'
    assert transport.call_args.kwargs == {'timeout': 12}
    assert response.closed


@pytest.mark.parametrize('outcome,reason', [
    (URLError('fixture offline'), 'temporarily unreachable'),
    (TimeoutError('fixture timeout'), 'request timed out'),
])
def test_request_json_classifies_transport_failure_as_retryable(transport, outcome, reason):
    transport.side_effect = [outcome]
    with pytest.raises(channels.ChannelDeliveryError, match=reason) as error:
        channels._request_json('https://provider.example.test/send', {})
    assert error.value.blocked is False
    assert transport.call_count == 1


@pytest.mark.parametrize('body,reason', [
    (b'[]', 'invalid response'),
    (b'{', 'invalid response'),
    (b'\xff', 'invalid response'),
    (b' ' * 1_000_001, 'oversized response'),
])
def test_request_json_rejects_bad_responses_and_closes_stream(transport, body, reason):
    response = Response(body)
    transport.side_effect = [response]
    with pytest.raises(channels.ChannelDeliveryError, match=reason) as error:
        channels._request_json('https://provider.example.test/send', {})
    assert error.value.blocked is True
    assert response.closed


@pytest.mark.parametrize('code,blocked', [(400, True), (429, False), (503, False)])
def test_request_json_classifies_http_errors_and_closes_body(transport, code, blocked):
    url = 'https://provider.example.test/send'
    body = io.BytesIO(b'fixture provider details')
    transport.side_effect = [HTTPError(url, code, 'fixture rejection', {}, body)]
    with pytest.raises(channels.ChannelDeliveryError, match=rf'HTTP {code}\)') as error:
        channels._request_json(url, {})
    assert error.value.blocked is blocked
    assert body.closed
    assert 'fixture provider details' not in str(error.value)
