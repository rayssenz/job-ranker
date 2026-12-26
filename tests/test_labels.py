"""The ratings the owner gives by hand, as the store keeps them. Every posting is made up."""

import json
import re
import sqlite3
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from jobranker.labels import read_backup, shuffled, write_backup
from jobranker.models import Posting
from jobranker.store import Decision, Label, Store, StoreError, TextChangedError, text_digest

T1 = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
T2 = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)
PROFILE_HASH = "profile-a"
RULES = 1


def posting(number: int, **changes: str) -> Posting:
    fields = {
        "source": "greenhouse",
        "board": "northwindrobotics",
        "posting_id": str(number),
        "company": "Northwind Robotics",
        "title": f"Role {number}",
        "location": "Lisbon",
        "url": f"https://example.test/jobs/{number}",
        "description": f"Build models, part {number}.",
    }
    return Posting.model_validate(fields | changes)


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(tmp_path / "ranker.db")


def saved(store: Store, item: Posting, *, passed: bool = True) -> int:
    """Store a posting with a rule result and give back its row number."""
    store.save(item, T1)
    stored = store.get(item.source, item.board, item.posting_id)
    assert stored is not None
    store.save_rule_results([(stored, [] if passed else ["place"])], PROFILE_HASH, RULES, T1)
    return stored.id


def test_first_rating_stores_the_text_that_was_shown(store: Store) -> None:
    row = saved(store, posting(1))
    label = store.label(row, 4, T1)
    assert label == Label(
        case=1,
        posting_id=row,
        fit=4,
        split="dev",
        company="Northwind Robotics",
        title="Role 1",
        location="Lisbon",
        remote="unknown",
        description="Build models, part 1.",
        labelled_at=T1,
        first_fit=4,
    )
    assert store.labels() == [label]


def test_rating_again_changes_only_the_rating_and_the_time(store: Store) -> None:
    row = saved(store, posting(1))
    first = store.label(row, 4, T1)
    second = store.label(row, 2, T2)
    assert first is not None and second is not None
    assert (second.fit, second.labelled_at) == (2, T2)
    assert (second.case, second.split, second.description) == (1, first.split, first.description)
    assert store.labels() == [second]


def test_a_rating_keeps_its_text_when_the_posting_changes(store: Store) -> None:
    row = saved(store, posting(1))
    store.label(row, 4, T1)
    store.save(posting(1, title="Other Role", description="Something else."), T2)
    again = store.label(row, 5, T2)
    assert again is not None
    assert (again.title, again.description) == ("Role 1", "Build models, part 1.")


def test_every_third_job_of_one_rating_goes_to_the_test_set(store: Store) -> None:
    splits = []
    for number in range(1, 7):
        label = store.label(saved(store, posting(number)), 4, T1)
        assert label is not None
        splits.append(label.split)
    assert splits == ["dev", "dev", "test", "dev", "dev", "test"]
    other = store.label(saved(store, posting(7)), 2, T1)
    assert other is not None and other.split == "dev"


def test_a_changed_rating_never_moves_a_job_to_the_other_set(store: Store) -> None:
    rows = [saved(store, posting(number)) for number in range(1, 4)]
    for row in rows:
        store.label(row, 4, T1)
    for fit in (1, 2, 3, 5):
        label = store.label(rows[2], fit, T2)
        assert label is not None and label.split == "test"


def test_changed_ratings_do_not_shift_the_mix_of_the_two_sets(store: Store) -> None:
    rows = [saved(store, posting(number)) for number in range(1, 7)]
    for row in rows:
        store.label(row, 4, T1)
    # Two of the six move from 4 to 5 afterwards. The rounds count first ratings only.
    store.label(rows[0], 5, T2)
    store.label(rows[1], 5, T2)
    fives = [store.label(saved(store, posting(number)), 5, T2) for number in range(7, 10)]
    assert [label.split for label in fives if label is not None] == ["dev", "dev", "test"]
    seventh = store.label(saved(store, posting(10)), 4, T2)
    assert seventh is not None and seventh.split == "dev"


