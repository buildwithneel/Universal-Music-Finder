"""Safe filename sanitization and storage key generation utilities."""

from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import uuid

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_UNSAFE_FILENAME_CHARS_RE = re.compile(r"[^A-Za-z0-9._\- ()\[\]]+")
_MAX_FILENAME_LENGTH = 255


def sanitize_filename(filename: str | None) -> str:
    """Strip path components and unsafe characters from a client-supplied filename."""
    if not filename:
        return "upload"

    # Strip both POSIX and Windows directory components to prevent path traversal
    base_name = PureWindowsPath(PurePosixPath(filename).name).name
    cleaned = _CONTROL_CHARS_RE.sub("", base_name).strip()
    cleaned = _UNSAFE_FILENAME_CHARS_RE.sub("_", cleaned).strip(" .")

    if not cleaned:
        return "upload"

    if len(cleaned) <= _MAX_FILENAME_LENGTH:
        return cleaned

    suffix = PurePosixPath(cleaned).suffix
    if suffix and len(suffix) < _MAX_FILENAME_LENGTH:
        stem_limit = _MAX_FILENAME_LENGTH - len(suffix)
        return f"{cleaned[:stem_limit]}{suffix}"
    return cleaned[:_MAX_FILENAME_LENGTH]


def extract_file_extension(filename: str | None) -> str:
    """Extract a normalized lowercase file extension from a client filename."""
    if not filename:
        return ""
    base_name = PureWindowsPath(PurePosixPath(filename).name).name
    return PurePosixPath(base_name).suffix.lower()


def generate_storage_key(
    *,
    user_id: uuid.UUID,
    media_type: str,
    extension: str,
) -> str:
    """Generate an isolated UUID-based relative storage key (never using user input)."""
    normalized_ext = extension.lower() if extension.startswith(".") else f".{extension.lower()}"
    return f"{media_type}/{user_id.hex}/{uuid.uuid4().hex}{normalized_ext}"


def generate_processed_storage_key(
    *,
    user_id: uuid.UUID,
    media_id: uuid.UUID,
) -> str:
    """Generate a deterministic relative storage key for processed 16 kHz mono WAV output."""
    return f"processed/{user_id.hex}/{media_id.hex}.wav"


def generate_preprocessed_storage_key(
    *,
    user_id: uuid.UUID,
    media_id: uuid.UUID,
) -> str:
    """Generate a deterministic relative storage key for DSP-preprocessed WAV output."""
    return f"preprocessed/{user_id.hex}/{media_id.hex}.wav"


class TemporaryProcessingWorkspace:
    """Context manager creating a unique temp directory and guaranteeing cleanup."""

    def __init__(self, base_temp_dir: Path | str) -> None:
        self.base_temp_dir = Path(base_temp_dir).resolve()
        self.workspace_dir = self.base_temp_dir / uuid.uuid4().hex

    def __enter__(self) -> Path:
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        return self.workspace_dir

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        shutil.rmtree(self.workspace_dir, ignore_errors=True)
