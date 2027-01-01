from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from app.ingestion.storage import OriginalSourceStore


class TestOriginalSourceStoreBoundaries(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.root = Path(directory) / "originals"
        self.store = OriginalSourceStore(self.root)
        self.organization_id = uuid4()
        self.owner_user_id = uuid4()
        self.data = b"original document"
        digest = sha256(self.data).hexdigest()
        self.target = (
            self.root / str(self.organization_id) / f"user_{self.owner_user_id}"
            / digest[:2] / f"{digest}.txt"
        )

    def put(self):
        return self.store.put(
            organization_id=self.organization_id,
            owner_user_id=self.owner_user_id,
            data=self.data,
            filename="document.txt",
        )

    def test_rejects_directory_that_becomes_a_link_during_creation(self):
        original_is_symlink = Path.is_symlink

        def is_symlink(path):
            if path == self.target.parent:
                return path.is_dir()
            return original_is_symlink(path)

        with patch.object(Path, "is_symlink", is_symlink):
            with self.assertRaisesRegex(PermissionError, "source storage directories"):
                self.put()

        self.assertTrue(self.target.parent.is_dir())
        self.assertEqual(list(self.target.parent.iterdir()), [])

    def test_refuses_to_replace_a_storage_path_reported_as_a_link(self):
        self.target.parent.mkdir(parents=True)
        previous = b"already retained"
        self.target.write_bytes(previous)
        original_is_symlink = Path.is_symlink

        def is_symlink(path):
            return path == self.target or original_is_symlink(path)

        with patch.object(Path, "is_symlink", is_symlink):
            with self.assertRaisesRegex(PermissionError, "source storage path"):
                self.put()

        self.assertEqual(self.target.read_bytes(), previous)
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])