def test_a_first_rating_is_refused_when_the_text_is_not_the_one_seen(store: Store) -> None:
    row = saved(store, posting(1))
    with pytest.raises(TextChangedError):
        store.label(row, 4, T1, seen="not the text of this posting")
    assert store.labels() == []
    seen = text_digest("Northwind Robotics", "Role 1", "Lisbon", "unknown", "Build models, part 1.")
    assert store.label(row, 4, T1, seen=seen) is not None
    # A rating is changed only from a page that shows the text that was rated.
    store.save(posting(1, description="Later text."), T2)
    with pytest.raises(TextChangedError):
        store.label(row, 2, T2, seen="the fingerprint of some other text")
    changed = store.label(row, 2, T2, seen=seen)
    assert changed is not None and changed.fit == 2


def test_links_made_one_after_another_never_leave_one_job_in_both_sets(store: Store) -> None:
    first = saved(store, posting(1))
    second = saved(store, posting(2, source="lever", board="northwind"))
    third = saved(store, posting(3, source="ashby", board="northwind"))
    for row in (first, second, third):
        store.label(row, 4, T1)
    assert [label.split for label in store.labels()] == ["dev", "dev", "test"]
    # The second is linked to the first, loses the link again, and the third is linked to it.
    store.save(posting(2, source="lever", board="northwind", title="Role 1"), T2)
    store.save(posting(1, title="Role 9"), T2)
    store.save(posting(3, source="ashby", board="northwind", title="Role 1"), T2)
    stored = store.get("ashby", "northwind", "3")
    assert stored is not None and stored.duplicate_of == second
    assert [(label.case, label.split) for label in store.labels()] == [(1, "dev")]
    assert [label.replaced_by for label in store.labels(replaced=True)] == [None, 1, 1]
    for row in (first, second, third):
        counted = store.label_of(row)
        assert counted is not None and counted.case == 1


def test_a_job_renamed_to_the_rated_title_of_another_keeps_its_own_rating(store: Store) -> None:
    rows = [
        saved(store, posting(1, title="Data Engineer")),
        saved(store, posting(2)),
        saved(store, posting(3, title="Data Analyst")),
    ]
    for row in rows:
        store.label(row, 4, T1)
    # The first job gets another title, and then the third gets the title the first had.
    store.save(posting(1, title="Platform Engineer"), T2)
    store.save(posting(3, title="Data Engineer"), T2)
    # Each rating keeps the text it was given for, and the two texts were never the same.
    assert [(label.case, label.title) for label in store.labels()] == [
        (1, "Data Engineer"),
        (2, "Role 2"),
        (3, "Data Analyst"),
    ]
    counted = store.label_of(rows[2])
    assert counted is not None and counted.case == 3


def test_fingerprint_keeps_the_fields_of_a_posting_apart() -> None:
    moved = text_digest("Acme\x1fData", "Engineer", "", "unknown", "")
    assert moved != text_digest("Acme", "Data\x1fEngineer", "", "unknown", "")


def test_work_on_the_ratings_waits_for_the_write_lock(tmp_path: Path) -> None:
    path = tmp_path / "ranker.db"
    Store(path).close()
    order: list[str] = []

    def late() -> None:
        with Store(path) as other, other.locked():
            order.append("second")

    holder = sqlite3.connect(path)
    holder.execute("BEGIN IMMEDIATE")
    thread = threading.Thread(target=late)
    thread.start()
    time.sleep(0.3)
    order.append("first")
    holder.commit()
    holder.close()
    thread.join()
    assert order == ["first", "second"]


def test_two_rated_postings_that_are_linked_later_keep_one_rating(store: Store) -> None:
    first = saved(store, posting(1))
    middle = saved(store, posting(2))
    other = saved(store, posting(3, source="lever", board="northwind"))
    for row in (first, middle, other):
        store.label(row, 4, T1)
    assert [label.split for label in store.labels()] == ["dev", "dev", "test"]
    # The third posting gets the title of the first, so both are one job from now on.
    store.save(posting(3, source="lever", board="northwind", title="Role 1"), T2)
    assert [label.case for label in store.labels()] == [1, 2]
    every = store.labels(replaced=True)
    assert [(label.case, label.replaced_by) for label in every] == [(1, None), (2, None), (3, 1)]
    counted = store.label_of(other)
    assert counted is not None and (counted.case, counted.split) == (1, "dev")
    # A new rating through either posting changes the one rating that counts.
    changed = store.label(other, 1, T2)
    assert changed is not None and (changed.case, changed.fit) == (1, 1)
    assert [label.fit for label in store.labels(replaced=True)] == [1, 4, 4]
    assert store.unlabelled_groups(PROFILE_HASH, RULES) == []


