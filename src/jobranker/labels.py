"""The ratings given by hand: the order jobs are offered in, and a copy outside the database."""

import hashlib
import json
import os
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from jobranker.store import FITS, Label, Store, StoredPosting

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


_TEXT_FIELDS = ("split", "company", "title", "location", "remote", "description")
_NUMBER_FIELDS = ("case", "posting_id", "fit", "first_fit")


def read_backup(path: Path) -> list[Label]:
    """The ratings in a copy written by `write_backup`. ValueError names the first bad line."""
    labels = []
    # Only the line feed ends a rating. A posting text can hold other line separators.
    lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            fields = json.loads(line)
            texts = {name: fields[name] for name in _TEXT_FIELDS}
            numbers = {name: fields[name] for name in _NUMBER_FIELDS}
            replaced_by = fields.get("replaced_by")
            moment = datetime.fromisoformat(fields["labelled_at"])
            if (
                not all(isinstance(value, str) for value in texts.values())
                or not all(type(value) is int for value in numbers.values())
                or not (replaced_by is None or type(replaced_by) is int)
                or moment.tzinfo is None
                or numbers["fit"] not in FITS
                or numbers["first_fit"] not in FITS
                or numbers["case"] < 1
                or texts["split"] not in ("dev", "test")
            ):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            raise ValueError(f"{path}: line {number} is not a rating.") from None
        labels.append(Label(labelled_at=moment, replaced_by=replaced_by, **texts, **numbers))
    return labels


def _cases(text: str) -> dict[tuple[object, ...], datetime] | None:
    """What identifies each rating in a copy, its number and what was rated, and its time.

    None when the copy cannot be read.
    """
    names = ("case", "company", "title", "location", "remote", "description")
    try:
        lines = [json.loads(line) for line in text.split("\n") if line.strip()]
        return {
            tuple(line[name] for name in names): datetime.fromisoformat(
                line["labelled_at"]
            ).astimezone()
            for line in lines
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
    copy holds a rating that the database does not, or a newer value or time for one, the
    database was lost or replaced.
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
        after = _cases(content) or {}
        if before is None or any(
            key not in after or moment > after[key] for key, moment in before.items()
        ):
            _set_aside(path, now)
    partial = path.with_name(path.name + ".partial")
    partial.write_text(content, encoding="utf-8")
    os.replace(partial, path)
