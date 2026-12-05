"""The ratings given by hand: the order jobs are offered in, and a copy outside the database."""

import hashlib
import json
import os
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from jobranker.store import Store, StoredPosting

# About this many ratings make the set that the ranking is measured against.
TARGET = 200
BACKUP_NAME = "labels.jsonl"


def shuffled(groups: Sequence[StoredPosting]) -> list[StoredPosting]:
    """These jobs in a mixed order that is the same on every call.

    Newest first would fill the set with the jobs of the last days, and any order by a
    verdict or a decision would let the judge or an earlier choice pick what gets rated.
    The order follows a hash of the row number, which knows nothing about the job.
    """
    return sorted(groups, key=lambda stored: hashlib.sha256(str(stored.id).encode()).digest())


def _cases(text: str) -> set[tuple[int, str, str, str]] | None:
    """What identifies each rating in a copy: number, company, title and text.

    None when the copy cannot be read.
    """
    try:
        lines = [json.loads(line) for line in text.splitlines() if line.strip()]
        return {
            (line["case"], line["company"], line["title"], line["description"]) for line in lines
        }
    except (ValueError, KeyError, TypeError):
        return None


def _set_aside(path: Path, now: datetime) -> None:
    """Move the copy at `path` to a name with the time in it, without replacing a file."""
    stamp = now.strftime("%Y%m%dT%H%M%S")
    number = 0
    while True:
        suffix = f".{number}" if number else ""
        target = path.with_name(f"{path.stem}.{stamp}{suffix}{path.suffix}")
        if not target.exists():
            path.rename(target)
            return
        number += 1


def write_backup(store: Store, path: Path, now: datetime) -> None:
    """Write every rating with its text to `path`, one JSON object per line.

    The ratings are hours of work by hand and the database is one file that is not
    committed. The file is written whole and then moved into place, so a stop in the
    middle leaves the older copy.

    A rating is never removed, and its number and text never change. So when the older
    copy holds a rating that the database does not, the database was lost or replaced.
    The older copy is then kept under another name and not written over.
    """
    lines = []
    for label in store.labels(replaced=True):
        fields = asdict(label)
        fields["labelled_at"] = label.labelled_at.isoformat()
        lines.append(json.dumps(fields, ensure_ascii=False))
    content = "".join(f"{line}\n" for line in lines)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        # A copy that was cut off in the middle of a character is read as far as it goes.
        before = _cases(path.read_text(encoding="utf-8", errors="replace"))
        if before is None or not before <= (_cases(content) or set()):
            _set_aside(path, now)
    partial = path.with_name(path.name + ".partial")
    partial.write_text(content, encoding="utf-8")
    os.replace(partial, path)
