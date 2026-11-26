"""Checks that every stored file is where the catalog says, under its exact name, at its stored size.

It changes nothing. The catalog opens read-only and the NAS is only listed, one folder at a time, so it
can run beside a live app. `exists()` can't answer this on a Mac, which finds `a.stl` when asked for
`A.stl` and matches both spellings of an accent. Linux finds neither, so each name is compared with its
folder's listing instead.
"""

import csv
import json
import os
import platform
import sqlite3
import time
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import Any

from desync_archival.db.connection import connect
from desync_archival.db.queries import file_check as queries
from desync_archival.services.paths import name_key, safe_name

# Written into the report, so it reads without this file. The order is the report's order.
PROBLEMS = {
    "folder_missing": "The folder these files should be in isn't there.",
    "file_missing": "No file has this name, even ignoring capitals and accent spelling.",
    "name_differs": "A file is there, but its name differs in capitals or accent spelling. A Mac finds it and Linux doesn't.",
    "not_a_file": "Something with this name is there, but it isn't a file.",
    "size_differs": "The file's size isn't the size the catalog stored.",
    "unreadable": "The folder or file couldn't be read.",
    "catalog_disagrees": "The catalog's own records for this file don't agree.",
    "same_file_twice": "Two catalog records point to one file.",
    "unsafe_name": "A name the app saved that breaks the naming rule added in 1.0.5.",
    "untracked": "A file in a vault folder that the catalog doesn't know.",
}
AREAS = {"mmf": "mmf", "import": "import", "external": "library", "document": "library"}
# Only these follow the naming rule. Linked libraries keep the owner's own names.
MANAGED_AREAS = ("mmf", "import")
# Finder, Windows and SMB clients make these, never the app.
SYSTEM_FILES = {".ds_store", "thumbs.db", "desktop.ini"}
REPORT_COLUMNS = ("problem", "area", "model_id", "file_id", "path", "detail")
REPORT_PREFIX = "file-check-"


class CheckRefused(ValueError):
    """The check couldn't start. Nothing was read from the NAS."""


@dataclass
class Finding:
    problem: str
    area: str
    path: str
    detail: str = ""
    model_id: int | None = None
    file_id: int | None = None


@dataclass
class Stored:
    file_id: int
    model_id: int
    area: str
    path: str
    cleaned: str
    size: int | None
    # The share or library folder this file lives under, so a dropped mount reads as offline.
    root: str


def _shown(name: str) -> str:
    """Escapes what doesn't print plainly, so `u` plus a combining mark and `ü` look different."""
    return name if name.isascii() and name.isprintable() else ascii(name)


def _under(path: str, root: str) -> bool:
    return bool(root) and path.startswith(root.rstrip("/") + "/")


def load(db_path: Path) -> tuple[list[Stored], str]:
    """Reads every stored file's record, and the vault root, from a read-only connection."""
    if not db_path.is_file():
        raise CheckRefused(f"No catalog at {db_path}.")
    conn = connect(db_path, readonly=True)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(queries.SELECT_VAULT_ROOT).fetchone()
        vault_root = str(Path(row[0]).expanduser()) if row and row[0] else ""
        stored = []
        for r in conn.execute(queries.SELECT_STORED_FILES):
            area = AREAS.get(r["source"] or "", "mmf")
            path = r["vault_path"] or r["staging_path"] or ""
            root = (r["library_path"] or "") if area == "library" else vault_root
            stored.append(Stored(
                r["file_id"], r["model_id"], area, path, r["cleaned_filename"] or "", r["actual_bytes"],
                root if _under(path, root) else "",
            ))
    finally:
        conn.close()
    return stored, vault_root


def catalog_findings(stored: list[Stored]) -> list[Finding]:
    """What the catalog alone shows. None of it touches the NAS, so it runs for offline shares too."""
    found = []
    seen: dict[str, Stored] = {}
    for s in stored:
        if not s.path:
            found.append(Finding("catalog_disagrees", s.area, "", "No stored path.", s.model_id, s.file_id))
            continue
        tail = PurePosixPath(s.path).name
        if s.cleaned and s.cleaned != tail:
            found.append(Finding(
                "catalog_disagrees", s.area, s.path,
                f"The catalog names it {_shown(s.cleaned)}, and its path ends in {_shown(tail)}.", s.model_id, s.file_id,
            ))
        key = name_key(s.path)
        if key in seen:
            found.append(Finding("same_file_twice", s.area, s.path, f"File #{seen[key].file_id} points here too.", s.model_id, s.file_id))
        else:
            seen[key] = s
        if s.area in MANAGED_AREAS:
            # Only what the app named. The vault root's own path is the owner's choice.
            relative = s.path[len(s.root):] if s.root else tail
            renames = [f"{_shown(p)} would be {_shown(safe_name(p))}" for p in PurePosixPath(relative.strip("/")).parts if safe_name(p) != p]
            if renames:
                found.append(Finding("unsafe_name", s.area, s.path, "; ".join(renames), s.model_id, s.file_id))
    return found


