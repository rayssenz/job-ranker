"""The commands that count the ratings and put them back from a copy. All postings are made up."""

import sqlite3
from pathlib import Path

from test_labels import T1, T2, posting, saved
from typer.testing import CliRunner

from jobranker.cli import app
from jobranker.labels import write_backup
from jobranker.store import Store

runner = CliRunner()


def run(*arguments: str) -> tuple[int, list[str]]:
    result = runner.invoke(app, list(arguments))
    return result.exit_code, result.output.splitlines()


def rated(tmp_path: Path) -> Path:
    """A database with four rated jobs: three rated 4, and one rated 1."""
    database = tmp_path / "ranker.db"
    with Store(database) as store:
        for number, fit in ((1, 4), (2, 4), (3, 4), (4, 1)):
            store.label(saved(store, posting(number)), fit, T1)
        write_backup(store, tmp_path / "labels.jsonl", T1)
    return database


def test_labels_counts_the_ratings_per_value_and_per_set(tmp_path: Path) -> None:
    database = rated(tmp_path)
    assert run("labels", "--db", str(database)) == (
        0,
        [
            "4 of about 200 jobs rated",
            "rating 1: 1 (tune 1, test 0)",
            "rating 2: 0 (tune 0, test 0)",
            "rating 3: 0 (tune 0, test 0)",
            "rating 4: 3 (tune 2, test 1)",
            "rating 5: 0 (tune 0, test 0)",
            "tune 3, test 1",
            "replaced by a link: 0",
            "No job is in both sets.",
        ],
    )


def test_labels_fails_when_one_job_is_in_both_sets(tmp_path: Path) -> None:
    database = rated(tmp_path)
    with Store(database) as store:
        # The same job in another place. It is put into the set of the first, to tune on.
        again = store.label(saved(store, posting(5, title="Role 1", location="Porto")), 4, T2)
        assert again is not None and again.case == 5
    assert run("labels", "--db", str(database))[0] == 0
    connection = sqlite3.connect(database)
    connection.execute("UPDATE labels SET split = 'test' WHERE case_no = 5")
    connection.commit()
    connection.close()
    code, lines = run("labels", "--db", str(database))
    assert code == 1
    assert lines[-1] == "Case 1 and case 5 are one job in both sets."
    assert "No job is in both sets." not in lines


def test_labels_needs_a_database_that_exists(tmp_path: Path) -> None:
    code, lines = run("labels", "--db", str(tmp_path / "none.db"))
    assert code == 1 and "not found" in lines[0]
    assert not (tmp_path / "none.db").exists()


def test_labels_restore_puts_the_ratings_back_and_names_what_it_left_out(tmp_path: Path) -> None:
    rated(tmp_path)
    copy = tmp_path / "labels.jsonl"
    new = tmp_path / "new.db"
    with Store(new) as store:
        # Posting 2 is not stored any more, the others are, under other row numbers.
        for number in (4, 3, 1):
            saved(store, posting(number))
    code, lines = run("labels-restore", str(copy), "--db", str(new))
    assert code == 1
    assert lines == [
        "restored 3 of 4 ratings",
        "Not restored, because no stored posting has the rated text or another rating has"
        " the number: case 2. They stay in the copy. Collect again and repeat this command"
        " before you rate more jobs.",
    ]
    with Store(new) as store:
        assert [(label.case, label.fit, label.split) for label in store.labels()] == [
            (1, 4, "dev"),
            (3, 4, "test"),
            (4, 1, "dev"),
        ]
    # When the missing posting is collected, a second run completes the ratings.
    with Store(new) as store:
        saved(store, posting(2))
    assert run("labels-restore", str(copy), "--db", str(new)) == (0, ["restored 4 of 4 ratings"])


def test_labels_restore_of_a_whole_copy_ends_well(tmp_path: Path) -> None:
    rated(tmp_path)
    new = tmp_path / "new.db"
    with Store(new) as store:
        for number in (1, 2, 3, 4):
            saved(store, posting(number))
    assert run("labels-restore", str(tmp_path / "labels.jsonl"), "--db", str(new)) == (
        0,
        ["restored 4 of 4 ratings"],
    )
    with Store(tmp_path / "ranker.db") as store:
        before = store.labels()
    with Store(new) as store:
        assert store.labels() == before
    assert run("labels", "--db", str(new))[1][-1] == "No job is in both sets."


def test_labels_restore_refuses_a_file_that_is_no_copy(tmp_path: Path) -> None:
    database = tmp_path / "ranker.db"
    Store(database).close()
    wrong = tmp_path / "wrong.jsonl"
    wrong.write_text("not json\n")
    code, lines = run("labels-restore", str(wrong), "--db", str(database))
    assert code == 1 and "line 1 is not a rating" in lines[0]
    code, lines = run("labels-restore", str(tmp_path / "none.jsonl"), "--db", str(database))
    assert code == 1 and "not found" in lines[0]
