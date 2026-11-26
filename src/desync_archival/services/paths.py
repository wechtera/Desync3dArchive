"""Path name rules shared across the app."""

import re
import shutil
import time
import unicodedata
from collections import defaultdict
from pathlib import Path, PurePosixPath

# Fixed on purpose: ad-hoc imports always sit here under the vault root, with no setting to move them.
IMPORT_FOLDER = "ad-hoc"
# Hidden on purpose, and fixed for the same reason.
PENDING_DELETION_FOLDER = ".Pending-Deletion"
# Whatever a slicer or a mesh tool opens. Exports and archive peeks go by this list.
MODEL_EXTENSIONS = {".stl", ".obj", ".lys", ".ctb", ".ags", ".3mf", ".chitubox", ".prusa"}
# What a library scan records, and what the resolver groups. Widening either adds files to the
# catalog on the next scan.
SCANNED_EXTENSIONS = {".stl", ".obj", ".3mf", ".lys", ".ctb", ".chitubox", ".zip", ".rar", ".7z"}
GROUPED_EXTENSIONS = (".stl", ".lys", ".ctb", ".chitubox", ".obj", ".3mf")
# Past this a work folder is a crash's leftover. No import or export runs this long.
LEFTOVER_AGE_SECONDS = 86400
# Slicer projects only exist once supports are placed.
SUPPORTED_PROJECT_EXTENSIONS = (".lys", ".ctb", ".ags", ".chitubox", ".prusa")
_UNSUPPORTED_WORDS = re.compile(r"(?:un|non?|not)[_\- ]?sup+ort", re.IGNORECASE)
# Doubled p allowed because Presuported ships in real packs. Lychee and ready-to-slice exports are always supported.
_SUPPORTED_WORDS = re.compile(r"sup+orted|with[_\- ]supports|support stls|lychee|readytoslice", re.IGNORECASE)
# What Windows refuses in a name. macOS and Linux take all but `/`, so MMF and a Mac or Linux folder can
# hand us any of them, and a Windows or Linux client then sees the name mangled or can't open it.
_REFUSED_CHARACTERS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
# Device names Windows reserves whatever the case or extension, so `con.stl` can't exist there.
_DEVICE_NAMES = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])", re.IGNORECASE)
# Well under the 255 bytes that ext4, NTFS and APFS all allow, so `_<file id>` or `_2` still fits.
MAX_NAME_BYTES = 200
# A longer "extension" is a dot inside a name, such as `Vol. 2 Heroes`, and can be cut like the rest.
_KEPT_SUFFIX_BYTES = 16
MAX_SEGMENT_CHARACTERS = 150


def _cut_to_bytes(text: str, limit: int) -> str:
    return text.encode()[:max(limit, 0)].decode(errors="ignore")


def safe_name(name: str, fallback: str = "unnamed") -> str:
    """The name a file or folder takes when the app saves it, so Windows, Linux and macOS can all open it.

    Letters in any language, spaces, brackets and punctuation stay. Only what one of them refuses changes.
    """
    # NFC because a Mac can hand names back decomposed, as its scan of the linked library did for
    # 1,052 paths, and Linux compares bytes, so one name spelled two ways is two files there.
    clean = _REFUSED_CHARACTERS.sub("_", unicodedata.normalize("NFC", str(name)))
    # Windows drops a trailing dot or space, so the name it asks for isn't the one stored.
    clean = clean.lstrip(" ").rstrip(". ")
    stem = clean.split(".", 1)[0].rstrip(" ")
    if _DEVICE_NAMES.fullmatch(stem):
        clean = f"{stem}_{clean[len(stem):]}"
    if len(clean.encode()) > MAX_NAME_BYTES:
        dot = clean.rfind(".")
        suffix = clean[dot:] if 0 < dot and len(clean[dot:].encode()) <= _KEPT_SUFFIX_BYTES else ""
        clean = _cut_to_bytes(clean[:len(clean) - len(suffix)], MAX_NAME_BYTES - len(suffix.encode())).rstrip(". ") + suffix
    return clean or fallback