def _difference(name: str, near: list[str]) -> str:
    parts = []
    for disk in near:
        kinds = []
        if unicodedata.normalize("NFC", name) != unicodedata.normalize("NFC", disk):
            kinds.append("capitals")
        if unicodedata.is_normalized("NFC", name) != unicodedata.is_normalized("NFC", disk):
            kinds.append("accent spelling")
        parts.append(f"on disk as {_shown(disk)}, which differs in {' and '.join(kinds) or 'spelling'}")
    return f"Catalog has {_shown(name)}; " + "; ".join(parts) + "."


def folder_findings(folder: str, rows: list[Stored]) -> list[Finding]:
    """Lists one folder once and compares every stored name in it with the listing."""
    area = rows[0].area
    models = {s.model_id for s in rows}
    model_id = rows[0].model_id if len(models) == 1 else None
    try:
        with os.scandir(folder) as listing:
            entries = {entry.name: entry for entry in listing}
    except (FileNotFoundError, NotADirectoryError):
        return [Finding("folder_missing", area, folder, f"{len(rows)} stored files are recorded here.", model_id)]
    except OSError as e:
        return [Finding("unreadable", area, folder, str(e), model_id)]

    by_key: dict[str, list[str]] = defaultdict(list)
    for name in entries:
        by_key[name_key(name)].append(name)
    found, accounted = [], set()
    for s in rows:
        name = PurePosixPath(s.path).name
        entry = entries.get(name)
        if entry is None:
            near = by_key.get(name_key(name), [])
            accounted.update(near)
            if near:
                found.append(Finding("name_differs", s.area, s.path, _difference(name, near), s.model_id, s.file_id))
            else:
                found.append(Finding("file_missing", s.area, s.path, "", s.model_id, s.file_id))
            continue
        accounted.add(name)
        try:
            if not entry.is_file():
                found.append(Finding("not_a_file", s.area, s.path, "", s.model_id, s.file_id))
                continue
            size = entry.stat().st_size
        except OSError as e:
            found.append(Finding("unreadable", s.area, s.path, str(e), s.model_id, s.file_id))
            continue
        if s.size is not None and size != s.size:
            found.append(Finding(
                "size_differs", s.area, s.path, f"{size:,} bytes on disk, {s.size:,} in the catalog.", s.model_id, s.file_id,
            ))

    # A linked library holds the owner's own files, most of which the catalog never records.
    if area in MANAGED_AREAS:
        for name, entry in sorted(entries.items()):
            if name in accounted or name.lower() in SYSTEM_FILES or name.startswith("._"):
                continue
            try:
                if entry.is_file():
                    found.append(Finding("untracked", area, f"{folder}/{name}", "", model_id))
            except OSError:
                continue
    return found


class _Roots:
    """Remembers whether each share or library folder is there, so a dropped mount costs one look."""

    def __init__(self) -> None:
        self._known: dict[str, bool] = {}

    def online(self, root: str) -> bool:
        if root not in self._known:
            self._known[root] = Path(root).is_dir()
        return self._known[root]


def _by_folder(stored: list[Stored], roots: _Roots) -> tuple[dict[str, list[Stored]], list[Stored]]:
    folders: dict[str, list[Stored]] = defaultdict(list)
    offline = []
    for s in stored:
        if not s.path:
            continue
        if s.root and not roots.online(s.root):
            offline.append(s)
            continue
        folders[str(PurePosixPath(s.path).parent)].append(s)
    return folders, offline


def _version() -> str:
    try:
        return metadata.version("desync-archival")
    except metadata.PackageNotFoundError:
        return "unknown"


