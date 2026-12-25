"""SQLite storage for postings and all that is kept about them: decisions, ratings, drafts."""

import hashlib
import json
import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Self

from jobranker.models import Posting, Remote, Verdict

SCHEMA_VERSION = 8

_SCHEMA_V1 = """
CREATE TABLE postings (
  id INTEGER PRIMARY KEY,
  source TEXT NOT NULL,
  board TEXT NOT NULL,
  posting_id TEXT NOT NULL,
  company TEXT NOT NULL,
  title TEXT NOT NULL,
  location TEXT NOT NULL,
  remote TEXT NOT NULL,
  url TEXT NOT NULL,
  description TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  match_key TEXT NOT NULL,
  duplicate_of INTEGER REFERENCES postings(id),
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  UNIQUE (source, board, posting_id)
);
CREATE INDEX postings_match_key ON postings (match_key);
CREATE TABLE posting_versions (
  posting_id INTEGER NOT NULL REFERENCES postings(id),
  content_hash TEXT NOT NULL,
  seen_at TEXT NOT NULL
);
CREATE TABLE run_log (
  run_id TEXT NOT NULL,
  started_at TEXT NOT NULL,
  source TEXT NOT NULL,
  target TEXT NOT NULL,
  fetched INTEGER NOT NULL,
  new INTEGER NOT NULL,
  changed INTEGER NOT NULL,
  duplicate INTEGER NOT NULL,
  skipped INTEGER NOT NULL,
  error TEXT
);
"""

_SCHEMA_V2 = """
CREATE TABLE rule_results (
  posting_id INTEGER PRIMARY KEY REFERENCES postings(id),
  content_hash TEXT NOT NULL,
  profile_hash TEXT NOT NULL,
  rules_version INTEGER NOT NULL,
  passed INTEGER NOT NULL,
  reasons TEXT NOT NULL,
  checked_at TEXT NOT NULL
);
"""

_SCHEMA_V3 = """
CREATE TABLE decisions (
  posting_id INTEGER PRIMARY KEY REFERENCES postings(id),
  decision TEXT NOT NULL CHECK (decision IN ('applied','dismissed')),
  decided_at TEXT NOT NULL
);
"""

_SCHEMA_V4 = """
CREATE TABLE verdicts (
  posting_id INTEGER PRIMARY KEY REFERENCES postings(id),
  input_hash TEXT NOT NULL,
  profile_hash TEXT NOT NULL,
  prompt_version INTEGER NOT NULL,
  model TEXT NOT NULL,
  decision TEXT NOT NULL CHECK (decision IN ('yes','no')),
  reasons TEXT NOT NULL,
  matched TEXT NOT NULL,
  missing TEXT NOT NULL,
  cut INTEGER NOT NULL,
  input_tokens INTEGER NOT NULL,
  output_tokens INTEGER NOT NULL,
  duration_ms INTEGER NOT NULL,
  cost_usd REAL NOT NULL,
  judged_at TEXT NOT NULL
);
CREATE TABLE judge_failures (
  posting_id INTEGER PRIMARY KEY REFERENCES postings(id),
  failures INTEGER NOT NULL,
  last_failed TEXT NOT NULL
);
"""

# A rating keeps the text it was given for, because a stored posting changes in place.
_SCHEMA_V5 = """
CREATE TABLE labels (
  case_no INTEGER PRIMARY KEY,
  posting_id INTEGER NOT NULL UNIQUE REFERENCES postings(id),
  fit INTEGER NOT NULL CHECK (fit BETWEEN 1 AND 5),
  first_fit INTEGER NOT NULL CHECK (first_fit BETWEEN 1 AND 5),
  split TEXT NOT NULL CHECK (split IN ('dev','test')),
  match_key TEXT NOT NULL,
  company TEXT NOT NULL,
  title TEXT NOT NULL,
  location TEXT NOT NULL,
  remote TEXT NOT NULL,
  description TEXT NOT NULL,
  labelled_at TEXT NOT NULL,
  replaced_by INTEGER REFERENCES labels(case_no)
);
"""

# Which lines of a posting text are titles of sections, as a model named them. The key
# names the text and the way it was cut into lines. It is used to show a text and for
# nothing else.
_SCHEMA_V6 = """
CREATE TABLE outlines (
  text_key TEXT PRIMARY KEY,
  titles TEXT NOT NULL,
  model TEXT NOT NULL,
  prompt_version INTEGER NOT NULL,
  input_tokens INTEGER NOT NULL,
  output_tokens INTEGER NOT NULL,
  duration_ms INTEGER NOT NULL,
  cost_usd REAL NOT NULL,
  created_at TEXT NOT NULL
);
"""

# Texts whose call for titles failed, so that they wait behind the others.
_SCHEMA_V7 = """
CREATE TABLE outline_failures (
  text_key TEXT PRIMARY KEY,
  failures INTEGER NOT NULL,
  last_failed TEXT NOT NULL
);
"""

# The text of an application that a person saved for a posting. It is kept apart from the
# decisions, so saving one never marks a posting as applied.
_SCHEMA_V8 = """
CREATE TABLE drafts (
  posting_id INTEGER PRIMARY KEY REFERENCES postings(id),
  text TEXT NOT NULL,
  saved_at TEXT NOT NULL
);
"""

