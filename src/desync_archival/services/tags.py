"""Tags: one list, kept tidy. Imports add to it and people choose from it.

The database triggers in migration 0015 enforce what must hold for every importer. This module is
everything a person does on purpose.
"""

import json
import re
import sqlite3
from collections import defaultdict
from datetime import UTC, datetime
from itertools import combinations
from typing import Any

from desync_archival.db.queries import tags as queries
from desync_archival.services import audit
from desync_archival.services.catalog_levels import clean_tag as clean
from desync_archival.services.logger import log_layer

# Left by splitting titles into words. They match everything, so they find nothing.
JUNK_WORDS = ("a", "an", "and", "at", "by", "for", "in", "of", "on", "the", "to", "with")
# The list under a tag box scrolls, so it can offer more than fit on screen.
SUGGESTION_LIMIT = 50
PAGE_LIMIT = 500
DUPLICATES_KEY = "tag_duplicates_dismissed"
# Below this, one letter off is usually another word: elf and elk, mage and maze.
TYPO_MIN_LETTERS = 6
# Below this, an s makes another word more often than a plural.
PLURAL_MIN_LETTERS = 3
SAME_LETTERS, PLURAL, ONE_LETTER = "same letters", "plural", "one letter off"


class TagRefused(ValueError):
    """The tag change wasn't made. The message is shown to the user."""


def _existing(conn: sqlite3.Connection, name: str) -> str:
    row = conn.execute(queries.SELECT_TAG, (name,)).fetchone()
    if not row or row[1]:
        raise TagRefused(f"'{name}' isn't a tag yet. Create it on the Tags page first.")
    return name


def listing(conn: sqlite3.Connection, search: str = "", limit: int = PAGE_LIMIT) -> dict[str, Any]:
    rows = conn.execute(queries.SELECT_TAGS, (f"%{clean(search)}%", limit)).fetchall()
    return {"tags": [{"name": r[0], "uses": r[1]} for r in rows], "total": conn.execute(queries.COUNT_TAGS).fetchone()[0]}


def hints(conn: sqlite3.Connection, search: str, limit: int = SUGGESTION_LIMIT) -> dict[str, Any]:
    """The tags someone typing probably means: the exact one, then those it starts, then the rest.

    Each group is ordered by use, so `dungeons` (552) comes before the typo `dungeonos` (1).
    """
    text = clean(search)
    # Escaped, so a typed % or _ is a character and not a wildcard.
    like = re.sub(r"([\\%_])", r"\\\1", text)
    rows = conn.execute(queries.SELECT_TAG_HINTS, (f"%{like}%", text, f"{like}%", limit)).fetchall() if text else []
    return {"tags": [{"name": r[0], "uses": r[1]} for r in rows], "total": conn.execute(queries.COUNT_TAGS).fetchone()[0]}


def create(conn: sqlite3.Connection, name: str) -> str:
    """Creates a tag, or brings back a blocked or merged one as a tag of its own.

    Raises:
        TagRefused: The tag change wasn't made.
    """
    tag = clean(name)
    if not tag:
        raise TagRefused("A tag needs a name.")
    with conn:
        conn.execute(queries.INSERT_TAG, (tag,))
        conn.execute(queries.UNBLOCK_TAG, (tag,))
        # Creating a merged spelling means wanting it back, so scans keep it from now on.
        conn.execute(queries.DELETE_TAG_MERGE, (tag,))
    return tag


def rename(conn: sqlite3.Connection, old: str, new: str) -> str:
    """Also how two tags merge: rename dnd to d&d, and the repeats fall away."""
    target = clean(new)
    if not target:
        raise TagRefused("A tag needs a name.")
    if target == old:
        return target
    with conn:
        conn.execute(queries.INSERT_TAG, (target,))
        conn.execute(queries.UNBLOCK_TAG, (target,))
        # Before the copy: a target still listed as merged would send its own copies elsewhere.
        conn.execute(queries.DELETE_TAG_MERGE, (target,))
        conn.execute(queries.COPY_COLLECTION_TAG, (target, old))
        conn.execute(queries.COPY_MODEL_TAG, (target, old))
        conn.execute(queries.DELETE_COLLECTION_TAG_EVERYWHERE, (old,))
        conn.execute(queries.DELETE_MODEL_TAG_EVERYWHERE, (old,))
        # Blocked, so the old spelling no longer shows as a tag, and remembered, so a scan that
        # brings it in again writes the target instead (0019's trigger).
        conn.execute(queries.BLOCK_TAG, (old,))
        conn.execute(queries.INSERT_TAG_MERGE, (old, target))
        conn.execute(queries.REPOINT_TAG_MERGES, (target, old))
    log_layer("storage", 20, f"Tag {old} renamed to {target}")
    return target


def delete(conn: sqlite3.Connection, name: str) -> None:
    """Blocks a tag and removes it everywhere, so imports can't bring it back."""
    with conn:
        conn.execute(queries.BLOCK_TAG, (name,))
        conn.execute(queries.DELETE_COLLECTION_TAG_EVERYWHERE, (name,))
        conn.execute(queries.DELETE_MODEL_TAG_EVERYWHERE, (name,))
    log_layer("storage", 20, f"Tag {name} deleted")


