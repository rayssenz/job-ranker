"""Section titles named by a model, and the command that asks for them. All postings are made up."""

import sqlite3
from collections.abc import Sequence
from pathlib import Path

import pytest
from test_cli import JUDGE_PROFILE, rules_setup
from test_web_pages import NOW, add, posting, site
from typer.testing import CliRunner

from jobranker import cli, judging, outlining
from jobranker.cli import app
from jobranker.judge.base import JudgeFailure, JudgeUnavailable, LimitReached
from jobranker.outlining import Titles, build, read_titles
from jobranker.store import Store
from jobranker.web import view

runner = CliRunner()

TEXT = "\n".join(
    [
        "We build tools for warehouses and ship them every week to forty sites in six countries.",
        "What you do",
        "Build pipelines",
        "Write tests",
        "What we offer",
        "Good coffee",
        "A laptop",
    ]
)


def save(store: Store, key: str, titles: Sequence[int]) -> None:
    store.save_outline(
        key,
        titles,
        model="small",
        prompt_version=1,
        input_tokens=9,
        output_tokens=2,
        duration_ms=30,
        cost_usd=0.001,
        now=NOW,
    )


def test_prompt_holds_numbered_line_starts_and_nothing_else() -> None:
    long = "Build data pipelines in Python and SQL for the planning team. " * 5
    text = build(["About us", long.strip()])
    assert text.splitlines() == [
        "<posting>",
        "0: About us",
        f"1: {long[: outlining.LINE_LENGTH]}…",
        "</posting>",
    ]
    assert len(build([f"line {number}" for number in range(400)]).splitlines()) == 252


def test_answer_gives_the_line_numbers_that_exist_once_and_in_order() -> None:
    assert read_titles({"titles": [5, 2, 2, 99, -1, 0]}, 8) == (0, 2, 5)
    assert read_titles({"titles": []}, 8) == ()
    # Only the first lines of a long text are sent. A number past them names no sent line.
    last = outlining.MAX_LINES - 1
    assert read_titles({"titles": [last, last + 1, 300]}, 400) == (last,)


@pytest.mark.parametrize(
    "answer", [None, [], {}, {"titles": "2"}, {"titles": [1, "2"]}, {"titles": [True]}]
)
def test_an_answer_that_names_no_numbers_is_a_failure(answer: object) -> None:
    with pytest.raises(JudgeFailure):
        read_titles(answer, 8)


def test_named_titles_are_shown_in_place_of_the_guess() -> None:
    lines = view.text_lines(TEXT)
    assert lines[1] == "What you do" and lines[4] == "What we offer"
    # By its shape, no line of this text is a title.
    assert all(kind == "text" for kind, _ in view.outline(TEXT))
    heads = [line for kind, line in view.outline(TEXT, (1, 4)) if kind == "head"]
    assert heads == ["What you do", "What we offer"]
    # A long paragraph is never shown as a title, also when it was named.
    long = "\n".join(["Build data pipelines in Python and SQL for the planning team. " * 2, TEXT])
    assert all(kind == "text" for kind, _ in view.outline(long, (0,)))


