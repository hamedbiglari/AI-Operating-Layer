from __future__ import annotations

import base64
import uuid

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException, status
from sqlalchemy import event, select

from app.models.device_intelligence import DeviceCredential
from app.models.user import User
from app.services import device_intelligence_service as svc

D = "/api/v1/devices"


class _Installation:
    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())

    @property
    def public_b64(self) -> str:
        der = self.key.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        return base64.b64encode(der).decode()

    def sign(self, text: str) -> str:
        der = self.key.sign(text.encode("ascii"), ec.ECDSA(hashes.SHA256()))
        return base64.b64encode(der).decode()


def _challenge(client, headers):
    response = client.post(f"{D}/challenges", headers=headers, json={"purpose": "register"})
    assert response.status_code == 201, response.text
    return response.json()


def _user_for_org(db_session, org):
    org_id = uuid.UUID(str(org["organization"]["id"]))
    user = db_session.execute(
        select(User).where(User.organization_id == org_id)
    ).scalars().first()
    assert user is not None
    return user


def test_register_rejects_unknown_platform_before_consuming_challenge(
    client, db_session, register_org
):
    org = register_org()
    installation = _Installation()
    challenge = _challenge(client, org["headers"])
    user = _user_for_org(db_session, org)

    with pytest.raises(HTTPException) as exc_info:
        svc.register(
            db_session,
            user=user,
            challenge_id=uuid.UUID(challenge["challenge_id"]),
            nonce=challenge["nonce"],
            public_key=installation.public_b64,
            signature=installation.sign(challenge["signing_input"]),
            platform="unknown-platform",
            key_storage="os_keystore",
            app_version="0.1.0",
            os_family="windows",
            os_version="11",
            ip="203.0.113.10",
            signals={"source": "pytest"},
        )

    assert exc_info.value.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert "Unknown platform" in str(exc_info.value.detail)
    assert "malformed" in str(exc_info.value.detail)

    credential, created = svc.register(
        db_session,
        user=user,
        challenge_id=uuid.UUID(challenge["challenge_id"]),
        nonce=challenge["nonce"],
        public_key=installation.public_b64,
        signature=installation.sign(challenge["signing_input"]),
        platform="windows",
        key_storage="os_keystore",
        app_version="0.1.0",
        os_family="windows",
        os_version="11",
        ip="203.0.113.10",
        signals={"source": "pytest"},
    )

    assert created is True
    assert credential.provenance == "WINDOWS_CLIENT"
    assert credential.status == "active"


def test_register_maps_duplicate_insert_race_to_registration_race(
    client, db_session, register_org
):
    org = register_org()
    installation = _Installation()
    challenge = _challenge(client, org["headers"])
    org_id = uuid.UUID(str(org["organization"]["id"]))
    user = _user_for_org(db_session, org)

    injected = {"duplicate_inserted": False}

    def _inject_duplicate_credential(session, flush_context, instances):
        if injected["duplicate_inserted"]:
            return
        pending = next(
            (obj for obj in session.new if isinstance(obj, DeviceCredential)),
            None,
        )
        if pending is None:
            return
        injected["duplicate_inserted"] = True
        session.connection().execute(
            DeviceCredential.__table__.insert().values(
                id=uuid.uuid4(),
                organization_id=pending.organization_id,
                registered_by_user_id=pending.registered_by_user_id,
                provenance=pending.provenance,
                algorithm=pending.algorithm,
                public_key_spki=pending.public_key_spki,
                key_thumbprint=pending.key_thumbprint,
                key_storage=pending.key_storage,
                app_version=pending.app_version,
                os_family=pending.os_family,
                os_version=pending.os_version,
                status=pending.status,
                first_seen_at=pending.first_seen_at,
                last_seen_at=pending.last_seen_at,
                last_verified_at=pending.last_verified_at,
            )
        )

    event.listen(db_session, "before_flush", _inject_duplicate_credential)
    try:
        with pytest.raises(HTTPException) as exc_info:
            svc.register(
                db_session,
                user=user,
                challenge_id=uuid.UUID(challenge["challenge_id"]),
                nonce=challenge["nonce"],
                public_key=installation.public_b64,
                signature=installation.sign(challenge["signing_input"]),
                platform="windows",
                key_storage="os_keystore",
                app_version="0.1.0",
                os_family="windows",
                os_version="11",
                ip="203.0.113.10",
                signals={"source": "pytest"},
            )
    finally:
        event.remove(db_session, "before_flush", _inject_duplicate_credential)

    assert injected["duplicate_inserted"] is True
    assert exc_info.value.status_code == status.HTTP_409_CONFLICT
    assert "registration_race" in str(exc_info.value.detail)

    _, spki = svc.load_public_key(installation.public_b64)
    thumbprint = svc.thumbprint(spki)
    remaining = db_session.execute(
        select(DeviceCredential).where(
            DeviceCredential.organization_id == org_id,
            DeviceCredential.key_thumbprint == thumbprint,
        )
    ).scalar_one_or_none()
    assert remaining is None
