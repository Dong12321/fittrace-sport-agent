import importlib.util
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest


def test_live_wal_encrypted_backup_and_non_destructive_restore(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "offsite", Path(__file__).resolve().parents[3] / "workflows/scripts/ops/offsite.py")
    backup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backup)
    key = backup.rsa.generate_private_key(public_exponent=65537, key_size=3072)
    (tmp_path / "recipient.pem").write_bytes(key.public_key().public_bytes(
        backup.serialization.Encoding.PEM, backup.serialization.PublicFormat.SubjectPublicKeyInfo))
    for name in backup.NAMES:
        with closing(sqlite3.connect(tmp_path / name)) as db:
            db.execute("CREATE TABLE sample (body TEXT)")
    with closing(sqlite3.connect(tmp_path / backup.NAMES[0])) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("INSERT INTO sample VALUES ('synthetic-secret')")
        db.commit()
        db.execute("INSERT INTO sample VALUES ('uncommitted')")
        encrypted = backup.capture(tmp_path, tmp_path).read_bytes()
    assert b"synthetic-secret" not in encrypted and b"SQLite format" not in encrypted
    restored = tmp_path / "restored"
    backup.unpack(encrypted, key, restored)
    with closing(sqlite3.connect(restored / backup.NAMES[0])) as db:
        assert db.execute("SELECT * FROM sample").fetchall() == [("synthetic-secret",)]
    with pytest.raises(FileExistsError):
        backup.unpack(encrypted, key, restored)
    from cryptography.exceptions import InvalidTag
    with pytest.raises(InvalidTag):
        backup.unpack(encrypted[:-1] + bytes([encrypted[-1] ^ 1]), key)
