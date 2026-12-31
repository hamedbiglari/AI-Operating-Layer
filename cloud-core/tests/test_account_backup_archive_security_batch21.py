"""Account backup archive validation and security regressions."""

import json
import stat
import zipfile
from io import BytesIO
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.services import account_backup_service as backup


USER_ID = UUID(int=101)
ORG_ID = UUID(int=102)

USER = SimpleNamespace(
    id=USER_ID,
    organization_id=ORG_ID,
)


class NoDatabaseAccess:
    """Reject any database operation during archive validation."""

    def __getattr__(self, name):
        raise AssertionError(
            f"Unexpected database access: {name}"
        )


def manifest(**changes):
    result = {
        "format": "AIOL-account-backup-v1",
        "user_id": str(USER_ID),
        "organization_id": str(ORG_ID),
    }
    result.update(changes)
    return result


def jsonl(*rows):
    return "".join(
        json.dumps(row) + "\n"
        for row in rows
    )


def identity_records():
    return [
        (
            "records/users.jsonl",
            jsonl({
                "id": str(USER_ID),
                "organization_id": str(ORG_ID),
            }),
        ),
        (
            "records/organizations.jsonl",
            jsonl({"id": str(ORG_ID)}),
        ),
    ]


def make_zip(entries):
    buffer = BytesIO()

    with zipfile.ZipFile(
        buffer,
        "w",
        compression=zipfile.ZIP_DEFLATED,
    ) as archive:
        for name, payload in entries:
            archive.writestr(name, payload)

    return buffer.getvalue()


def archive_with_manifest(
    entries=(),
    manifest_data=None,
    include_identity=False,
):
    if manifest_data is None:
        manifest_data = manifest()

    records = identity_records() if include_identity else []

    return make_zip([
        ("manifest.json", json.dumps(manifest_data)),
        *records,
        *entries,
    ])


def reject(payload, message):
    with pytest.raises(
        backup.BackupRestoreError,
        match=message,
    ):
        backup.restore_account_backup(
            NoDatabaseAccess(),
            USER,
            payload,
        )


def test_empty_archive():
    reject(b"", "empty or exceeds")


def test_invalid_zip():
    reject(b"not a zip archive", "not a valid")


def test_archive_size_limit(monkeypatch):
    payload = archive_with_manifest()

    monkeypatch.setattr(
        backup,
        "_MAX_RESTORE_ARCHIVE_BYTES",
        len(payload) - 1,
    )

    reject(payload, "empty or exceeds")


@pytest.mark.parametrize(
    "name",
    [
        "../outside.txt",
        "/absolute.txt",
        "records/../outside.txt",
        "records/./invalid.txt",
        "records\\invalid.txt",
    ],
)
def test_unsafe_archive_paths(name):
    payload = archive_with_manifest([
        (name, b"synthetic"),
    ])

    reject(payload, "unsafe or encrypted path")


def test_symbolic_link_entry():
    info = zipfile.ZipInfo("unsafe-link")
    info.create_system = 3
    info.external_attr = (
        stat.S_IFLNK | 0o777
    ) << 16

    payload = archive_with_manifest([
        (info, "outside"),
    ])

    reject(payload, "unsafe or encrypted path")


@pytest.mark.parametrize(
    "directory",
    ["../ignored/", "normal-directory/"],
)
def test_directory_entries_do_not_count_as_records(directory):
    payload = archive_with_manifest([
        (directory, b""),
    ])

    reject(payload, "missing its account identity")


def test_duplicate_archive_entries():
    with pytest.warns(UserWarning, match="Duplicate name"):
        payload = archive_with_manifest([
            ("duplicate.txt", "first"),
            ("duplicate.txt", "second"),
        ])

    reject(payload, "duplicate file names")


def test_uncompressed_archive_limit(monkeypatch):
    payload = archive_with_manifest([
        ("large.txt", "x" * 1024),
    ])

    monkeypatch.setattr(
        backup,
        "_MAX_RESTORE_TOTAL_UNCOMPRESSED_BYTES",
        512,
    )

    reject(payload, "expands beyond")


def test_missing_manifest():
    reject(
        make_zip([("README.txt", "sample")]),
        "manifest is missing or too large",
    )


def test_oversized_manifest():
    payload = make_zip([
        ("manifest.json", b"x" * (2 * 1024 * 1024 + 1)),
    ])

    reject(payload, "manifest is missing or too large")


@pytest.mark.parametrize(
    "raw",
    [
        b"{invalid-json",
        b"\xff\xfe",
    ],
)
def test_invalid_manifest_encoding_or_json(raw):
    reject(
        make_zip([("manifest.json", raw)]),
        "manifest is invalid",
    )


