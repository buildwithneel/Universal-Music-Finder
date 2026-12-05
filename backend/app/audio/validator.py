"""Media format, MIME type, and file-content signature validation."""

from collections.abc import Callable
from dataclasses import dataclass

from app.core.exceptions import ValidationException
from app.utils.file_handler import extract_file_extension, sanitize_filename

_MP4_AUDIO_BRANDS = {b"M4A ", b"M4B ", b"mp42", b"isom", b"iso2", b"aac "}
_QUICKTIME_ATOMS = {b"moov", b"mdat", b"wide", b"free", b"skip"}


@dataclass(frozen=True)
class MediaFormatSpec:
    """Validation specification for a supported audio or video format."""

    extension: str
    media_type: str
    allowed_mimes: frozenset[str]
    signature_checker: Callable[[bytes], bool]


def _is_mp3(header: bytes) -> bool:
    """Check for ID3v2 tag or valid MPEG-1/2/2.5 audio frame sync."""
    if header.startswith(b"ID3"):
        return True
    if len(header) < 2:
        return False
    b0, b1 = header[0], header[1]
    return b0 == 0xFF and (b1 & 0xE0) == 0xE0 and (b1 & 0x18) != 0x08 and (b1 & 0x06) != 0x00


def _is_wav(header: bytes) -> bool:
    """Check for RIFF...WAVE header."""
    return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE"


def _is_m4a(header: bytes) -> bool:
    """Check for ISO BMFF ftyp box compatible with M4A audio."""
    return (
        len(header) >= 12
        and header[4:8] == b"ftyp"
        and header[8:12] in _MP4_AUDIO_BRANDS
    )


def _is_aac(header: bytes) -> bool:
    """Check for ADTS, ADIF, or MP4-wrapped AAC header."""
    if header.startswith(b"ADIF"):
        return True
    if len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xF6) == 0xF0:
        return True
    return len(header) >= 12 and header[4:8] == b"ftyp"


def _is_flac(header: bytes) -> bool:
    """Check for fLaC stream marker."""
    return header.startswith(b"fLaC")


def _is_ogg(header: bytes) -> bool:
    """Check for OggS container capture pattern."""
    return header.startswith(b"OggS")


def _is_mp4(header: bytes) -> bool:
    """Check for ISO BMFF ftyp box for MP4 video (excluding pure QuickTime qt)."""
    return len(header) >= 12 and header[4:8] == b"ftyp" and header[8:12] != b"qt  "


def _is_mov(header: bytes) -> bool:
    """Check for QuickTime MOV ftyp/qt or classic QuickTime atoms."""
    if len(header) < 8:
        return False
    if len(header) >= 12 and header[4:8] == b"ftyp" and header[8:12] == b"qt  ":
        return True
    return header[4:8] in _QUICKTIME_ATOMS


def _is_mkv(header: bytes) -> bool:
    """Check for EBML header without a WebM doctype marker."""
    if not header.startswith(b"\x1a\x45\xdf\xa3"):
        return False
    return b"webm" not in header[:64].lower()


def _is_webm(header: bytes) -> bool:
    """Check for EBML header without a Matroska-only doctype marker."""
    if not header.startswith(b"\x1a\x45\xdf\xa3"):
        return False
    return b"matroska" not in header[:64].lower()


