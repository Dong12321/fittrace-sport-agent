"""Daily server-side SQLite snapshots. Windows pulls ciphertext with a pinned SSH host."""
import argparse
import datetime as dt
import io
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import zipfile
from contextlib import closing

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

NAMES = ("state.sqlite3", "knowledge-wiki.sqlite3")
LABEL = b"fittrace-backup-v1"
PAD = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=LABEL)
SERVER = "/opt/fittrace/offsite"
PATTERN = re.compile(r"\d{8}T\d{6}Z\.ftbak")


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


def identity(folder, create=False):
    import win32crypt
    path = folder / "identity.dpapi"
    if not path.exists() and create:
        if (folder / "recipient.pem").exists() or any(folder.glob("*.ftbak")):
            raise RuntimeError("Missing original recovery key")
        private = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        data = private.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption())
        atomic(path, win32crypt.CryptProtectData(data, "FitTrace recovery", None, None, None, 1))
    raw = win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)[1]
    private = serialization.load_der_private_key(raw, password=None)
    if create:
        atomic(folder / "recipient.pem", private.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    return private


def integrity(conn):
    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed")


def capture(runtime, folder):
    recipient = serialization.load_pem_public_key((folder / "recipient.pem").read_bytes())
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive, tempfile.TemporaryDirectory(dir=folder) as d:
        for name in NAMES:
            source = (runtime / name).resolve(strict=True)
            copy = Path(d) / name
            with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db, \
                    closing(sqlite3.connect(copy)) as snapshot:
                db.backup(snapshot, pages=256)
                integrity(snapshot)
            archive.write(copy, name)
    session = AESGCM.generate_key(256)
    nonce = os.urandom(12)
    header = LABEL + recipient.encrypt(session, PAD) + nonce
    path = folder / dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ.ftbak")
    if path.exists():
        raise FileExistsError(path.name)
    atomic(path, header + AESGCM(session).encrypt(nonce, data.getvalue(), header))
    return path


def unpack(blob, key, restore=None):
    start = len(LABEL)
    end = start + key.key_size // 8
    if not blob.startswith(LABEL):
        raise ValueError("Unknown format")
    session = key.decrypt(blob[start:end], PAD)
    content = AESGCM(session).decrypt(blob[end:end+12], blob[end+12:], blob[:end+12])
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        if tuple(archive.namelist()) != NAMES or archive.testzip() is not None:
            raise ValueError("Invalid archive")
        if restore:
            restore.mkdir(parents=True, exist_ok=False)
            for name in NAMES:
                path = restore / name
                with path.open("xb") as target:
                    target.write(archive.read(name))
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                    integrity(db)


def pull(folder, host, ssh_key):
    import paramiko
    key = identity(folder)
    with paramiko.SSHClient() as client:
        client.load_host_keys(str(Path.home() / ".ssh" / "known_hosts"))
        client.connect(host, username="root", key_filename=str(ssh_key), allow_agent=False,
                       look_for_keys=False, timeout=15, auth_timeout=15, banner_timeout=15)
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            names = sorted(n for n in sftp.listdir(SERVER) if PATTERN.fullmatch(n))
            if not names:
                raise RuntimeError("No backup available")
            for name in names:
                target = folder / name
                if target.exists():
                    try:
                        unpack(target.read_bytes(), key)
                        continue
                    except Exception:
                        pass  # A damaged local copy must be fetched and authenticated again.
                with sftp.open(SERVER + "/" + name, "rb") as f:
                    data = f.read()
                unpack(data, key)
                atomic(target, data)
    latest = dt.datetime.strptime(names[-1], "%Y%m%dT%H%M%SZ.ftbak").replace(tzinfo=dt.timezone.utc)
    if dt.datetime.now(dt.timezone.utc) - latest > dt.timedelta(hours=36):
        raise RuntimeError("Server backup is stale")
    atomic(folder / "last-success.txt", (names[-1] + "\n").encode())
    print("Verified", len(names), "encrypted snapshots. Latest", names[-1])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("init", "snapshot", "pull", "restore"))
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--host")
    parser.add_argument("--ssh-key", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--destination", type=Path)
    args = parser.parse_args()
    folder = args.folder.resolve()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if args.action == "init":
        identity(folder, create=True)
    elif args.action == "snapshot":
        print(capture(args.runtime, folder).name)
    elif args.action == "pull":
        pull(folder, args.host, args.ssh_key)
    else:
        if not args.destination:
            parser.error("Supply an unused restore directory")
        unpack(args.archive.read_bytes(), identity(folder), args.destination.resolve())
        print("Restored two verified databases into a new directory")


if __name__ == "__main__":
    main()
