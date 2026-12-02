"""Content-addressed artifact store: bytes on disk, metadata row in PostgreSQL."""

from __future__ import annotations

import os
import threading
import uuid
from pathlib import Path

import psycopg

from .errors import IntegrityFailure
from .hashing import sha256_bytes


class ArtifactStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def _path(self, sha: str) -> Path:
        return self.root / sha[:2] / sha

    def _write(self, path: Path, data: bytes, durable: bool) -> None:
        # Unique temp name per process, thread and call: concurrent writers never share a temp file.
        tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{threading.get_ident()}-{uuid.uuid4().hex}")
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            if durable:
                os.fsync(fh.fileno())
        os.replace(tmp, path)
        if durable and os.name == "posix":  # directory entry durability; not available/claimed on Windows
            fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def put(self, conn: psycopg.Connection, data: bytes, *, media_type: str, origin: str,
            sensitivity: str = "internal", durable: bool = False) -> str:
        """Store bytes (idempotent). The file is written before the row, so a rolled-back transaction can leave
        only a harmless unreferenced content-addressed file. An existing file is verified rather than trusted: a
        corrupted blob raises IntegrityFailure (it is evidence of tampering or storage damage and is never
        silently overwritten). ``durable`` flushes the file to stable storage before the row is written
        (directory fsync on POSIX only; host-crash durability on Windows is NOT claimed)."""
        sha = sha256_bytes(data)
        path = self._path(sha)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file():
            self._write(path, data, durable)
        elif sha256_bytes(path.read_bytes()) != sha:
            raise IntegrityFailure(f"artifact {sha} exists but its stored bytes do not match; not overwriting evidence")
        elif durable:
            with open(path, "rb+") as fh:
                os.fsync(fh.fileno())
        conn.execute(
            "INSERT INTO artifacts (sha256, media_type, byte_size, storage_uri, sensitivity, origin)"
            " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (sha256) DO NOTHING",
            (sha, media_type, len(data), f"{sha[:2]}/{sha}", sensitivity, origin),
        )
        return sha

    def get(self, sha: str, *, byte_length: int | None = None) -> bytes:
        """Read and verify bytes. Missing or corrupted bytes raise IntegrityFailure explicitly."""
        path = self._path(sha)
        if not path.is_file():
            raise IntegrityFailure(f"artifact {sha} missing from store")
        data = path.read_bytes()
        if sha256_bytes(data) != sha:
            raise IntegrityFailure(f"artifact {sha} content does not match its hash")
        if byte_length is not None and len(data) != byte_length:
            raise IntegrityFailure(f"artifact {sha} has {len(data)} bytes, expected {byte_length}")
        return data

    def verify(self, sha: str) -> bool:
        try:
            self.get(sha)
            return True
        except IntegrityFailure:
            return False