def add_to_model(conn: sqlite3.Connection, model_id: int, name: str) -> None:
    """Adds an existing tag and clears any removal record."""
    tag = _existing(conn, clean(name))
    with conn:
        conn.execute(queries.INSERT_MODEL_TAG, (model_id, tag))
        for (collection_id,) in conn.execute(queries.SELECT_MODEL_COLLECTIONS, (model_id,)).fetchall():
            conn.execute(queries.DELETE_REMOVED_TAG, (collection_id, tag))


def add_to_group(conn: sqlite3.Connection, group_id: int, name: str) -> int:
    members = [r[0] for r in conn.execute(queries.SELECT_GROUP_MEMBERS, (group_id,)).fetchall()]
    for model_id in members:
        add_to_model(conn, model_id, name)
    return len(members)


def remove_from_model(conn: sqlite3.Connection, model_id: int, name: str) -> None:
    """A model shows its collections' tags too, so taking one off has to reach them."""
    with conn:
        conn.execute(queries.DELETE_MODEL_TAG, (model_id, name))
        for (collection_id,) in conn.execute(queries.SELECT_MODEL_COLLECTIONS, (model_id,)).fetchall():
            conn.execute(queries.DELETE_COLLECTION_TAG, (collection_id, name))
            conn.execute(queries.INSERT_REMOVED_TAG, (collection_id, name))


def clean_up(conn: sqlite3.Connection) -> dict[str, int]:
    """One-off tidy: dashes for spaces, and the word-split junk gone for good."""
    every = [r[0] for r in conn.execute(queries.SELECT_ALL_USED_TAGS).fetchall()]
    junk = {t for t in every if t in JUNK_WORDS or len(t) < 2 or not any(c.isalpha() for c in t)}
    respell = [t for t in every if t not in junk and clean(t) != t]
    for tag in respell:
        rename(conn, tag, tag)
    for tag in junk:
        delete(conn, tag)
    # The list was filled before these spellings were settled, so it can hold names nothing uses.
    stale = [r[0] for r in conn.execute(queries.SELECT_UNBLOCKED_TAG_NAMES).fetchall() if clean(r[0]) != r[0]]
    with conn:
        conn.executemany(queries.DELETE_TAG, [(name,) for name in stale])
    return {"respelled": len(respell), "junk_removed": len(junk), "stale_names": len(stale)}


def _letters(tag: str) -> set[str]:
    """Spellings that read as one tag: any case or punctuation, and & as `and` or as `n`."""
    lower = tag.lower()
    # `d&d` is `dnd`, and `dungeons&dragons` is `dungeonsanddragons`.
    return {re.sub(r"[\W_]", "", lower.replace("&", word)) for word in ("and", "n")} - {""}


def _one_letter_off(a: str, b: str) -> bool:
    """One letter added, dropped, changed, or two side by side swapped."""
    if abs(len(a) - len(b)) > 1 or a == b:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long = sorted((a, b), key=len)
    i = 0
    while i < len(short) and short[i] == long[i]:
        i += 1
    return short[i:] == long[i + 1:]


def _uses(conn: sqlite3.Connection) -> dict[str, int]:
    counts = {r[0]: 0 for r in conn.execute(queries.SELECT_UNBLOCKED_TAGS)}
    for query in (queries.COUNT_COLLECTION_TAG_USES, queries.COUNT_MODEL_TAG_USES):
        for tag, count in conn.execute(query):
            if tag in counts:
                counts[tag] += count
    return counts