def name_key(name: str) -> str:
    """What two names have to share to be one file on the NAS, which ignores capitals and accent spelling."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", name).casefold())


def numbered_name(name: str, taken: set[str]) -> str:
    """Adds `_2`, `_3` and on until no name in taken matches, and records the result.

    taken holds name_key() of each name already used in the folder.
    """
    path = PurePosixPath(name)
    candidate, number = name, 2
    while name_key(candidate) in taken:
        candidate = f"{path.stem}_{number}{path.suffix}"
        number += 1
    taken.add(name_key(candidate))
    return candidate


def safe_relative_paths(relative_paths: list[str]) -> list[str]:
    """Applies safe_name to every part of each path, keeping the folder layout and every file apart.

    A folder keeps one new name for all its files. Two parts that become one name in a folder, such as
    `A:B` beside `A_B`, or `Big` beside `big` from a Linux source, are numbered apart, or the second
    copy would land on the first.
    """
    taken: dict[str, set[str]] = defaultdict(set)
    renamed: dict[tuple[str, str], str] = {}
    result = []
    for relative in relative_paths:
        parent = ""
        for part in PurePosixPath(relative.replace("\\", "/")).parts:
            key = (parent, part)
            if key not in renamed:
                renamed[key] = numbered_name(safe_name(part), taken[parent])
            parent = f"{parent}/{renamed[key]}" if parent else renamed[key]
        result.append(parent)
    return result


def sanitize_folder_name(name: str) -> str:
    """Keeps a name readable for an export folder, removing only what a filesystem refuses."""
    if not name:
        return "Unknown"
    return safe_name(re.sub(r"\s+", " ", str(name)).strip(), "Unknown")


def sanitize_title(name: str) -> str:
    """Turns a file name into a display title."""
    if not name:
        return "Untitled Model"
    clean = re.sub(r"^[0-9]+[_\-\s]+", "", name)
    clean = clean.replace("_", " ").strip()
    return clean or name


def sanitize_segment(name: str) -> str:
    """Replaces spaces and special characters with single underscores. Vault paths are built from this."""
    if not name:
        return "unknown"
    clean = re.sub(r"[^a-zA-Z0-9_\-]+", "_", str(name))
    clean = re.sub(r"_+", "_", clean)
    # The cap sits well above the longest MMF name in the catalog on 2026-11-25, 92 characters once
    # cleaned. Lower it past that and the path drift scan reports those folders as misplaced.
    clean = clean.strip("_")[:MAX_SEGMENT_CHARACTERS].strip("_")
    if _DEVICE_NAMES.fullmatch(clean):
        clean = f"{clean}_"
    return clean or "unknown"


def sweep_leftovers(parent: Path, pattern: str) -> None:
    """Removes the work folders a crash left, which no cleanup path or audit would ever reach."""
    if not parent.is_dir():
        return
    cutoff = time.time() - LEFTOVER_AGE_SECONDS
    for folder in parent.glob(pattern):
        if folder.is_dir() and not folder.is_symlink() and folder.stat().st_mtime < cutoff:
            shutil.rmtree(folder, ignore_errors=True)


def says_unsupported(path_text: str) -> bool:
    return bool(_UNSUPPORTED_WORDS.search(path_text))


def is_supported(path_text: str) -> bool:
    """One rule for pre-supported files, read from a bare name or a full path."""
    if Path(path_text).suffix.lower() in SUPPORTED_PROJECT_EXTENSIONS:
        return True
    # Removed first because `unsupported` contains `supported`.
    return bool(_SUPPORTED_WORDS.search(_UNSUPPORTED_WORDS.sub("", path_text)))


def stored_filename(filename: str) -> str:
    """The name a downloaded file takes on disk, with MMF's numeric prefix removed."""
    # The name comes from MMF, so it can't be trusted to stay inside the model's folder.
    base = Path(str(filename).replace("\\", "/")).name
    if base in ("", ".", ".."):
        raise ValueError(f"Unusable file name: {filename!r}")
    cleaned = re.sub(r"^[0-9]+[_\-\s]+", "", base)
    # `12_.stl` would clean down to a hidden file with no name.
    return safe_name(base if not cleaned or cleaned.startswith(".") else cleaned)


def distinct_filename(name: str, file_id: int, taken: set[str]) -> str:
    """Adds the file ID when another file in the model already has this name, and records the result.

    taken holds name_key() of each name already used, because the NAS share treats `A.stl` and `a.stl`,
    and both spellings of an accent, as one file.
    """
    while name_key(name) in taken:
        path = Path(name)
        name = f"{path.stem}_{file_id}{path.suffix}"
    taken.add(name_key(name))
    return name