SUPPORTED_MEDIA_FORMATS: dict[str, MediaFormatSpec] = {
    ".mp3": MediaFormatSpec(
        extension=".mp3",
        media_type="audio",
        allowed_mimes=frozenset({"audio/mpeg", "audio/mp3"}),
        signature_checker=_is_mp3,
    ),
    ".wav": MediaFormatSpec(
        extension=".wav",
        media_type="audio",
        allowed_mimes=frozenset(
            {"audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"}
        ),
        signature_checker=_is_wav,
    ),
    ".m4a": MediaFormatSpec(
        extension=".m4a",
        media_type="audio",
        allowed_mimes=frozenset(
            {"audio/mp4", "audio/x-m4a", "audio/m4a", "audio/aac"}
        ),
        signature_checker=_is_m4a,
    ),
    ".aac": MediaFormatSpec(
        extension=".aac",
        media_type="audio",
        allowed_mimes=frozenset(
            {"audio/aac", "audio/aacp", "audio/x-aac", "audio/mp4"}
        ),
        signature_checker=_is_aac,
    ),
    ".flac": MediaFormatSpec(
        extension=".flac",
        media_type="audio",
        allowed_mimes=frozenset({"audio/flac", "audio/x-flac"}),
        signature_checker=_is_flac,
    ),
    ".ogg": MediaFormatSpec(
        extension=".ogg",
        media_type="audio",
        allowed_mimes=frozenset(
            {"audio/ogg", "application/ogg", "audio/vorbis", "audio/opus"}
        ),
        signature_checker=_is_ogg,
    ),
    ".mp4": MediaFormatSpec(
        extension=".mp4",
        media_type="video",
        allowed_mimes=frozenset({"video/mp4", "application/mp4"}),
        signature_checker=_is_mp4,
    ),
    ".mov": MediaFormatSpec(
        extension=".mov",
        media_type="video",
        allowed_mimes=frozenset({"video/quicktime"}),
        signature_checker=_is_mov,
    ),
    ".mkv": MediaFormatSpec(
        extension=".mkv",
        media_type="video",
        allowed_mimes=frozenset(
            {"video/x-matroska", "video/matroska", "application/x-matroska"}
        ),
        signature_checker=_is_mkv,
    ),
    ".webm": MediaFormatSpec(
        extension=".webm",
        media_type="video",
        allowed_mimes=frozenset({"video/webm", "audio/webm"}),
        signature_checker=_is_webm,
    ),
}

SUPPORTED_EXTENSIONS_DISPLAY = ", ".join(sorted(SUPPORTED_MEDIA_FORMATS.keys()))


@dataclass(frozen=True)
class ValidatedUploadMetadata:
    """Validated metadata derived from an incoming upload's filename and MIME type."""

    sanitized_filename: str
    spec: MediaFormatSpec
    mime_type: str


def validate_upload_metadata(
    *,
    filename: str | None,
    content_type: str | None,
) -> ValidatedUploadMetadata:
    """Validate file extension and declared MIME type before reading file content."""
    if not filename or not filename.strip():
        raise ValidationException(
            message="Filename is required",
            error_code="INVALID_FILENAME",
        )

    extension = extract_file_extension(filename)
    spec = SUPPORTED_MEDIA_FORMATS.get(extension)
    if spec is None:
        raise ValidationException(
            message=(
                f"Unsupported file extension '{extension or '(none)'}'. "
                f"Supported extensions: {SUPPORTED_EXTENSIONS_DISPLAY}"
            ),
            error_code="UNSUPPORTED_MEDIA_FORMAT",
        )

    normalized_mime = (
        content_type.split(";", 1)[0].strip().lower() if content_type else ""
    )
    if not normalized_mime or normalized_mime not in spec.allowed_mimes:
        raise ValidationException(
            message=(
                f"Invalid MIME type '{normalized_mime or '(missing)'}' for "
                f"{spec.extension} files"
            ),
            error_code="INVALID_MIME_TYPE",
        )

    return ValidatedUploadMetadata(
        sanitized_filename=sanitize_filename(filename),
        spec=spec,
        mime_type=normalized_mime,
    )


def validate_file_signature(header_bytes: bytes, spec: MediaFormatSpec) -> None:
    """Verify non-empty file content and magic-byte signature for the declared format."""
    if not header_bytes:
        raise ValidationException(
            message="Uploaded file must not be empty",
            error_code="EMPTY_FILE",
        )

    if not spec.signature_checker(header_bytes):
        raise ValidationException(
            message=(
                f"File content does not match a valid {spec.extension} "
                f"({spec.media_type}) signature"
            ),
            error_code="INVALID_FILE_SIGNATURE",
        )