def fill_two(store: Store) -> None:
    """Rate two other jobs 4, so the next first rating of 4 is the one for the test set."""
    for number in (91, 92):
        store.label(saved(store, posting(number)), 4, T1)


def test_a_copy_that_loses_its_link_is_rated_into_the_set_of_the_original(store: Store) -> None:
    fill_two(store)
    original = saved(store, posting(1, title="Data Engineer"))
    copy = saved(store, posting(2, source="lever", board="northwind", title="Data Engineer"))
    first = store.label(original, 4, T1)
    assert first is not None and first.split == "test"
    # The original gets another title, so the copy stands alone with the title that was rated.
    store.save(posting(1, title="Platform Engineer"), T2)
    assert [stored.id for stored in store.unlabelled_groups(PROFILE_HASH, RULES)] == [copy]
    # By the rounds alone it would go to the set to tune on. It follows the original.
    again = store.label(copy, 2, T2)
    assert again is not None and (again.case, again.fit, again.split) == (4, 2, "test")
    assert first == store.label_of(original)


def test_a_rated_job_posted_again_is_offered_and_goes_to_the_same_set(store: Store) -> None:
    fill_two(store)
    first = store.label(saved(store, posting(1, title="Data Engineer")), 4, T1)
    assert first is not None and first.split == "test"
    again = saved(store, posting(2, title="Data Engineer", location="Porto"))
    assert [stored.id for stored in store.unlabelled_groups(PROFILE_HASH, RULES)] == [again]
    # The same job in another place gets its own rating, in the set of the first.
    for fit in (4, 1):
        second = store.label(again, fit, T2)
        assert second is not None and (second.case, second.split) == (4, "test")
    third = store.label(saved(store, posting(3, title="Data Engineer")), 5, T2)
    assert third is not None and third.split == "test"
    # A job with another title follows the rounds as before.
    other = store.label(saved(store, posting(4)), 5, T2)
    assert other is not None and other.split == "dev"


def test_two_ratings_of_one_job_at_the_same_moment_give_one_rating(tmp_path: Path) -> None:
    path = tmp_path / "ranker.db"
    with Store(path) as store:
        row = saved(store, posting(1))
    errors: list[BaseException] = []

    def late() -> None:
        try:
            with Store(path) as other:
                other.label(row, 4, T2)
        except BaseException as error:  # noqa: BLE001
            errors.append(error)

    # A first request holds the write lock, and the second starts while it is held.
    holder = sqlite3.connect(path)
    holder.execute("BEGIN IMMEDIATE")
    thread = threading.Thread(target=late)
    thread.start()
    time.sleep(0.3)
    holder.execute(
        "INSERT INTO labels (posting_id, fit, first_fit, split, match_key, company, title,"
        " location, remote, description, labelled_at)"
        " VALUES (?, 2, 2, 'dev', '', 'c', 't', 'l', 'unknown', 'd', ?)",
        (row, T1.isoformat()),
    )
    holder.commit()
    holder.close()
    thread.join()
    assert errors == []
    with Store(path) as store:
        assert [(label.case, label.fit) for label in store.labels()] == [(1, 4)]


def test_a_rating_must_be_one_to_five(store: Store) -> None:
    row = saved(store, posting(1))
    for fit in (0, 6, -1):
        with pytest.raises(ValueError):
            store.label(row, fit, T1)
    assert store.labels() == []


def test_a_posting_that_is_not_stored_gets_no_rating(store: Store) -> None:
    assert store.label(99, 3, T1) is None
    assert store.labels() == []


def test_linked_postings_share_one_rating(store: Store) -> None:
    original = saved(store, posting(1, title="Data Engineer"))
    copy = saved(store, posting(2, source="lever", board="northwind", title="Data Engineer"))
    first = store.label(original, 4, T1)
    assert store.label_of(copy) == first
    second = store.label(copy, 2, T2)
    assert second is not None and (second.case, second.posting_id, second.fit) == (1, original, 2)
    assert len(store.labels()) == 1
    assert store.unlabelled_groups(PROFILE_HASH, RULES) == []


