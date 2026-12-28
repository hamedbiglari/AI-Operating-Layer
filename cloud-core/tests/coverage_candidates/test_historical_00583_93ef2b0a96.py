import base64
import hmac

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from fastapi import HTTPException
from pydantic import SecretStr


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setenv('APP_ENV', 'test')
    monkeypatch.setenv('SECRET_KEY', 'local-pytest-only-device-intelligence-secret')
    from app.services import device_intelligence_service

    return device_intelligence_service


@pytest.fixture
def private_key():
    return ec.generate_private_key(ec.SECP256R1())


def b64(data):
    return base64.b64encode(data).decode('ascii')


def spki(public_key):
    return public_key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def assert_validation_error(error, code, message):
    assert error.status_code == 422
    assert error.detail == {'code': code, 'message': message}


@pytest.mark.parametrize('configured', ['fixture-pseudonym-clé', ''])
def test_pseudonym_key_prefers_configured_secret(service, monkeypatch, configured):
    monkeypatch.setattr(service.settings, 'SECRET_KEY', 'fixture-session-secret')
    monkeypatch.setattr(service.settings, 'DEVICE_PSEUDONYM_KEY', SecretStr(configured))

    assert service._pseudonym_key() == configured.encode('utf-8')


def test_pseudonym_key_derives_from_current_session_secret(service, monkeypatch):
    monkeypatch.setattr(service.settings, 'DEVICE_PSEUDONYM_KEY', None)
    monkeypatch.setattr(service.settings, 'SECRET_KEY', 'fixture-session-secret')
    original = service._pseudonym_key()
    assert original == hmac.digest(b'fixture-session-secret', b'aiol-device-pseudonym', 'sha256')

    monkeypatch.setattr(service.settings, 'SECRET_KEY', 'rotated-fixture-session-secret')
    rotated = service._pseudonym_key()
    assert rotated == hmac.digest(b'rotated-fixture-session-secret', b'aiol-device-pseudonym', 'sha256')
    assert rotated != original


@pytest.mark.parametrize('url_safe', [False, True], ids=['standard-padded', 'urlsafe-unpadded'])
def test_load_public_key_returns_matching_key_and_canonical_spki(service, private_key, url_safe):
    public_key = private_key.public_key()
    der = spki(public_key)
    encoded = base64.urlsafe_b64encode(der).decode('ascii').rstrip('=') if url_safe else b64(der)

    loaded, canonical = service.load_public_key(f'  {encoded}\n')

    assert isinstance(loaded, ec.EllipticCurvePublicKey)
    assert isinstance(loaded.curve, ec.SECP256R1)
    assert loaded.public_numbers() == public_key.public_numbers()
    assert canonical == der


@pytest.mark.parametrize('size', [0, 201], ids=['empty', 'over-limit'])
def test_load_public_key_rejects_empty_or_oversized_input(service, size):
    with pytest.raises(HTTPException) as caught:
        service.load_public_key(b64(bytes(size)))

    assert_validation_error(caught.value, 'unsupported_key', 'public_key is not a P-256 public key.')


@pytest.mark.parametrize('size', [91, 200], ids=['garbage', 'at-limit'])
def test_load_public_key_rejects_invalid_der_within_size_limit(service, size):
    with pytest.raises(HTTPException) as caught:
        service.load_public_key(b64(bytes(size)))

    assert_validation_error(caught.value, 'unsupported_key', 'public_key is not a DER SubjectPublicKeyInfo.')


@pytest.mark.parametrize('key_kind', ['p384', 'ed25519'])
def test_load_public_key_rejects_other_key_types(service, key_kind):
    if key_kind == 'p384':
        private_key = ec.generate_private_key(ec.SECP384R1())
    else:
        private_key = ed25519.Ed25519PrivateKey.generate()

    with pytest.raises(HTTPException) as caught:
        service.load_public_key(b64(spki(private_key.public_key())))

    assert_validation_error(caught.value, 'unsupported_key', 'Only ES256 (ECDSA P-256) keys are accepted.')


@pytest.mark.parametrize('entry_point, field', [('load_public_key', 'public_key'), ('verify_signature', 'signature')])
def test_invalid_base64_raises_field_specific_validation_error(service, private_key, entry_point, field):
    with pytest.raises(HTTPException) as caught:
        if entry_point == 'load_public_key':
            service.load_public_key('!!!')
        else:
            service.verify_signature(private_key.public_key(), '!!!', b'fixture message')

    assert_validation_error(caught.value, 'malformed', f'{field} is not valid base64.')


@pytest.mark.parametrize('wire_format', ['der', 'p1363'])
def test_verify_signature_binds_the_signature_to_the_message_and_key(service, private_key, wire_format):
    message = b'fixture message'
    signature = private_key.sign(message, ec.ECDSA(hashes.SHA256()))
    if wire_format == 'p1363':
        r, s = decode_dss_signature(signature)
        signature = r.to_bytes(32, 'big') + s.to_bytes(32, 'big')
    encoded = b64(signature)
    public_key, _ = service.load_public_key(b64(spki(private_key.public_key())))
    other_key = ec.generate_private_key(ec.SECP256R1()).public_key()

    assert service.verify_signature(public_key, encoded, message) is True
    assert service.verify_signature(public_key, encoded, message + b'!') is False
    assert service.verify_signature(other_key, encoded, message) is False


@pytest.mark.parametrize('size', [0, 64, 80, 81], ids=['empty', 'zero-p1363', 'at-limit', 'over-limit'])
def test_verify_signature_rejects_invalid_signature_bytes(service, private_key, size):
    assert service.verify_signature(private_key.public_key(), b64(bytes(size)), b'fixture message') is False