@pytest.mark.parametrize(
    "value",
    [
        [],
        "invalid",
        manifest(format="unsupported"),
        manifest(user_id=str(UUID(int=999))),
        manifest(organization_id=str(UUID(int=999))),
    ],
)
def test_manifest_identity_and_format(value):
    reject(
        archive_with_manifest(manifest_data=value),
        "exact existing account",
    )


def test_record_file_size_limit(monkeypatch):
    payload = archive_with_manifest([
        ("records/users.jsonl", "x" * 128),
    ])

    monkeypatch.setattr(
        backup,
        "_MAX_RESTORE_RECORD_FILE_BYTES",
        64,
    )

    reject(payload, "records file exceeds")


def test_removed_table_records_are_ignored():
    payload = archive_with_manifest([
        (
            "records/removed_legacy_table.jsonl",
            "\n" + jsonl({"id": 1}) + "\n",
        ),
    ])

    reject(payload, "missing its account identity")


def test_removed_table_counts_toward_row_limit(monkeypatch):
    payload = archive_with_manifest([
        (
            "records/removed_legacy_table.jsonl",
            "\n" + jsonl({"id": 1}, {"id": 2}),
        ),
    ])

    monkeypatch.setattr(
        backup,
        "_MAX_RESTORE_ROWS",
        1,
    )

    reject(payload, "too many database records")


def test_known_table_counts_toward_row_limit(monkeypatch):
    payload = archive_with_manifest([
        (
            "records/users.jsonl",
            jsonl(
                {"id": str(USER_ID)},
                {"id": str(UUID(int=999))},
            ),
        ),
    ])

    monkeypatch.setattr(
        backup,
        "_MAX_RESTORE_ROWS",
        1,
    )

    reject(payload, "too many database records")


@pytest.mark.parametrize(
    "raw",
    [
        b"{broken-json\n",
        b"\xff\n",
    ],
)
def test_invalid_record_json(raw):
    reject(
        archive_with_manifest([
            ("records/users.jsonl", raw),
        ]),
        "contains invalid JSON",
    )


@pytest.mark.parametrize(
    "row",
    [[], 123, "invalid", None],
)
def test_non_object_record(row):
    reject(
        archive_with_manifest([
            ("records/users.jsonl", jsonl(row)),
        ]),
        "non-object row",
    )


@pytest.mark.parametrize(
    "field",
    [
        "unknown_batch21_column",
        "password_hash",
    ],
)
def test_unsupported_or_sensitive_record_fields(field):
    reject(
        archive_with_manifest([
            (
                "records/users.jsonl",
                jsonl({
                    "id": str(USER_ID),
                    field: "synthetic-value",
                }),
            ),
        ]),
        "unsupported or sensitive fields",
    )


@pytest.mark.parametrize(
    "row",
    [{}, {"id": None}],
)
def test_missing_record_primary_key(row):
    reject(
        archive_with_manifest([
            ("records/users.jsonl", jsonl(row)),
        ]),
        "missing its primary key",
    )


def test_duplicate_record_primary_key():
    row = {"id": str(USER_ID)}

    reject(
        archive_with_manifest([
            ("records/users.jsonl", jsonl(row, row)),
        ]),
        "repeats a primary key",
    )


def test_missing_account_identity():
    reject(
        archive_with_manifest(),
        "missing its account identity",
    )


def test_invalid_original_manifest_item():
    payload = archive_with_manifest(
        manifest_data=manifest(original_files=[123]),
        include_identity=True,
    )

    reject(payload, "original-file manifest is invalid")


def test_original_without_matching_document():
    payload = archive_with_manifest(
        entries=[("originals/sample.bin", b"sample")],
        manifest_data=manifest(original_files=[{
            "archive_path": "originals/sample.bin",
            "document_id": str(UUID(int=501)),
            "conversion_id": str(UUID(int=502)),
        }]),
        include_identity=True,
    )

    reject(payload, "does not match its archived document")


def test_invalid_attachment_manifest_item():
    payload = archive_with_manifest(
        manifest_data=manifest(
            support_attachment_files=["invalid"],
        ),
        include_identity=True,
    )

    reject(payload, "support-attachment manifest is invalid")


def test_attachment_without_matching_record():
    payload = archive_with_manifest(
        entries=[
            ("support_attachments/sample.bin", b"sample"),
        ],
        manifest_data=manifest(
            support_attachment_files=[{
                "attachment_id": str(UUID(int=601)),
                "archive_path": "support_attachments/sample.bin",
            }],
        ),
        include_identity=True,
    )

    reject(payload, "does not match its archived ticket")