def test_jobs_to_rate_are_the_passing_groups_without_a_rating(store: Store) -> None:
    applied = saved(store, posting(1))
    rated = saved(store, posting(2))
    saved(store, posting(3, location="Oslo"), passed=False)
    waiting = saved(store, posting(4))
    store.decide(applied, Decision.APPLIED, T1)
    store.label(rated, 3, T1)
    ids = {stored.id for stored in store.unlabelled_groups(PROFILE_HASH, RULES)}
    # A decided job is offered too. A job the rules dropped and a rated job are not.
    assert ids == {applied, waiting}


def test_the_order_to_rate_does_not_follow_the_age_of_the_jobs(store: Store) -> None:
    for number in range(1, 13):
        saved(store, posting(number))
    groups = store.unlabelled_groups(PROFILE_HASH, RULES)
    mixed = shuffled(groups)
    assert sorted(s.id for s in mixed) == sorted(s.id for s in groups)
    assert [s.id for s in mixed] != [s.id for s in groups]
    assert [s.id for s in mixed] != sorted(s.id for s in groups)
    # The same jobs always come in the same order, so a reload shows the same job.
    assert shuffled(list(reversed(groups))) == mixed


def test_backup_holds_every_rating_with_its_text(store: Store, tmp_path: Path) -> None:
    store.label(saved(store, posting(1)), 4, T1)
    store.label(saved(store, posting(2)), 1, T2)
    path = tmp_path / "labels.jsonl"
    write_backup(store, path, T2)
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert [(line["case"], line["fit"], line["split"]) for line in lines] == [
        (1, 4, "dev"),
        (2, 1, "dev"),
    ]
    assert lines[0]["description"] == "Build models, part 1."
    assert lines[0]["labelled_at"] == T1.isoformat()
    store.label(1, 5, T2)
    write_backup(store, path, T2)
    assert json.loads(path.read_text().splitlines()[0])["fit"] == 5
    # A changed rating is the same case, so the copy is written over and none is set aside.
    assert sorted(file.name for file in tmp_path.glob("labels*")) == ["labels.jsonl"]


