"""Joblib-based binary artifact store with three-factor integrity verification."""

from __future__ import annotations

from datetime import datetime
import hashlib
import hmac
import io
from pathlib import Path
import re
import shutil
import uuid

import joblib

from chassis.db.domain.ports import DatabaseHandler, Record


_TS_FMT = "%Y%m%d_%H%M%S"

_INT_RECORD_ID_PARTS = 4

_RE_NAME = re.compile(r"[a-z0-9-]+")
_RE_RECORD_ID = re.compile(r"[a-z0-9-]+_\d{8}_\d{6}_[0-9a-f]{8}")


class JoblibHandler(DatabaseHandler):
    """Immutable binary artifact store backed by joblib with integrity verification.

    Each artifact is stored as a single file named
    ``{name}_{YYYYMMDD_HHMMSS}_{sha256_prefix8}.joblib``.

    **Three-factor integrity check on every load:**

    1. SHA256 prefix in filename — first 8 hex chars of SHA256(bytes) must match the
       suffix embedded in the filename.
    2. ``_saved_at`` metadata — the ``_saved_at`` field injected at save time must match
       the timestamp segment of the filename.
    3. HMAC sidecar (optional) — when ``secret_key`` is set, a ``.sig`` sidecar is written
       and verified on load; protects against an adversary who controls the filesystem.

    ``update()`` is intentionally not supported — artifacts are immutable. Save a new
    version by calling ``create()`` again.

    Parameters
    ----------
    dir_path : str or Path
        Directory where artifact files are stored.
    compress : tuple of (str, int), optional
        Joblib compression codec and level, by default ``("zlib", 3)`` — zlib is in the
        standard library, where ``lz4`` is a dependency no tier declares (blueprintx#650).
    secret_key : bytes or None, optional
        Key for HMAC-SHA256 signing. When ``None`` only SHA256 + metadata checks run.
    """

    def __init__(
        self,
        *,
        dir_path: str | Path,
        compress: tuple[str, int] = ("zlib", 3),
        secret_key: bytes | None = None,
    ) -> None:
        """Open the store, creating it on first use.

        Parameters
        ----------
        dir_path : str or Path
            Directory where artifact files are stored.
        compress : tuple of (str, int), optional
            Joblib compression codec and level, by default ``("zlib", 3)`` — zlib is in the
            standard library, where ``lz4`` is a dependency no tier declares (blueprintx#650).
        secret_key : bytes or None, optional
            Key for HMAC-SHA256 signing. When ``None`` only SHA256 + metadata checks run.
        """
        self._dir = Path(dir_path)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._compress = compress
        self._key = secret_key

    def create(self, record: Record) -> str:
        """Persist a new artifact and return its unique identifier.

        The record may contain a ``"_name"`` key (kebab-case, no underscores) to make
        the filename human-readable. A UUID hex is used when ``"_name"`` is absent.

        Parameters
        ----------
        record : Record
            Data to persist. ``_saved_at`` is injected automatically.

        Returns
        -------
        str
            Artifact identifier of the form ``{name}_{YYYYMMDD_HHMMSS}_{sha256_prefix8}``.

        Raises
        ------
        ValueError
            If ``_name`` (after ``_`` becomes ``-``) is not lowercase letters, digits and
            ``-``. A name with a separator or ``..`` would write outside the store.
        """
        str_raw_name = str(record.get("_name", uuid.uuid4().hex))
        str_name = self._validate_name(str_raw_name.replace("_", "-"))
        str_ts = datetime.utcnow().strftime(_TS_FMT)
        dict_record = {**record, "_saved_at": str_ts}
        bytes_data = self._to_bytes(dict_record)
        str_sha256 = hashlib.sha256(bytes_data).hexdigest()[:8]
        str_record_id = f"{str_name}_{str_ts}_{str_sha256}"
        self._artifact_path(record_id=str_record_id, str_suffix=".joblib").write_bytes(bytes_data)
        if self._key:
            bytes_sig = hmac.new(self._key, bytes_data, hashlib.sha256).digest()
            self._artifact_path(record_id=str_record_id, str_suffix=".sig").write_bytes(bytes_sig)
        return str_record_id

    def read(self, record_id: str) -> Record | None:
        """Load and verify an artifact by its identifier.

        Parameters
        ----------
        record_id : str
            Identifier returned by ``create()``.

        Returns
        -------
        Record or None
            Loaded artifact when found and all integrity checks pass.

        Raises
        ------
        ValueError
            If ``record_id`` is not a single ``{name}_{YYYYMMDD}_{HHMMSS}_{sha8}``
            component, or any integrity factor fails.
        """
        path_artifact = self._artifact_path(record_id=record_id, str_suffix=".joblib")
        if not path_artifact.exists():
            return None
        bytes_data = path_artifact.read_bytes()
        self._verify(record_id=record_id, bytes_data=bytes_data)
        buf = io.BytesIO(bytes_data)
        return joblib.load(buf)  # noqa: S301

    def update(self, *, record_id: str, updates: Record) -> Record | None:
        """Not supported — artifacts are immutable.

        Parameters
        ----------
        record_id : str
            Identifier of the artifact.
        updates : Record
            Fields that would change.

        Returns
        -------
        Record or None
            Never returns.

        Raises
        ------
        NotImplementedError
            Always. Call ``create()`` to save a new version.
        """
        raise NotImplementedError(
            "JoblibHandler stores immutable artifacts — call create() to save a new version"
        )

    def delete(self, record_id: str) -> bool:
        """Remove an artifact and its optional signature sidecar.

        Parameters
        ----------
        record_id : str
            Identifier of the artifact to remove.

        Returns
        -------
        bool
            ``True`` when the artifact existed and was removed.

        Raises
        ------
        ValueError
            If ``record_id`` is not a single ``{name}_{YYYYMMDD}_{HHMMSS}_{sha8}``
            component.
        """
        path_artifact = self._artifact_path(record_id=record_id, str_suffix=".joblib")
        path_sig = self._artifact_path(record_id=record_id, str_suffix=".sig")
        if not path_artifact.exists():
            return False
        path_artifact.unlink()
        path_sig.unlink(missing_ok=True)
        return True

    def backup(self, target_path: str | Path) -> Path:
        """Copy the entire artifact directory to a new location.

        Parameters
        ----------
        target_path : str or Path
            Destination directory.

        Returns
        -------
        Path
            Path to the created backup directory.
        """
        path_target = Path(target_path)
        shutil.copytree(str(self._dir), str(path_target), dirs_exist_ok=True)
        return path_target

    def close(self) -> None:
        """No-op for file-based storage."""

    def list_all(self) -> list[str]:
        """Return identifiers for all artifacts in the store.

        Returns
        -------
        list of str
            Artifact identifiers (filenames without the ``.joblib`` extension).
        """
        return [path_f.stem for path_f in sorted(self._dir.glob("*.joblib"))]

    @staticmethod
    def _validate_name(str_name: str) -> str:
        """Return ``str_name`` unchanged when it is a safe kebab-case name.

        Parameters
        ----------
        str_name : str
            Artifact name, already normalized with ``_`` replaced by ``-``.

        Returns
        -------
        str
            The same name.

        Raises
        ------
        ValueError
            If the name is empty or has any character outside ``[a-z0-9-]``.
        """
        if not _RE_NAME.fullmatch(str_name):
            raise ValueError(f"Invalid _name {str_name!r}: use lowercase letters, digits and '-'")
        return str_name

    def _artifact_path(self, *, record_id: str, str_suffix: str) -> Path:
        """Build the path of one artifact file, refusing anything outside the store.

        Parameters
        ----------
        record_id : str
            Artifact identifier from the caller.
        str_suffix : str
            File suffix, ``.joblib`` or ``.sig``.

        Returns
        -------
        Path
            ``<store>/<record_id><suffix>``, guaranteed to resolve inside the store.

        Raises
        ------
        ValueError
            If ``record_id`` is not the documented shape, or the path resolves outside
            the store (a symlink planted inside it, for instance).
        """
        self._validate_record_id(record_id)
        return self._confined(self._dir / f"{record_id}{str_suffix}")

    @staticmethod
    def _validate_record_id(record_id: str) -> None:
        """Raise unless ``record_id`` is ``{kebab-name}_{YYYYMMDD}_{HHMMSS}_{sha8}``.

        Parameters
        ----------
        record_id : str
            Artifact identifier from the caller.

        Raises
        ------
        ValueError
            If it is not a full match of the documented shape. That shape has no path
            separator, so a match is a single filename component.
        """
        if not _RE_RECORD_ID.fullmatch(record_id):
            raise ValueError(f"Invalid record_id format: {record_id!r}")

    def _confined(self, path_candidate: Path) -> Path:
        """Return ``path_candidate`` when it resolves inside the store directory.

        Defense in depth behind the id shape check: it catches a symlink inside the store
        that points elsewhere, which no string check on the id can see.

        Parameters
        ----------
        path_candidate : Path
            Path built from a validated id.

        Returns
        -------
        Path
            The same path.

        Raises
        ------
        ValueError
            If it resolves outside the store directory.
        """
        if not path_candidate.resolve().is_relative_to(self._dir.resolve()):
            raise ValueError(f"Path escapes the artifact store: {str(path_candidate)!r}")
        return path_candidate

    def _to_bytes(self, record: Record) -> bytes:
        """Serialize a record to compressed joblib bytes.

        Parameters
        ----------
        record : Record
            Data to serialize.

        Returns
        -------
        bytes
            Compressed serialized bytes.
        """
        buf = io.BytesIO()
        joblib.dump(record, buf, compress=self._compress)
        return buf.getvalue()

    def _verify(self, *, record_id: str, bytes_data: bytes) -> None:
        """Run all three integrity checks and raise on the first failure.

        Parameters
        ----------
        record_id : str
            Artifact identifier, used to extract expected hash and timestamp.
        bytes_data : bytes
            Raw bytes read from the artifact file.

        Raises
        ------
        ValueError
            If record_id format is invalid, SHA256 prefix mismatches,
            ``_saved_at`` metadata mismatches, or HMAC verification fails.
        """
        self._validate_record_id(record_id)
        self._check_sha256(record_id=record_id, bytes_data=bytes_data)
        self._check_hmac(record_id=record_id, bytes_data=bytes_data)
        self._check_saved_at(record_id=record_id, bytes_data=bytes_data)

    @staticmethod
    def _id_parts(record_id: str) -> list[str]:
        """Split a validated ``record_id`` into name, date, time and hash.

        Parameters
        ----------
        record_id : str
            Identifier that already passed ``_validate_record_id``.

        Returns
        -------
        list of str
            ``_INT_RECORD_ID_PARTS`` pieces, split on the last separators so the
            count and the format cannot drift apart.
        """
        return record_id.rsplit("_", _INT_RECORD_ID_PARTS - 1)

    def _check_sha256(self, *, record_id: str, bytes_data: bytes) -> None:
        """Raise unless the id's hash segment is the SHA-256 prefix of ``bytes_data``.

        Parameters
        ----------
        record_id : str
            Validated artifact identifier.
        bytes_data : bytes
            Raw bytes read from the artifact file.

        Raises
        ------
        ValueError
            If the prefix differs.
        """
        if self._id_parts(record_id)[-1] != hashlib.sha256(bytes_data).hexdigest()[:8]:
            raise ValueError(
                f"SHA256 prefix mismatch for {record_id!r} — file may be corrupted or substituted"
            )

    def _check_hmac(self, *, record_id: str, bytes_data: bytes) -> None:
        """Verify the ``.sig`` sidecar when a ``secret_key`` is configured.

        Parameters
        ----------
        record_id : str
            Validated artifact identifier.
        bytes_data : bytes
            Raw bytes read from the artifact file.

        Raises
        ------
        ValueError
            If the sidecar is missing or does not match.
        """
        if not self._key:
            return
        self._check_signature(bytes_key=self._key, record_id=record_id, bytes_data=bytes_data)

    def _check_signature(self, *, bytes_key: bytes, record_id: str, bytes_data: bytes) -> None:
        """Raise unless the stored signature equals the HMAC of ``bytes_data``.

        Parameters
        ----------
        bytes_key : bytes
            The configured ``secret_key``.
        record_id : str
            Validated artifact identifier.
        bytes_data : bytes
            Raw bytes read from the artifact file.

        Raises
        ------
        ValueError
            If the sidecar is missing or does not match.
        """
        bytes_sig_actual = hmac.new(bytes_key, bytes_data, hashlib.sha256).digest()
        if not hmac.compare_digest(self._stored_signature(record_id), bytes_sig_actual):
            raise ValueError(f"HMAC verification failed for {record_id!r} — file may be tampered")

    def _stored_signature(self, record_id: str) -> bytes:
        """Read the ``.sig`` sidecar of an artifact.

        Parameters
        ----------
        record_id : str
            Validated artifact identifier.

        Returns
        -------
        bytes
            The stored signature.

        Raises
        ------
        ValueError
            If the sidecar does not exist.
        """
        path_sig = self._artifact_path(record_id=record_id, str_suffix=".sig")
        if not path_sig.exists():
            raise ValueError(f"HMAC signature missing for {record_id!r}")
        return path_sig.read_bytes()

    def _check_saved_at(self, *, record_id: str, bytes_data: bytes) -> None:
        """Raise unless the payload's ``_saved_at`` equals the id's timestamp segment.

        Parameters
        ----------
        record_id : str
            Validated artifact identifier.
        bytes_data : bytes
            Raw bytes read from the artifact file.

        Raises
        ------
        ValueError
            If the metadata differs from the id.
        """
        list_parts = self._id_parts(record_id)
        str_ts_expected = f"{list_parts[-3]}_{list_parts[-2]}"
        if joblib.load(io.BytesIO(bytes_data)).get("_saved_at") != str_ts_expected:  # noqa: S301
            raise ValueError(
                f"_saved_at metadata mismatch for {record_id!r} — content may be tampered"
            )