# Step n brings a database from version n - 1 to version n.
_STEPS = {
    1: _SCHEMA_V1,
    2: _SCHEMA_V2,
    3: _SCHEMA_V3,
    4: _SCHEMA_V4,
    5: _SCHEMA_V5,
    6: _SCHEMA_V6,
    7: _SCHEMA_V7,
    8: _SCHEMA_V8,
}

# A result counts only for the posting text, the profile and the rules it was computed for.
_CURRENT = (
    "r.content_hash = p.content_hash AND r.profile_hash = :profile AND r.rules_version = :rules"
)
# Linked postings form a group, named by the id of its original.
_GROUP = "COALESCE({0}.duplicate_of, {0}.id)"
# The ids of every posting in the group of posting :id.
_MEMBERS = (
    f"SELECT m.id FROM postings m WHERE {_GROUP.format('m')} ="
    f" (SELECT {_GROUP.format('o')} FROM postings o WHERE o.id = :id)"
)
# A decision on any member counts for the group. The decided groups are looked up once,
# from the decisions, and not once per posting, which would read every posting each time.
_UNDECIDED = (
    f"{_GROUP.format('p')} NOT IN (SELECT {_GROUP.format('m')}"
    " FROM decisions d CROSS JOIN postings m ON m.id = d.posting_id)"
)

# The lowest and the highest rating, and how many ratings of one value fill a round of the
# split: the last of each round goes to the test set, the others are tuned on.
FITS = range(1, 6)
SPLIT_ROUND = 3


class StoreError(RuntimeError):
    """A database file this program cannot use."""


class Outcome(StrEnum):
    """What saving a posting did."""

    NEW = "new"
    CHANGED = "changed"
    SEEN = "seen"
    DUPLICATE = "duplicate"


class Decision(StrEnum):
    """What the person decided about a group of linked postings."""

    APPLIED = "applied"
    DISMISSED = "dismissed"


@dataclass(frozen=True)
class RunSummary:
    """One collection run: how many sources it had, how many failed, how many new postings."""

    run_id: str
    started_at: datetime
    sources: int
    not_collected: int
    new: int


@dataclass(frozen=True)
class StoredPosting:
    id: int
    posting: Posting
    content_hash: str
    duplicate_of: int | None
    first_seen: datetime
    last_seen: datetime


@dataclass(frozen=True)
class Label:
    """One rating by hand, with the text of the posting as it was when it was first rated."""

    case: int
    posting_id: int
    fit: int
    split: str
    company: str
    title: str
    location: str
    remote: str
    description: str
    labelled_at: datetime
    # The first rating given. It chose the set, and a changed rating does not change it.
    first_fit: int
    # The case that counts for this job, when two rated postings were linked afterwards.
    replaced_by: int | None = None


@dataclass(frozen=True)
class Draft:
    """The saved text of an application for one posting."""

    text: str
    saved_at: datetime


class TextChangedError(Exception):
    """The posting is no longer the text that was on the page when it was rated."""


def text_digest(company: str, title: str, location: str, remote: str, description: str) -> str:
    """A fingerprint of the text of a posting that the rating page shows and a rating keeps."""
    # JSON keeps the fields apart whatever characters they hold.
    joined = json.dumps([company, title, location, remote, description], ensure_ascii=False)
    return hashlib.sha256(joined.encode()).hexdigest()


def _rated(label: Label) -> tuple[object, ...]:
    """What never changes about a rating: its text, its first value and its set."""
    text = (label.company, label.title, label.location, label.remote, label.description)
    return (*text, label.first_fit, label.split)


def _judge_input(content_hash: str, company: str) -> str:
    """A hash of what the judge reads of a posting.

    The judge is told the company, which is no part of the content hash, so a corrected
    company name has to make a verdict stale as a changed text does.
    """
    return hashlib.sha256(f"{content_hash}\x1f{company}".encode()).hexdigest()