def test_backup_of_a_lost_database_is_kept_and_not_written_over(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    with Store(tmp_path / "ranker.db") as store:
        for number in range(1, 4):
            store.label(saved(store, posting(number)), 4, T1)
        write_backup(store, path, T1)
    three = path.read_text()
    # The database is gone, and a new one holds a single rating with the same case number.
    with Store(tmp_path / "new.db") as store:
        store.label(saved(store, posting(9)), 2, T2)
        write_backup(store, path, T2)
        write_backup(store, path, T2)
    assert len(path.read_text().splitlines()) == 1
    kept = tmp_path / "labels.20261202T080000.jsonl"
    assert kept.read_text() == three
    assert sorted(file.name for file in tmp_path.glob("labels*")) == [kept.name, "labels.jsonl"]


def test_backup_with_a_newer_rating_than_the_database_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    with Store(tmp_path / "ranker.db") as store:
        row = saved(store, posting(1))
        store.label(row, 1, T2)
        write_backup(store, path, T2)
        # The database is an older one again, in which the job still has its first rating.
        store.label(row, 4, T1)
        store.label(saved(store, posting(2)), 5, T2)
        write_backup(store, path, T2)
        assert [label.fit for label in read_backup(path)] == [4, 5]
        aside = tmp_path / "labels.20261202T080000.jsonl"
        assert [label.fit for label in read_backup(aside)] == [1]
        # A normal change is newer than the copy, so nothing more is set aside.
        store.label(row, 3, T2)
        write_backup(store, path, T2)
    assert len(list(tmp_path.glob("labels*.jsonl"))) == 2


def test_backup_with_the_same_text_from_another_company_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    with Store(tmp_path / "ranker.db") as store:
        store.label(saved(store, posting(1)), 4, T1)
        write_backup(store, path, T1)
    with Store(tmp_path / "new.db") as store:
        other = posting(1, company="Bluefjord Labs", board="bluefjordlabs")
        store.label(saved(store, other), 2, T2)
        write_backup(store, path, T2)
    kept = json.loads((tmp_path / "labels.20261202T080000.jsonl").read_text())
    assert kept["company"] == "Northwind Robotics"
    assert json.loads(path.read_text())["company"] == "Bluefjord Labs"


def test_backup_cut_off_in_the_middle_of_a_character_does_not_stop_the_next(
    tmp_path: Path,
) -> None:
    path = tmp_path / "labels.jsonl"
    damaged = b'{"case": 1, "title": "Caf\xc3'
    path.write_bytes(damaged)
    with Store(tmp_path / "ranker.db") as store:
        store.label(saved(store, posting(1)), 4, T1)
        write_backup(store, path, T1)
    assert (tmp_path / "labels.20261201T080000.jsonl").read_bytes() == damaged
    assert json.loads(path.read_text())["case"] == 1


def test_no_job_is_in_both_sets_and_a_forced_one_is_found(tmp_path: Path) -> None:
    path = tmp_path / "ranker.db"
    with Store(path) as store:
        fill_two(store)
        store.label(saved(store, posting(1, title="Data Engineer")), 4, T1)
        store.label(saved(store, posting(2, title="Data Engineer", location="Porto")), 2, T1)
        store.label(saved(store, posting(3)), 4, T1)
        assert store.set_conflicts() == []
    # The set of one rating is changed behind the back of the program.
    connection = sqlite3.connect(path)
    connection.execute("UPDATE labels SET split = 'dev' WHERE case_no = 4")
    connection.commit()
    connection.close()
    with Store(path) as store:
        assert store.set_conflicts() == [(3, 4)]


def test_the_same_text_in_both_sets_is_found_without_a_shared_title_key(store: Store) -> None:
    # A title without a word gives no key, so the second does not follow the first.
    first = saved(store, posting(1, title="???", description="Same text."))
    store.label(first, 4, T1)
    store.label(saved(store, posting(2)), 4, T1)
    other = posting(3, title="???", description="Same text.", location="Porto")
    store.label(saved(store, other), 4, T1)
    assert [label.split for label in store.labels()] == ["dev", "dev", "test"]
    assert store.set_conflicts() == [(1, 3)]


def test_linked_postings_in_both_sets_are_found(tmp_path: Path) -> None:
    path = tmp_path / "ranker.db"
    with Store(path) as store:
        store.label(saved(store, posting(1)), 4, T1)
        store.label(saved(store, posting(2)), 4, T1)
        store.label(saved(store, posting(3, source="lever", board="northwind")), 4, T1)
        store.save(posting(3, source="lever", board="northwind", title="Role 1"), T2)
        # The link put the later rating out of use, so nothing is in both sets.
        assert store.set_conflicts() == []
    connection = sqlite3.connect(path)
    connection.execute("UPDATE labels SET replaced_by = NULL")
    connection.commit()
    connection.close()
    with Store(path) as store:
        assert store.set_conflicts() == [(1, 3)]


def test_a_copy_keeps_a_text_with_an_unusual_line_separator_whole(tmp_path: Path) -> None:
    copy = tmp_path / "labels.jsonl"
    text = "First part. Second part. Third part.\x85Fourth part."
    with Store(tmp_path / "ranker.db") as store:
        store.label(saved(store, posting(1, description=text)), 4, T1)
        write_backup(store, copy, T1)
        # The copy is read back as the same rating, so it is written over and not set aside.
        write_backup(store, copy, T2)
        assert read_backup(copy) == store.labels()
    assert sorted(file.name for file in tmp_path.glob("labels*")) == ["labels.jsonl"]


def test_backup_with_a_rating_for_another_place_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    with Store(tmp_path / "ranker.db") as store:
        store.label(saved(store, posting(1)), 4, T1)
        write_backup(store, path, T1)
    with Store(tmp_path / "new.db") as store:
        store.label(saved(store, posting(1, location="Porto")), 2, T2)
        write_backup(store, path, T2)
    kept = json.loads((tmp_path / "labels.20261202T080000.jsonl").read_text())
    assert (kept["location"], kept["fit"]) == ("Lisbon", 4)


def test_restore_stops_at_an_impossible_rating_that_has_no_posting(tmp_path: Path) -> None:
    copy = tmp_path / "labels.jsonl"
    with Store(tmp_path / "ranker.db") as store:
        store.label(saved(store, posting(1)), 4, T1)
        store.label(saved(store, posting(2)), 4, T1)
        write_backup(store, copy, T1)
    first, second = copy.read_text().splitlines()
    for wrong in ('"fit": 9', '"first_fit": 0', '"split": "both"', '"case": 0'):
        name = wrong.split(":")[0]
        changed = re.sub(name + r": [^,}]+", wrong, second)
        assert changed != second
        copy.write_text(f"{first}\n{changed}\n")
        with pytest.raises(ValueError, match="line 2 is not a rating"):
            read_backup(copy)


def test_ratings_are_restored_from_the_copy_into_a_new_database(tmp_path: Path) -> None:
    copy = tmp_path / "labels.jsonl"
    with Store(tmp_path / "ranker.db") as store:
        rows = [saved(store, posting(number)) for number in (1, 2, 3)]
        linked = saved(store, posting(4, source="lever", board="northwind"))
        for row, fit in zip([*rows, linked], (4, 4, 4, 2), strict=True):
            store.label(row, fit, T1)
        store.label(rows[0], 5, T2)
        # The fourth posting is linked to the first afterwards, so its rating is replaced.
        store.save(posting(4, source="lever", board="northwind", title="Role 1"), T2)
        write_backup(store, copy, T2)
        before = store.labels(replaced=True)
    assert [label.replaced_by for label in before] == [None, None, None, 1]
    # The new database holds the same postings under other row numbers. Posting 4 has the
    # title it has now, so no posting has the text its rating was given for.
    with Store(tmp_path / "new.db") as store:
        saved(store, posting(4, source="lever", board="northwind", title="Role 1"))
        for number in (3, 2, 1):
            saved(store, posting(number))
        assert store.restore_labels(read_backup(copy)) == [4]
        after = store.labels(replaced=True)
        row_of = {label.case: store.label_of(label.posting_id) for label in after}
    assert [(label.case, label.fit, label.first_fit, label.split) for label in after] == [
        (1, 5, 4, "dev"),
        (2, 4, 4, "dev"),
        (3, 4, 4, "test"),
    ]
    assert [(label.title, label.labelled_at) for label in after] == [
        (label.title, label.labelled_at) for label in before[:3]
    ]
    assert all(found is not None and found.case == case for case, found in row_of.items())


def test_restore_refuses_a_database_that_holds_other_ratings(tmp_path: Path) -> None:
    copy = tmp_path / "labels.jsonl"
    with Store(tmp_path / "ranker.db") as store:
        store.label(saved(store, posting(1)), 4, T1)
        write_backup(store, copy, T1)
    with Store(tmp_path / "other.db") as store:
        store.label(saved(store, posting(2)), 4, T1)
        saved(store, posting(1))
        before = store.labels()
        with pytest.raises(StoreError, match="holds other ratings"):
            store.restore_labels(read_backup(copy))
        assert store.labels() == before


def test_a_partial_restore_is_completed_when_the_other_jobs_are_collected(tmp_path: Path) -> None:
    copy = tmp_path / "labels.jsonl"
    with Store(tmp_path / "ranker.db") as store:
        rows = [saved(store, posting(number)) for number in (1, 2, 3)]
        linked = saved(store, posting(4, source="lever", board="northwind"))
        for row in (*rows, linked):
            store.label(row, 4, T1)
        # Case 4 is replaced by case 1, which is the one the first restore cannot place.
        store.save(posting(4, source="lever", board="northwind", title="Role 1"), T2)
        write_backup(store, copy, T2)
        before = store.labels(replaced=True)
    assert [label.replaced_by for label in before] == [None, None, None, 1]
    with Store(tmp_path / "new.db") as store:
        for item in (posting(2), posting(3), posting(4, source="lever", board="northwind")):
            saved(store, item)
        assert store.restore_labels(read_backup(copy)) == [1]
        assert [label.replaced_by for label in store.labels(replaced=True)] == [None] * 3
        # Two ratings change in the meantime. The newer one of the database is kept.
        changed = store.label_of(1)
        assert changed is not None and changed.case == 2
        store.label(1, 1, T2)
        saved(store, posting(1))
        assert store.restore_labels(read_backup(copy)) == []
        after = store.labels(replaced=True)
        assert [(label.case, label.fit, label.split) for label in after] == [
            (1, 4, "dev"),
            (2, 1, "dev"),
            (3, 4, "test"),
            (4, 4, "dev"),
        ]
        assert [label.replaced_by for label in after] == [None, None, None, 1]
        assert store.restore_labels(read_backup(copy)) == []
        assert store.labels(replaced=True) == after


def test_restore_leaves_out_a_case_whose_number_another_rating_took(tmp_path: Path) -> None:
    copy = tmp_path / "labels.jsonl"
    with Store(tmp_path / "ranker.db") as store:
        for number in (1, 2):
            store.label(saved(store, posting(number)), 4, T1)
        write_backup(store, copy, T1)
    with Store(tmp_path / "new.db") as store:
        saved(store, posting(1))
        assert store.restore_labels(read_backup(copy)) == [2]
        new = store.label(saved(store, posting(3)), 5, T2)
        assert new is not None and new.case == 2
        saved(store, posting(2))
        assert store.restore_labels(read_backup(copy)) == [2]
        assert [label.title for label in store.labels()] == ["Role 1", "Role 3"]


def test_restore_brings_back_a_newer_rating_from_the_copy(tmp_path: Path) -> None:
    with Store(tmp_path / "ranker.db") as store:
        row = saved(store, posting(1))
        older = store.label(row, 4, T1)
        newer = store.label(row, 1, T2)
        assert older is not None and newer is not None
        store.label(row, 4, T1)
        assert store.restore_labels([newer]) == []
        assert store.labels() == [newer]
        assert store.restore_labels([older]) == []
        assert store.labels() == [newer]


def test_restored_ratings_of_jobs_that_are_linked_now_count_once(tmp_path: Path) -> None:
    copy = tmp_path / "labels.jsonl"
    twins = [posting(1, title="Data Role"), posting(2, title="Data Role", location="Porto")]
    with Store(tmp_path / "ranker.db") as store:
        for item in twins:
            store.label(saved(store, item), 4, T1)
        write_backup(store, copy, T1)
        assert len(store.labels()) == 2
    with Store(tmp_path / "new.db") as store:
        # The posting of another source comes first here, so both link to it.
        saved(store, posting(9, source="lever", board="northwind", title="Data Role"))
        for item in twins:
            saved(store, item)
        assert store.restore_labels(read_backup(copy)) == []
        assert [label.replaced_by for label in store.labels(replaced=True)] == [None, 1]
        assert [label.case for label in store.labels()] == [1]


def linked_across_sets(store: Store) -> None:
    """Case 1 (tune) and case 3 (test) become one job, and case 3 is replaced by case 1."""
    saved(store, posting(1))
    saved(store, posting(2, source="lever", board="northwind"))
    saved(store, posting(3))
    for row in (1, 3, 2):
        store.label(row, 4, T1)
    store.save(posting(1, title="Role 2"), T2)
    store.save(posting(2, source="lever", board="northwind", url="https://example.test/n"), T2)
    found = [(label.case, label.split, label.replaced_by) for label in store.labels(replaced=True)]
    assert found == [(1, "dev", None), (2, "dev", None), (3, "test", 1)]


def test_a_job_like_a_replaced_rating_goes_to_the_set_of_the_one_that_counts(
    store: Store,
) -> None:
    linked_across_sets(store)
    again = posting(4, source="lever", board="northwind", title="Role 2", location="Porto")
    label = store.label(saved(store, again), 1, T2)
    # It may be linked to case 1 already. Unlinked or not, it is never in the other set.
    assert label is not None and label.split == "dev"
    assert store.set_conflicts() == []


def test_one_job_in_both_sets_is_found_through_a_replaced_rating(tmp_path: Path) -> None:
    path = tmp_path / "ranker.db"
    with Store(path) as store:
        linked_across_sets(store)
        # A job of another row with the text of the replaced rating.
        other = posting(5, source="ashby", board="n", title="Unlike", description="Other.")
        assert store.label(saved(store, other), 2, T2) is not None
        assert store.set_conflicts() == []
    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE labels SET split = 'test', match_key ="
        " (SELECT match_key FROM labels WHERE case_no = 3) WHERE case_no = 4"
    )
    connection.commit()
    connection.close()
    with Store(path) as store:
        assert store.set_conflicts() == [(1, 4)]