def check(
    db_path: Path, include_library: bool = True, progress: Callable[[int, int], None] = lambda _done, _total: None,
) -> dict[str, Any]:
    """Checks every stored file and returns the report. Writes nothing anywhere.

    Raises:
        CheckRefused: There's no catalog to check.
    """
    started, started_at = time.monotonic(), datetime.now().isoformat(timespec="seconds")
    stored, vault_root = load(db_path)
    if not include_library:
        stored = [s for s in stored if s.area != "library"]
    findings = catalog_findings(stored)

    folders, offline = _by_folder(stored, _Roots())
    disk: dict[str, list[Finding]] = {}
    for done, folder in enumerate(sorted(folders), 1):
        disk[folder] = folder_findings(folder, folders[folder])
        progress(done, len(folders))

    # A second look at each folder with a problem, from a fresh read of the catalog, because the app may
    # have moved, added or deleted a file while this ran. What's still wrong is real.
    flagged = [folder for folder, found in disk.items() if found]
    if flagged:
        fresh = load(db_path)[0]
        fresh_folders, fresh_offline = _by_folder(fresh if include_library else [s for s in fresh if s.area != "library"], _Roots())
        went_offline = {s.root for s in fresh_offline}
        for folder in flagged:
            rows = fresh_folders.get(folder)
            disk[folder] = folder_findings(folder, rows) if rows else []
            if not rows:
                # Gone from the catalog, or its share dropped since the first look.
                gone = folders.pop(folder)
                offline.extend(s for s in gone if s.root in went_offline)

    for found in disk.values():
        findings.extend(found)
    order = list(PROBLEMS)
    findings.sort(key=lambda f: (order.index(f.problem), f.path))

    counts = Counter(f.problem for f in findings)
    checked = [s for rows in folders.values() for s in rows]
    bad_files = {f.file_id for f in findings if f.file_id is not None and f.problem not in ("unsafe_name",)}
    bad_folders = {f.path for f in findings if f.file_id is None and f.problem in ("folder_missing", "unreadable")}
    ok = sum(1 for s in checked if s.file_id not in bad_files and str(PurePosixPath(s.path).parent) not in bad_folders)

    notes = []
    if offline:
        notes.append("Files on a share or library that was offline were skipped, not counted as missing.")
    if not include_library:
        notes.append("Linked libraries were left out with --skip-library.")
    if platform.system() == "Darwin" and counts.get("name_differs"):
        notes.append(
            "On a Mac, a name that differs only in accent spelling can come from how macOS reads the share. "
            "Check it from Linux before acting on it. A difference in capitals is real either way."
        )
    return {
        "tool": "dbtool check-files",
        "app_version": _version(),
        "platform": platform.system(),
        "started_at": started_at,
        "seconds": round(time.monotonic() - started, 1),
        "catalog": str(db_path),
        "vault_root": vault_root,
        "library_checked": include_library,
        "summary": {
            "stored_files": len(stored),
            "checked": len(checked),
            "ok": ok,
            "folders_listed": len(folders),
            "skipped_offline": len(offline),
            "problems": {problem: counts[problem] for problem in order if counts[problem]},
        },
        "offline_roots": sorted({s.root for s in offline}),
        "problem_meanings": {problem: PROBLEMS[problem] for problem in order if counts[problem]},
        "notes": notes,
        "findings": [asdict(f) for f in findings],
    }


def write_report(result: dict[str, Any], folder: Path) -> tuple[Path, Path]:
    """Writes the report as JSON, for sending back, and as CSV, for a spreadsheet."""
    folder.mkdir(parents=True, exist_ok=True)
    stem = folder / f"{REPORT_PREFIX}{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    json_path, csv_path = stem.with_suffix(".json"), stem.with_suffix(".csv")
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    # utf-8-sig so Excel and Numbers show accents rather than guessing the encoding.
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=REPORT_COLUMNS)
        writer.writeheader()
        for finding in result["findings"]:
            writer.writerow({column: finding[column] for column in REPORT_COLUMNS})
    return json_path, csv_path


def describe(result: dict[str, Any], json_path: Path, csv_path: Path) -> str:
    summary = result["summary"]
    lines = [
        (f"checked {summary['checked']:,} of {summary['stored_files']:,} stored files, "
         f"in {summary['folders_listed']:,} folders, in {result['seconds']:,} s"),
        f"ok: {summary['ok']:,}",
        f"skipped, offline: {summary['skipped_offline']:,}" + (f" ({', '.join(result['offline_roots'])})" if result["offline_roots"] else ""),
    ]
    if summary["problems"]:
        lines.append("problems:")
        lines.extend(f"  {problem}: {count:,}" for problem, count in summary["problems"].items())
    else:
        lines.append("problems: none")
    lines.extend(f"note: {note}" for note in result["notes"])
    lines.append(f"report: {json_path}")
    lines.append(f"        {csv_path}")
    return "\n".join(lines)