def test_the_key_of_a_text_follows_the_text_and_the_way_lines_are_cut(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = view.outline_key(TEXT)
    assert key == view.outline_key(TEXT) and key != view.outline_key(TEXT + " ")
    monkeypatch.setattr(view, "LINES_VERSION", view.LINES_VERSION + 1)
    assert view.outline_key(TEXT) != key


def test_stored_titles_are_found_by_the_key_of_the_text(tmp_path: Path) -> None:
    with Store(tmp_path / "ranker.db") as store:
        assert store.outline_of("key") is None
        save(store, "key", (2, 5))
        assert store.outline_of("key") == (2, 5)
        save(store, "key", ())
        assert store.outline_of("key") == ()


def test_rating_page_shows_the_stored_titles(tmp_path: Path) -> None:
    db = tmp_path / "ranker.db"
    add(db, posting(1, description=TEXT))
    assert "<h3>" not in site(db).get("/rate").text
    with Store(db) as store:
        save(store, view.outline_key(TEXT), (1, 4))
    html = site(db).get("/rate").text
    assert "<h3>What you do</h3>" in html and "<h3>What we offer</h3>" in html
    assert html.count("<h3>") == 2


class FakeOutliner:
    """Names line 0 of every text, or fails as told. Keeps what it was sent."""

    def __init__(self, failures: Sequence[Exception] = ()) -> None:
        self.model = ""
        self.sent: list[list[str]] = []
        self._failures = list(failures)

    def titles(self, lines: Sequence[str]) -> Titles:
        self.sent.append(list(lines))
        if self._failures:
            raise self._failures.pop(0)
        return Titles((0,), self.model, 100, 5, 1500, 0.002)


def setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake: FakeOutliner | Exception
) -> tuple[Path, Path]:
    database, profile = rules_setup(tmp_path, monkeypatch)
    profile.write_text(JUDGE_PROFILE)
    # The two jobs that pass the rules get a text. A job without one has no titles to name.
    with Store(database) as store:
        for number, title, place in (("1", "Junior Data Engineer", "Lisbon"),):
            stored = store.get("greenhouse", "northwindrobotics", number)
            assert stored is not None and stored.posting.title == title
            store.save(stored.posting.model_copy(update={"description": TEXT}), NOW)
            assert place in stored.posting.location
        other = store.get("greenhouse", "northwindrobotics", "4")
        assert other is not None
        store.save(other.posting.model_copy(update={"description": f"{TEXT}\nApply."}), NOW)

    def make_outliner(model: str) -> FakeOutliner:
        if isinstance(fake, Exception):
            raise fake
        fake.model = model
        return fake

    monkeypatch.setattr(cli, "make_outliner", make_outliner)
    return database, profile


def outline(database: Path, profile: Path, *extra: str) -> tuple[int, list[str]]:
    arguments = ["outline", "--db", str(database), "--profile", str(profile), *extra]
    result = runner.invoke(app, arguments)
    return result.exit_code, result.output.splitlines()


def stored_outlines(database: Path) -> list[tuple[str, str]]:
    connection = sqlite3.connect(database)
    rows = connection.execute("SELECT titles, model FROM outlines").fetchall()
    connection.close()
    return rows


def test_outline_stores_titles_for_the_next_jobs_and_prints_what_it_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeOutliner()
    database, profile = setup(tmp_path, monkeypatch, fake)
    assert outline(database, profile, "--dry-run") == (0, ["2 texts wait for titles"])
    assert fake.sent == [] and stored_outlines(database) == []
    code, lines = outline(database, profile, "--limit", "1", "--model", "model-b")
    assert code == 0
    assert lines == [
        "1: 1 titles",
        "done 1, failed 0, waiting 1",
        "tokens in 100, out 5, 1.5 s, notional cost $0.0020",
    ]
    assert stored_outlines(database) == [("[0]", "model-b")]
    # A second run takes the job that is left, and a third finds nothing to do.
    assert outline(database, profile)[1][1] == "done 1, failed 0, waiting 0"
    assert outline(database, profile)[1][0] == "done 0, failed 0, waiting 0"
    assert len(fake.sent) == 2


def test_outline_sends_no_profile_and_prints_no_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeOutliner()
    database, profile = setup(tmp_path, monkeypatch, fake)
    profile.write_text(JUDGE_PROFILE + "roles: [zebra keeper]\n")
    code, lines = outline(database, profile)
    assert code == 0 and len(fake.sent) == 2
    # What was sent are lines of the stored texts. Nothing of the profile is among them.
    sent = " ".join(line for lines_sent in fake.sent for line in lines_sent)
    assert sent and "zebra" not in sent and "Python" not in sent
    # The command prints counts and no word of a posting.
    assert not any("Northwind" in line or "Engineer" in line for line in lines)