def test_restore_writes_nothing_when_the_copy_holds_an_impossible_rating(tmp_path: Path) -> None:
    copy = tmp_path / "labels.jsonl"
    with Store(tmp_path / "ranker.db") as store:
        store.label(saved(store, posting(1)), 4, T1)
        store.label(saved(store, posting(2)), 4, T1)
        write_backup(store, copy, T1)
    # The copy is read first, which refuses such a line. The database refuses it as well.
    first, second = read_backup(copy)
    with Store(tmp_path / "new.db") as store:
        saved(store, posting(1))
        saved(store, posting(2))
        with pytest.raises(StoreError, match="Case 2"):
            store.restore_labels([first, replace(second, fit=9)])
        assert store.labels() == []


@pytest.mark.parametrize(
    "line",
    ["not json", "{}", '{"case": "1"}', "[1, 2]"],
)
def test_a_copy_with_a_line_that_is_no_rating_is_not_read(tmp_path: Path, line: str) -> None:
    copy = tmp_path / "labels.jsonl"
    copy.write_text(f"{line}\n")
    with pytest.raises(ValueError, match="line 1 is not a rating"):
        read_backup(copy)


def test_backup_that_cannot_be_read_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    path.write_text("not json\n")
    with Store(tmp_path / "ranker.db") as store:
        store.label(saved(store, posting(1)), 4, T1)
        write_backup(store, path, T1)
    assert (tmp_path / "labels.20261201T080000.jsonl").read_text() == "not json\n"