def _dismissed(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    row = conn.execute(queries.SELECT_SETTING, (DUPLICATES_KEY,)).fetchone()
    return json.loads(row[0]) if row and row[0] else []


def _signature(names: list[str]) -> str:
    return "\n".join(sorted(set(names)))


def likely_duplicates(conn: sqlite3.Connection) -> dict[str, Any]:
    """Tags that look like one tag spelled several ways, grouped, with why each pair looks alike.

    Only suggestions: `soldier` and `holder`, or `battle` and `bottle`, are one letter apart too.
    A group set aside with Not duplicates stays hidden until a tag joins or leaves it.
    """
    uses = _uses(conn)
    by_key: dict[str, set[str]] = defaultdict(set)
    for name in uses:
        for key in _letters(name):
            by_key[key].add(name)

    links: dict[frozenset[str], str] = {}

    def link(first: set[str], second: set[str], reason: str) -> None:
        for a in first:
            for b in second:
                if a != b:
                    # The first reason found is the strongest, because the checks run strongest first.
                    links.setdefault(frozenset((a, b)), reason)

    for names in by_key.values():
        link(names, names, SAME_LETTERS)
    for key, names in by_key.items():
        for plural in (f"{key}s", f"{key}es"):
            if len(key) >= PLURAL_MIN_LETTERS and plural in by_key:
                link(names, by_key[plural], PLURAL)
    # Keys sharing a one-letter deletion are the only ones that can be a letter apart, which saves
    # comparing all 13 million pairs of 5,000 tags.
    near: dict[str, set[str]] = defaultdict(set)
    for key in by_key:
        near[key].add(key)
        for i in range(len(key)):
            near[key[:i] + key[i + 1:]].add(key)
    for keys in near.values():
        for a, b in combinations(sorted(keys), 2):
            if min(len(a), len(b)) >= TYPO_MIN_LETTERS and _one_letter_off(a, b):
                link(by_key[a], by_key[b], ONE_LETTER)

    parent = {name: name for name in uses}

    def root(name: str) -> str:
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    for pair in links:
        a, b = sorted(pair)
        parent[root(a)] = root(b)
    members: dict[str, list[str]] = defaultdict(list)
    for name in uses:
        members[root(name)].append(name)

    hidden = {d["signature"] for d in _dismissed(conn)}
    groups = []
    for names in members.values():
        if len(names) < 2:
            continue
        signature = _signature(names)
        if signature in hidden:
            continue
        names.sort(key=lambda n: (-uses[n], n))
        groups.append({
            "signature": signature,
            "tags": [{"name": n, "uses": uses[n]} for n in names],
            "links": sorted(
                ({"a": a, "b": b, "reason": reason} for a, b, reason in ((*sorted(pair), reason) for pair, reason in links.items())
                 if a in names and b in names),
                key=lambda item: (item["a"], item["b"]),
            ),
            "uses": sum(uses[n] for n in names),
        })
    groups.sort(key=lambda g: (-g["uses"], g["signature"]))
    return {"groups": groups, "set_aside": len(hidden), "merged": merged_spellings(conn)}


def merge(conn: sqlite3.Connection, keep: str, names: list[str]) -> dict[str, Any]:
    """Renames each tag to the one kept. Each old spelling is blocked, so a scan can't bring it back.

    Raises:
        TagRefused: Nothing was merged.
    """
    target = _existing(conn, clean(keep))
    others = sorted({clean(n) for n in names} - {target, ""})
    if not others:
        raise TagRefused("Choose at least one tag to merge.")
    # All checked first, so a bad name changes nothing rather than half the group.
    for name in others:
        _existing(conn, name)
    for name in others:
        rename(conn, name, target)
    result = {"kept": target, "merged": others}
    audit.record(conn, "tag_merge", False, result)
    return result


def set_aside(conn: sqlite3.Connection, names: list[str]) -> dict[str, Any]:
    """Not duplicates: hides this exact group from the list."""
    if len(set(names)) < 2:
        raise TagRefused("A group needs at least two tags.")
    signature = _signature(names)
    items = [d for d in _dismissed(conn) if d["signature"] != signature]
    items.append({"signature": signature, "set_aside_at": datetime.now(UTC).isoformat(timespec="seconds")})
    with conn:
        conn.execute(queries.UPSERT_SETTING, (DUPLICATES_KEY, json.dumps(items)))
    result = {"tags": sorted(set(names))}
    audit.record(conn, "tag_duplicates_set_aside", False, result)
    return result


def bring_back(conn: sqlite3.Connection) -> dict[str, Any]:
    """Shows every group set aside with Not duplicates again."""
    count = len(_dismissed(conn))
    with conn:
        conn.execute(queries.UPSERT_SETTING, (DUPLICATES_KEY, "[]"))
    result = {"restored": count}
    audit.record(conn, "tag_duplicates_restore", False, result)
    return result


def merged_spellings(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [{"name": r[0], "merged_into": r[1], "merged_at": r[2]} for r in conn.execute(queries.SELECT_TAG_MERGES)]


def unmerge(conn: sqlite3.Connection, name: str) -> dict[str, Any]:
    """Makes a merged spelling a tag of its own again, for scans from now on.

    Items merged earlier keep the tag they were given, because nothing records which ones they were.

    Raises:
        TagRefused: That spelling isn't merged.
    """
    row = conn.execute(queries.SELECT_TAG_MERGE, (name,)).fetchone()
    if not row:
        raise TagRefused(f"'{name}' isn't a merged spelling.")
    create(conn, name)
    result = {"tag": name, "was_merged_into": row[0]}
    audit.record(conn, "tag_unmerge", False, result)
    return result


def apply_merges(conn: sqlite3.Connection) -> int:
    """Gives anything still tagged with a merged spelling the kept tag. Returns how many tags moved.

    0019's triggers swap each spelling as it's written, so this normally finds nothing. It runs after
    every metadata ingestion anyway, as the safety net for anything written another way.
    """
    with conn:
        for query in (queries.COPY_MERGED_COLLECTION_TAGS, queries.COPY_MERGED_MODEL_TAGS):
            conn.execute(query)
        moved = sum(conn.execute(query).rowcount for query in (queries.DELETE_MERGED_COLLECTION_TAGS, queries.DELETE_MERGED_MODEL_TAGS))
    if moved:
        log_layer("storage", 20, f"Tag merges: {moved} merged spellings swapped for their kept tags")
    return moved