def test_outline_stops_at_the_plan_limit_and_after_three_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database, profile = setup(tmp_path, monkeypatch, FakeOutliner([LimitReached()]))
    code, lines = outline(database, profile)
    assert code == 1 and lines[0] == "done 0, failed 0, waiting 2"
    assert "plan limit" in lines[-1]
    assert stored_outlines(database) == []
    failing = FakeOutliner([JudgeFailure("timeout")])
    database, profile = setup(tmp_path, monkeypatch, failing)
    code, lines = outline(database, profile)
    assert code == 0
    assert lines[:3] == ["failed: timeout", "1: 1 titles", "done 1, failed 1, waiting 1"]


def test_outline_stops_at_a_spend_limit_and_says_that_calls_may_be_billed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeOutliner([LimitReached(spend=True)])
    database, profile = setup(tmp_path, monkeypatch, fake)
    code, lines = outline(database, profile)
    assert code == 1 and lines[0] == "done 0, failed 0, waiting 2"
    assert lines[-1] == cli.STOP_MESSAGES[judging.SPEND_LIMIT]
    assert "calls may have been billed" in lines[-1]
    # The run stopped at the first call and stored nothing.
    assert len(fake.sent) == 1 and stored_outlines(database) == []


def test_outline_sends_a_text_that_two_jobs_share_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeOutliner()
    database, profile = setup(tmp_path, monkeypatch, fake)
    with Store(database) as store:
        other = store.get("greenhouse", "northwindrobotics", "4")
        assert other is not None
        store.save(other.posting.model_copy(update={"description": TEXT}), NOW)
    assert outline(database, profile, "--dry-run") == (0, ["1 text waits for titles"])
    code, lines = outline(database, profile)
    assert code == 0 and lines[1] == "done 1, failed 0, waiting 0"
    assert len(fake.sent) == 1 and len(stored_outlines(database)) == 1


def test_outline_does_not_start_when_claude_code_is_not_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database, profile = setup(tmp_path, monkeypatch, JudgeUnavailable("Not signed in."))
    assert outline(database, profile) == (1, ["Not signed in."])


def test_outline_puts_a_text_that_failed_behind_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeOutliner([JudgeFailure("timeout")])
    database, profile = setup(tmp_path, monkeypatch, fake)
    assert outline(database, profile, "--limit", "1")[1][1] == "done 0, failed 1, waiting 2"
    # The next run takes the other text first, and the one that failed gets its turn after it.
    assert outline(database, profile, "--limit", "1")[1][1] == "done 1, failed 0, waiting 1"
    assert outline(database, profile, "--limit", "1")[1][1] == "done 1, failed 0, waiting 0"
    assert fake.sent[0] == fake.sent[2] != fake.sent[1]
    with Store(database) as store:
        assert store.outline_failures() == {}


def test_titles_past_the_lines_the_model_saw_are_still_guessed() -> None:
    lines = [f"Item {number} of a long list." for number in range(outlining.MAX_LINES)]
    text = "\n".join(["ABOUT US", *lines, "WHAT WE OFFER", "Good coffee and a laptop."])
    heads = [line for kind, line in view.outline(text, (1,)) if kind == "head"]
    # The model named line 1 and not line 0. Its word counts for every line it was sent.
    assert heads == ["Item 0 of a long list.", "WHAT WE OFFER"]


def test_version_6_database_is_upgraded_and_keeps_its_titles(tmp_path: Path) -> None:
    path = tmp_path / "ranker.db"
    with Store(path) as store:
        save(store, "key", (2, 5))
    connection = sqlite3.connect(path)
    connection.execute("DROP TABLE IF EXISTS outline_failures")
    connection.execute("DROP TABLE IF EXISTS drafts")
    connection.execute("DROP TABLE IF EXISTS scores")
    connection.execute("PRAGMA user_version = 6")
    connection.commit()
    connection.close()
    with Store(path) as store:
        assert store.outline_of("key") == (2, 5)
        assert store.outline_failures() == {}
        store.record_outline_failure("other", NOW)
        store.record_outline_failure("other", NOW)
        assert store.outline_failures() == {"other": 2}