def test_version_4_database_is_upgraded_and_keeps_its_rows(tmp_path: Path) -> None:
    path = tmp_path / "ranker.db"
    with Store(path) as store:
        row = saved(store, posting(1))
        store.decide(row, Decision.APPLIED, T1)
    connection = sqlite3.connect(path)
    connection.execute("DROP TABLE labels")
    connection.execute("DROP TABLE outlines")
    connection.execute("DROP TABLE IF EXISTS outline_failures")
    connection.execute("DROP TABLE IF EXISTS drafts")
    connection.execute("DROP TABLE IF EXISTS scores")
    connection.execute("PRAGMA user_version = 4")
    connection.commit()
    connection.close()
    with Store(path) as store:
        assert store.count() == 1
        assert [stored.id for stored, _ in store.decided_groups(Decision.APPLIED)] == [row]
        assert store.labels() == []
        assert store.label(row, 3, T2) is not None
    connection = sqlite3.connect(path)
    assert connection.execute("PRAGMA user_version").fetchone()[0] == 9
    connection.close()


def test_version_5_database_is_upgraded_and_keeps_its_ratings(tmp_path: Path) -> None:
    path = tmp_path / "ranker.db"
    with Store(path) as store:
        first = saved(store, posting(1))
        second = saved(store, posting(2))
        store.label(first, 4, T1)
        store.label(second, 2, T2)
        store.label(saved(store, posting(3)), 5, T2)
    connection = sqlite3.connect(path)
    # A rating that another one replaced is a row too, and has to be kept.
    connection.execute("UPDATE labels SET replaced_by = 1 WHERE case_no = 3")
    connection.commit()
    connection.close()
    with Store(path) as store:
        before = store.labels(replaced=True)
    connection = sqlite3.connect(path)
    connection.execute("DROP TABLE outlines")
    connection.execute("DROP TABLE IF EXISTS outline_failures")
    connection.execute("DROP TABLE IF EXISTS drafts")
    connection.execute("DROP TABLE IF EXISTS scores")
    connection.execute("PRAGMA user_version = 5")
    connection.commit()
    connection.close()
    with Store(path) as store:
        assert [label.replaced_by for label in before] == [None, None, 1]
        assert store.labels(replaced=True) == before
        assert store.outline_of("key") is None
    connection = sqlite3.connect(path)
    assert connection.execute("PRAGMA user_version").fetchone()[0] == 9
    connection.close()