def _to_text(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


class Store:
    """One SQLite file. Creates the folder and the schema on first use."""

    def __init__(self, path: Path) -> None:
        db: sqlite3.Connection | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(path)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            foreign = version == 0 and db.execute("SELECT 1 FROM sqlite_master").fetchone()
            if not foreign and 0 <= version < SCHEMA_VERSION:
                steps = "".join(_STEPS[step] for step in range(version + 1, SCHEMA_VERSION + 1))
                # One transaction, so a new file or an upgrade that is stopped or fails here
                # stays as it was. The stored rows are not touched by any step.
                db.executescript(f"BEGIN;{steps}PRAGMA user_version = {SCHEMA_VERSION};COMMIT;")
        except (sqlite3.Error, OSError) as error:
            if db is not None:
                db.close()
            # The caller gets one kind of error and a message that names the file.
            raise StoreError(
                f"{path} cannot be used as the database ({type(error).__name__})"
            ) from None
        if foreign:
            db.close()
            # Tables without a schema version belong to something else and are left alone.
            raise StoreError(f"{path} holds other data and is not a database of this program")
        # No step leads from a version below zero or above the one this program knows.
        if not 0 <= version <= SCHEMA_VERSION:
            db.close()
            raise StoreError(
                f"{path} has schema version {version}, this program needs {SCHEMA_VERSION}"
            )
        self._db = db

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    def save(self, posting: Posting, now: datetime) -> Outcome:
        """Insert or update one posting and say what happened."""
        moment = _to_text(now)
        content_hash = posting.content_hash
        with self._db:
            row = self._db.execute(
                "SELECT id, content_hash, company, url, match_key FROM postings"
                " WHERE source = ? AND board = ? AND posting_id = ?",
                (posting.source, posting.board, posting.posting_id),
            ).fetchone()
            if row is None:
                return self._insert(posting, content_hash, moment)
            rekeyed = row["match_key"] != posting.match_key
            if row["content_hash"] == content_hash:
                self._db.execute(
                    "UPDATE postings SET last_seen = ? WHERE id = ?", (moment, row["id"])
                )
                # The hash leaves out the company and the URL, so they are compared here.
                if rekeyed or (row["company"], row["url"]) != (posting.company, posting.url):
                    self._db.execute(
                        "UPDATE postings SET company = ?, url = ?, match_key = ? WHERE id = ?",
                        (posting.company, posting.url, posting.match_key, row["id"]),
                    )
                if rekeyed:
                    self._relink(row["id"], posting)
                return Outcome.SEEN
            self._db.execute(
                "UPDATE postings SET company = ?, title = ?, location = ?, remote = ?, url = ?,"
                " description = ?, content_hash = ?, match_key = ?, last_seen = ? WHERE id = ?",
                (
                    posting.company,
                    posting.title,
                    posting.location,
                    posting.remote.value,
                    posting.url,
                    posting.description,
                    content_hash,
                    posting.match_key,
                    moment,
                    row["id"],
                ),
            )
            self._add_version(row["id"], content_hash, moment)
            if rekeyed:
                self._relink(row["id"], posting)
            return Outcome.CHANGED

    def _original(self, match_key: str, source: str, exclude: int | None = None) -> int | None:
        """The id of the posting that one with this match key and source duplicates, if any."""
        # An empty key means the company or the title has no word left, so nothing matches it.
        if not match_key:
            return None
        # Only another source's posting that is not itself a duplicate can be an original.
        match = self._db.execute(
            "SELECT id FROM postings WHERE match_key = ? AND source != ?"
            " AND duplicate_of IS NULL AND id IS NOT ? ORDER BY id LIMIT 1",
            (match_key, source, exclude),
        ).fetchone()
        return None if match is None else int(match["id"])

    def _relink(self, row_id: int, posting: Posting) -> None:
        """Recompute the links after the match key of a stored posting changed."""
        self._db.execute(
            "UPDATE postings SET duplicate_of = ? WHERE id = ?",
            (self._original(posting.match_key, posting.source, exclude=row_id), row_id),
        )
        # Copies that no longer match are looked up again, each after the one before it
        # was written, so the first can become the original of the next.
        dependents = self._db.execute(
            "SELECT id, match_key, source FROM postings"
            " WHERE duplicate_of = ? AND match_key != ? ORDER BY id",
            (row_id, posting.match_key),
        ).fetchall()
        for dependent in dependents:
            original = self._original(
                dependent["match_key"], dependent["source"], exclude=dependent["id"]
            )
            self._db.execute(
                "UPDATE postings SET duplicate_of = ? WHERE id = ?", (original, dependent["id"])
            )
        self._settle_labels()

    def _settle_labels(self, ties: Iterable[tuple[int, int]] = ()) -> None:
        """Keep one rating per group after the links changed. The first one given counts.

        Two postings that were rated apart can be linked later. Both ratings stay stored,
        and the later one is marked as replaced, so one job is never in both sets. `ties`
        are pairs of cases that are one job for another reason than a link of today.
        """
        rows = self._db.execute(
            f"SELECT l.case_no, l.replaced_by, {_GROUP.format('p')} AS grp FROM labels l"
            " JOIN postings p ON p.id = l.posting_id ORDER BY l.case_no"
        ).fetchall()
        # A replaced rating still ties its posting to the rating that counts. So the
        # ratings of one group, replaced or not, must all lead to the same one.
        counts = {row["case_no"]: row["replaced_by"] or row["case_no"] for row in rows}
        for one, other in ties:
            low, high = sorted((counts[one], counts[other]))
            counts = {case: low if to == high else to for case, to in counts.items()}
        settled = False
        while not settled:
            settled = True
            first: dict[int, int] = {}
            for row in rows:
                mine = counts[row["case_no"]]
                kept = first.setdefault(row["grp"], mine)
                if kept != mine:
                    low, high = min(kept, mine), max(kept, mine)
                    counts = {case: low if to == high else to for case, to in counts.items()}
                    first[row["grp"]] = low
                    settled = False
        before = {row["case_no"]: row["replaced_by"] for row in rows}
        for case, to in counts.items():
            replaced_by = None if to == case else to
            if replaced_by != before[case]:
                self._db.execute(
                    "UPDATE labels SET replaced_by = ? WHERE case_no = ?", (replaced_by, case)
                )

    def _insert(self, posting: Posting, content_hash: str, moment: str) -> Outcome:
        original = self._original(posting.match_key, posting.source)
        cursor = self._db.execute(
            "INSERT INTO postings (source, board, posting_id, company, title, location, remote,"
            " url, description, content_hash, match_key, duplicate_of, first_seen, last_seen)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                posting.source,
                posting.board,
                posting.posting_id,
                posting.company,
                posting.title,
                posting.location,
                posting.remote.value,
                posting.url,
                posting.description,
                content_hash,
                posting.match_key,
                original,
                moment,
                moment,
            ),
        )
        assert cursor.lastrowid is not None
        self._add_version(cursor.lastrowid, content_hash, moment)
        return Outcome.NEW if original is None else Outcome.DUPLICATE

    def _add_version(self, row_id: int, content_hash: str, moment: str) -> None:
        self._db.execute(
            "INSERT INTO posting_versions (posting_id, content_hash, seen_at) VALUES (?, ?, ?)",
            (row_id, content_hash, moment),
        )

    def log_run(
        self,
        run_id: str,
        started_at: datetime,
        source: str,
        target: str,
        *,
        fetched: int = 0,
        new: int = 0,
        changed: int = 0,
        duplicate: int = 0,
        skipped: int = 0,
        error: str | None = None,
    ) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO run_log VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    _to_text(started_at),
                    source,
                    target,
                    fetched,
                    new,
                    changed,
                    duplicate,
                    skipped,
                    error,
                ),
            )

    def get(self, source: str, board: str, posting_id: str) -> StoredPosting | None:
        row = self._db.execute(
            "SELECT * FROM postings WHERE source = ? AND board = ? AND posting_id = ?",
            (source, board, posting_id),
        ).fetchone()
        return None if row is None else self._stored(row)

    def posting(self, row_id: int) -> StoredPosting | None:
        row = self._db.execute("SELECT * FROM postings WHERE id = ?", (row_id,)).fetchone()
        return None if row is None else self._stored(row)

    @staticmethod
    def _stored(row: sqlite3.Row) -> StoredPosting:
        return StoredPosting(
            id=row["id"],
            posting=Posting(
                source=row["source"],
                board=row["board"],
                posting_id=row["posting_id"],
                company=row["company"],
                title=row["title"],
                location=row["location"],
                remote=Remote(row["remote"]),
                url=row["url"],
                description=row["description"],
            ),
            content_hash=row["content_hash"],
            duplicate_of=row["duplicate_of"],
            first_seen=datetime.fromisoformat(row["first_seen"]),
            last_seen=datetime.fromisoformat(row["last_seen"]),
        )

    def pending_rules(self, profile_hash: str, rules_version: int) -> list[StoredPosting]:
        """The postings with no rule result for their text, this profile and these rules."""
        rows = self._db.execute(
            "SELECT p.* FROM postings p LEFT JOIN rule_results r ON r.posting_id = p.id"
            f" WHERE r.posting_id IS NULL OR NOT ({_CURRENT}) ORDER BY p.id",
            {"profile": profile_hash, "rules": rules_version},
        ).fetchall()
        return [self._stored(row) for row in rows]

    def save_rule_results(
        self,
        results: Iterable[tuple[StoredPosting, Sequence[str]]],
        profile_hash: str,
        rules_version: int,
        now: datetime,
    ) -> None:
        """Store the reason codes of each posting, replacing an older result. No codes: passed."""
        moment = _to_text(now)
        with self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO rule_results VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    (
                        stored.id,
                        stored.content_hash,
                        profile_hash,
                        rules_version,
                        int(not reasons),
                        ",".join(reasons),
                        moment,
                    )
                    for stored, reasons in results
                ),
            )

    def rule_counts(self, profile_hash: str, rules_version: int) -> dict[str, int]:
        """Counts over the current results: checked, passed, groups, and one per reason code."""
        scope = {"profile": profile_hash, "rules": rules_version}
        current = f"FROM postings p JOIN rule_results r ON r.posting_id = p.id WHERE {_CURRENT}"
        counts = {"checked": 0, "passed": 0, "groups": 0}
        rows = self._db.execute(f"SELECT r.reasons, COUNT(*) {current} GROUP BY r.reasons", scope)
        for reasons, number in rows:
            counts["checked"] += number
            if not reasons:
                counts["passed"] += number
            for code in filter(None, reasons.split(",")):
                counts[code] = counts.get(code, 0) + number
        counts["groups"] = self._db.execute(
            f"SELECT COUNT(DISTINCT COALESCE(p.duplicate_of, p.id)) {current} AND r.passed = 1",
            scope,
        ).fetchone()[0]
        return counts

    def passed_groups(
        self, profile_hash: str, rules_version: int, *, since: datetime | None, limit: int
    ) -> list[StoredPosting]:
        """One posting per group of linked postings that has a passing member, newest first.

        The original stands for its group when it passed, otherwise the first copy that did.
        """
        return self._passed(profile_hash, rules_version, since=since, limit=limit)

    def _passed(
        self,
        profile_hash: str,
        rules_version: int,
        *,
        since: datetime | None = None,
        limit: int = -1,
        undecided: bool = False,
    ) -> list[StoredPosting]:
        # A negative limit means no limit in SQLite.
        rows = self._db.execute(
            "WITH passed AS ("
            f"  SELECT p.id, {_GROUP.format('p')} AS grp"
            f"  FROM postings p JOIN rule_results r ON r.posting_id = p.id"
            f"  WHERE {_CURRENT} AND r.passed = 1"
            "), chosen AS ("
            "  SELECT COALESCE(MAX(CASE WHEN id = grp THEN id END), MIN(id)) AS id"
            "  FROM passed GROUP BY grp"
            ") SELECT p.* FROM chosen JOIN postings p ON p.id = chosen.id"
            " WHERE (:since IS NULL OR p.first_seen >= :since)"
            f" AND ({_UNDECIDED if undecided else '1'})"
            " ORDER BY p.first_seen DESC, p.id DESC LIMIT :limit",
            {
                "profile": profile_hash,
                "rules": rules_version,
                "since": None if since is None else _to_text(since),
                "limit": limit,
            },
        ).fetchall()
        return [self._stored(row) for row in rows]

    def review_groups(self, profile_hash: str, rules_version: int) -> list[StoredPosting]:
        """The passing groups, as in `passed_groups`, that have no decision on any member."""
        return self._passed(profile_hash, rules_version, undecided=True)

    def decide(self, posting_id: int, decision: Decision, now: datetime) -> bool:
        """Store one decision for the group of this posting. False when it does not exist."""
        with self._db:
            known = self._db.execute("SELECT 1 FROM postings WHERE id = ?", (posting_id,))
            if known.fetchone() is None:
                return False
            self._clear(posting_id)
            self._db.execute(
                "INSERT INTO decisions VALUES (?, ?, ?)",
                (posting_id, decision.value, _to_text(now)),
            )
        return True

    def undo(self, posting_id: int) -> None:
        """Remove the decisions of the whole group of this posting."""
        with self._db:
            self._clear(posting_id)

    def _clear(self, posting_id: int) -> None:
        self._db.execute(
            f"DELETE FROM decisions WHERE posting_id IN ({_MEMBERS})", {"id": posting_id}
        )

    def decided_groups(self, decision: Decision) -> list[tuple[StoredPosting, datetime]]:
        """The decided posting of each group with this decision, newest decision first.

        Rule results play no part, so a change of the profile removes nothing from the list.
        Groups that were linked after each got a decision are listed once, with the newest.
        """
        rows = self._db.execute(
            "WITH ranked AS ("
            "  SELECT d.posting_id, d.decision, d.decided_at, ROW_NUMBER() OVER ("
            f"    PARTITION BY {_GROUP.format('p')} ORDER BY d.decided_at DESC, d.posting_id DESC"
            "  ) AS place FROM decisions d JOIN postings p ON p.id = d.posting_id"
            ") SELECT p.*, ranked.decided_at"
            " FROM ranked JOIN postings p ON p.id = ranked.posting_id"
            " WHERE ranked.place = 1 AND ranked.decision = ?"
            " ORDER BY ranked.decided_at DESC, p.id DESC",
            (decision.value,),
        ).fetchall()
        return [(self._stored(row), datetime.fromisoformat(row["decided_at"])) for row in rows]

    def draft_of(self, posting_id: int) -> Draft | None:
        """The draft of this posting, or else the newest one of a posting linked to it."""
        row = self._db.execute(
            f"SELECT text, saved_at FROM drafts WHERE posting_id IN ({_MEMBERS})"
            " ORDER BY posting_id = :id DESC, saved_at DESC LIMIT 1",
            {"id": posting_id},
        ).fetchone()
        return (
            None
            if row is None
            else Draft(text=row["text"], saved_at=datetime.fromisoformat(row["saved_at"]))
        )

    def save_draft(self, posting_id: int, text: str, now: datetime) -> bool:
        """Store the draft of this posting, replacing its last one. False when it is unknown."""
        if self.posting(posting_id) is None:
            return False
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO drafts VALUES (?, ?, ?)", (posting_id, text, _to_text(now))
            )
        return True

    def save_verdict(
        self,
        stored: StoredPosting,
        verdict: Verdict,
        judge_hash: str,
        prompt_version: int,
        now: datetime,
    ) -> None:
        """Store the verdict on this posting, replacing an older one, and forget its failures."""
        with self._db:
            self._db.execute("DELETE FROM judge_failures WHERE posting_id = ?", (stored.id,))
            self._db.execute(
                f"INSERT OR REPLACE INTO verdicts VALUES ({', '.join('?' * 15)})",
                (
                    stored.id,
                    _judge_input(stored.content_hash, stored.posting.company),
                    judge_hash,
                    prompt_version,
                    verdict.model,
                    verdict.decision,
                    json.dumps(verdict.reasons),
                    json.dumps(verdict.matched),
                    json.dumps(verdict.missing),
                    int(verdict.cut),
                    verdict.input_tokens,
                    verdict.output_tokens,
                    verdict.duration_ms,
                    verdict.cost_usd,
                    _to_text(now),
                ),
            )

    def record_failure(self, stored: StoredPosting, now: datetime) -> None:
        """Count one failed call for this posting, so that it waits behind the others."""
        with self._db:
            self._db.execute(
                "INSERT INTO judge_failures VALUES (?, 1, ?) ON CONFLICT (posting_id)"
                " DO UPDATE SET failures = failures + 1, last_failed = excluded.last_failed",
                (stored.id, _to_text(now)),
            )

    def _verdict_rows(self, ids: Sequence[int]) -> list[sqlite3.Row]:
        # There is at most one verdict per group, so all of them are read and the wanted ones
        # are picked here. A list of ids of any length then needs no long statement.
        wanted = set(ids)
        rows = self._db.execute(
            "SELECT v.*, p.content_hash, p.company FROM verdicts v"
            " JOIN postings p ON p.id = v.posting_id"
        ).fetchall()
        return [row for row in rows if row["posting_id"] in wanted]

    @staticmethod
    def _counts(row: sqlite3.Row, judge_hash: str, prompt_version: int) -> bool:
        # A verdict counts only for the posting, the profile and the prompt it was made for.
        return bool(
            row["input_hash"] == _judge_input(row["content_hash"], row["company"])
            and row["profile_hash"] == judge_hash
            and row["prompt_version"] == prompt_version
        )

    @staticmethod
    def _verdict(row: sqlite3.Row) -> Verdict:
        return Verdict(
            decision=row["decision"],
            reasons=tuple(json.loads(row["reasons"])),
            matched=tuple(json.loads(row["matched"])),
            missing=tuple(json.loads(row["missing"])),
            cut=bool(row["cut"]),
            model=row["model"],
            input_tokens=row["input_tokens"],
            output_tokens=row["output_tokens"],
            duration_ms=row["duration_ms"],
            cost_usd=row["cost_usd"],
        )

    def current_verdicts(
        self, ids: Sequence[int], judge_hash: str, prompt_version: int
    ) -> dict[int, Verdict]:
        """The verdicts of these postings that still count, whichever model gave them."""
        return {
            row["posting_id"]: self._verdict(row)
            for row in self._verdict_rows(ids)
            if self._counts(row, judge_hash, prompt_version)
        }

    def stored_verdicts(self, ids: Sequence[int]) -> dict[int, Verdict]:
        """The last verdict of each of these postings, whether it still counts or not.

        For a decided posting, which is never judged again: what the judge said when the
        decision was made stays the best there is.
        """
        return {row["posting_id"]: self._verdict(row) for row in self._verdict_rows(ids)}

    def pending_judgement(
        self,
        rule_hash: str,
        rules_version: int,
        judge_hash: str,
        prompt_version: int,
        model: str,
    ) -> list[StoredPosting]:
        """The groups to review whose posting has no verdict of this model that still counts.

        Newest first, and behind them the postings whose calls failed before, fewest failures
        first. A posting that fails every time then never holds up the others.
        """
        groups = self.review_groups(rule_hash, rules_version)
        judged = {
            row["posting_id"]
            for row in self._verdict_rows([stored.id for stored in groups])
            if row["model"] == model and self._counts(row, judge_hash, prompt_version)
        }
        failures = dict(self._db.execute("SELECT posting_id, failures FROM judge_failures"))
        waiting = [stored for stored in groups if stored.id not in judged]
        # The sort keeps the order of postings with the same number of failures.
        return sorted(waiting, key=lambda stored: failures.get(stored.id, 0))

    @staticmethod
    def _label(row: sqlite3.Row) -> Label:
        return Label(
            case=row["case_no"],
            posting_id=row["posting_id"],
            fit=row["fit"],
            split=row["split"],
            company=row["company"],
            title=row["title"],
            location=row["location"],
            remote=row["remote"],
            description=row["description"],
            labelled_at=datetime.fromisoformat(row["labelled_at"]),
            first_fit=row["first_fit"],
            replaced_by=row["replaced_by"],
        )

    def label_of(self, posting_id: int) -> Label | None:
        """The rating that counts for the group of this posting, if it has one."""
        row = self._db.execute(
            "SELECT * FROM labels WHERE case_no = ("
            "  SELECT COALESCE(l.replaced_by, l.case_no) FROM labels l"
            f"  WHERE l.posting_id IN ({_MEMBERS}) ORDER BY l.case_no LIMIT 1)",
            {"id": posting_id},
        ).fetchone()
        return None if row is None else self._label(row)

    def label(
        self, posting_id: int, fit: int, now: datetime, seen: str | None = None
    ) -> Label | None:
        """Rate the job of this posting. None when the posting does not exist.

        The first rating fixes the case number, the set and the text. A later one changes
        the rating and its time only, so a job never moves between the two sets. `seen` is
        the fingerprint of the text the page showed. A first rating is refused with
        TextChangedError when the posting changed since, so no unread text is stored.
        """
        if fit not in FITS:
            raise ValueError(f"a rating is {FITS.start} to {FITS.stop - 1}")
        moment = _to_text(now)
        with self._db:
            # The write lock is taken before the first read. Two requests for one job then
            # run one after the other, and the second sees the rating of the first.
            self._db.execute("BEGIN IMMEDIATE")
            known = self.label_of(posting_id)
            if known is not None:
                kept = text_digest(
                    known.company, known.title, known.location, known.remote, known.description
                )
                # A page that still shows another text than the rated one changes nothing.
                if seen is not None and seen != kept:
                    raise TextChangedError
                self._db.execute(
                    "UPDATE labels SET fit = ?, labelled_at = ? WHERE case_no = ?",
                    (fit, moment, known.case),
                )
                return self.label_of(posting_id)
            row = self._db.execute("SELECT * FROM postings WHERE id = ?", (posting_id,)).fetchone()
            if row is None:
                return None
            shown = text_digest(
                row["company"], row["title"], row["location"], row["remote"], row["description"]
            )
            if seen is not None and seen != shown:
                raise TextChangedError
            # Split within each first rating, so both sets get the same mix of good and bad
            # jobs. A changed rating is not counted again, so the mix does not drift.
            same = self._db.execute("SELECT COUNT(*) FROM labels WHERE first_fit = ?", (fit,))
            split = "test" if same.fetchone()[0] % SPLIT_ROUND == SPLIT_ROUND - 1 else "dev"
            # A posting with the company and title of a rated one is the same job in
            # another place or posted again. It gets its own rating and goes to the set
            # of the first, so no job is tuned on and then tested on. When the first was
            # replaced, the set of the rating that counts for it is the one to follow.
            twin = self._db.execute(
                "SELECT k.split FROM labels l"
                " JOIN labels k ON k.case_no = COALESCE(l.replaced_by, l.case_no)"
                " WHERE l.match_key = ? AND l.match_key != '' ORDER BY l.case_no LIMIT 1",
                (row["match_key"],),
            ).fetchone()
            if twin is not None:
                split = twin["split"]
            self._db.execute(
                "INSERT INTO labels (posting_id, fit, first_fit, split, match_key, company, title,"
                " location, remote, description, labelled_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    posting_id,
                    fit,
                    fit,
                    split,
                    row["match_key"],
                    row["company"],
                    row["title"],
                    row["location"],
                    row["remote"],
                    row["description"],
                    moment,
                ),
            )
        return self.label_of(posting_id)

    @contextmanager
    def locked(self) -> Iterator[None]:
        """Hold the write lock of the database, so work on the ratings runs one at a time."""
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            yield

    def labels(self, *, replaced: bool = False) -> list[Label]:
        """The ratings that count, in the order the jobs were first rated.

        With `replaced`, also the ratings that a link made later put out of use.
        """
        rows = self._db.execute(
            "SELECT * FROM labels WHERE :all OR replaced_by IS NULL ORDER BY case_no",
            {"all": replaced},
        ).fetchall()
        return [self._label(row) for row in rows]

    def outline_of(self, text_key: str) -> tuple[int, ...] | None:
        """The line numbers stored as titles for this text, or None when none are stored."""
        row = self._db.execute(
            "SELECT titles FROM outlines WHERE text_key = ?", (text_key,)
        ).fetchone()
        return None if row is None else tuple(json.loads(row["titles"]))

    def save_outline(
        self,
        text_key: str,
        titles: Sequence[int],
        *,
        model: str,
        prompt_version: int,
        input_tokens: int,
        output_tokens: int,
        duration_ms: int,
        cost_usd: float,
        now: datetime,
    ) -> None:
        """Store the titles of one text, in place of older ones, and forget its failures."""
        with self._db:
            self._db.execute("DELETE FROM outline_failures WHERE text_key = ?", (text_key,))
            self._db.execute(
                "INSERT OR REPLACE INTO outlines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    text_key,
                    json.dumps(list(titles)),
                    model,
                    prompt_version,
                    input_tokens,
                    output_tokens,
                    duration_ms,
                    cost_usd,
                    _to_text(now),
                ),
            )

    def record_outline_failure(self, text_key: str, now: datetime) -> None:
        """Count one failed call for the titles of this text."""
        with self._db:
            self._db.execute(
                "INSERT INTO outline_failures VALUES (?, 1, ?) ON CONFLICT (text_key)"
                " DO UPDATE SET failures = failures + 1, last_failed = excluded.last_failed",
                (text_key, _to_text(now)),
            )

    def outline_failures(self) -> dict[str, int]:
        """How often the call for titles failed, per text that still has none."""
        return dict(self._db.execute("SELECT text_key, failures FROM outline_failures"))

    def set_conflicts(self) -> list[tuple[int, int]]:
        """Pairs of cases that count, are one job, and are in different sets.

        One job means: the same company and title when rated, the same text, or postings
        that are linked now. A replaced rating stands for the one that counts for it, so
        two ratings are also found when only a replaced one connects them. An empty list is
        what the evaluation relies on.
        """
        rows = self._db.execute(
            "SELECT DISTINCT MIN(ka.case_no, kb.case_no), MAX(ka.case_no, kb.case_no)"
            " FROM labels a JOIN labels b ON a.case_no < b.case_no"
            " JOIN labels ka ON ka.case_no = COALESCE(a.replaced_by, a.case_no)"
            " JOIN labels kb ON kb.case_no = COALESCE(b.replaced_by, b.case_no)"
            " JOIN postings pa ON pa.id = a.posting_id JOIN postings pb ON pb.id = b.posting_id"
            " WHERE ka.split != kb.split AND ("
            "  (a.match_key != '' AND a.match_key = b.match_key)"
            "  OR (a.company = b.company AND a.title = b.title AND a.description = b.description)"
            f"  OR {_GROUP.format('pa')} = {_GROUP.format('pb')}"
            ") ORDER BY 1, 2"
        ).fetchall()
        return [(row[0], row[1]) for row in rows]

    def restore_labels(self, labels: Sequence[Label]) -> list[int]:
        """Put ratings from a copy back, into a database with none or with a part of them.

        A rating belongs to a stored posting, so it is put back only when a posting with
        exactly the rated text is stored. Gives back the case numbers that were left out.
        They can be put back later, when their postings are collected. Case numbers, sets
        and times are kept as they are in the copy. A rating that is there already stays,
        unless the copy holds a newer one for it.
        """
        missing: list[int] = []
        with self.locked():
            stored = {label.case: label for label in self.labels(replaced=True)}
            taken = {label.posting_id for label in stored.values()}
            restored = {
                label.case
                for label in labels
                if label.case in stored and _rated(label) == _rated(stored[label.case])
            }
            if stored and not restored:
                raise StoreError("The database holds other ratings. Nothing was restored.")
            for label in sorted(labels, key=lambda label: label.case):
                if label.case in restored:
                    if label.labelled_at > stored[label.case].labelled_at:
                        self._db.execute(
                            "UPDATE labels SET fit = ?, labelled_at = ? WHERE case_no = ?",
                            (label.fit, _to_text(label.labelled_at), label.case),
                        )
                    continue
                if label.case in stored:
                    # A rating given since the first restore has the number.
                    missing.append(label.case)
                    continue
                # The row the rating had comes first, then any other with the same text.
                rows = self._db.execute(
                    "SELECT id, match_key FROM postings WHERE company = ? AND title = ?"
                    " AND location = ? AND remote = ? AND description = ?"
                    " ORDER BY id = ? DESC, id",
                    (
                        label.company,
                        label.title,
                        label.location,
                        label.remote,
                        label.description,
                        label.posting_id,
                    ),
                ).fetchall()
                row = next((row for row in rows if row["id"] not in taken), None)
                if row is None:
                    missing.append(label.case)
                    continue
                try:
                    self._db.execute(
                        "INSERT INTO labels (case_no, posting_id, fit, first_fit, split,"
                        " match_key, company, title, location, remote, description,"
                        " labelled_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            label.case,
                            row["id"],
                            label.fit,
                            label.first_fit,
                            label.split,
                            row["match_key"],
                            label.company,
                            label.title,
                            label.location,
                            label.remote,
                            label.description,
                            _to_text(label.labelled_at),
                        ),
                    )
                except sqlite3.IntegrityError:
                    raise StoreError(
                        f"Case {label.case} in the copy is not a rating this program wrote."
                        " Nothing was restored."
                    ) from None
                taken.add(row["id"])
                restored.add(label.case)
            # The links depend on the order of collection, so they can differ from before.
            self._settle_labels(
                (label.case, label.replaced_by)
                for label in labels
                if label.case in restored and label.replaced_by in restored
            )
        return missing

    def unlabelled_groups(self, profile_hash: str, rules_version: int) -> list[StoredPosting]:
        """The passing groups, decided or not, that have no rating on any member."""
        rated = {
            row[0]
            for row in self._db.execute(
                f"SELECT {_GROUP.format('p')} FROM labels l JOIN postings p ON p.id = l.posting_id"
            )
        }
        return [
            stored
            for stored in self._passed(profile_hash, rules_version)
            if (stored.duplicate_of or stored.id) not in rated
        ]

    def run_summaries(self, limit: int) -> list[RunSummary]:
        """The last runs, newest first."""
        rows = self._db.execute(
            "SELECT run_id, MIN(started_at) AS started_at, COUNT(*) AS sources,"
            " SUM(error IS NOT NULL) AS not_collected, SUM(new) AS new"
            " FROM run_log GROUP BY run_id ORDER BY started_at DESC, MAX(rowid) DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            RunSummary(
                run_id=row["run_id"],
                started_at=datetime.fromisoformat(row["started_at"]),
                sources=row["sources"],
                not_collected=row["not_collected"],
                new=row["new"],
            )
            for row in rows
        ]

    def run_failures(self, run_id: str) -> list[tuple[str, str, str]]:
        """Source, target and error of each source that one run did not collect."""
        rows = self._db.execute(
            "SELECT source, target, error FROM run_log"
            " WHERE run_id = ? AND error IS NOT NULL ORDER BY rowid",
            (run_id,),
        ).fetchall()
        return [(row["source"], row["target"], row["error"]) for row in rows]

    def version_mark(self) -> int:
        """A number that changes when a posting is stored for the first time or with new text.

        Cheap to read, so a caller can tell whether anything was collected since it last looked.
        """
        mark: int = self._db.execute(
            "SELECT COALESCE(MAX(rowid), 0) FROM posting_versions"
        ).fetchone()[0]
        return mark

    def count(self) -> int:
        result: int = self._db.execute("SELECT COUNT(*) FROM postings").fetchone()[0]
        return result

    def versions(self, row_id: int) -> list[tuple[str, datetime]]:
        rows = self._db.execute(
            "SELECT content_hash, seen_at FROM posting_versions WHERE posting_id = ?"
            " ORDER BY rowid",
            (row_id,),
        ).fetchall()
        return [(row["content_hash"], datetime.fromisoformat(row["seen_at"])) for row in rows]

    def runs(self) -> list[sqlite3.Row]:
        return self._db.execute("SELECT * FROM run_log ORDER BY rowid").fetchall()

    def dump(self) -> str:
        """The whole database as SQL text, for checks that nothing private was stored."""
        return "\n".join(self._db.iterdump())
