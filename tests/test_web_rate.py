"""The page where the owner rates jobs from 1 to 5. Every posting here is made up."""

import json
import re
from html import unescape
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from support import RUBRIC, points
from test_web_pages import NOW, PROFILE, add, decide, posting, site
from test_web_safety import row_id, token_of

from jobranker.judge.prompt import PROMPT_VERSION
from jobranker.models import Score
from jobranker.store import Decision, Label, Store

LONG = "Train and ship ranking models. " * 40


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "ranker.db"
    Store(path).close()
    return path


def shown(html: str) -> tuple[int, str] | None:
    """The row number and the title of the job on the page, or None when there is none."""
    title = re.search(r'<h2 class="rate-title">(.*?)</h2>', html, re.S)
    row = re.search(r'name="posting" value="(\d+)"', html)
    if title is None or row is None:
        return None
    return int(row.group(1)), unescape(title.group(1))


def labels(db: Path) -> list[Label]:
    with Store(db) as store:
        return store.labels()


def seen_of(html: str) -> str:
    """The fingerprint of the shown text that the page sends back with a rating."""
    field = re.search(r'name="seen" value="([0-9a-f]*)"', html)
    return "" if field is None else field.group(1)


def rate(client: TestClient, row: int, fit: str, **fields: str) -> int:
    """Rate as the page does: with the fingerprint of the job when the page shows it."""
    form = {"token": token_of(client, "/rate"), "posting": str(row), "fit": fit}
    # A job that waits is on the page of the next job, a rated one on its own page.
    for address in ("/rate", f"/rate?job={row}"):
        html = client.get(address).text
        job = shown(html)
        if job is not None and job[0] == row:
            form["seen"] = seen_of(html)
            break
    response = client.post("/rate", data=form | fields, follow_redirects=False)
    status: int = response.status_code
    return status


def test_page_shows_one_job_with_its_full_text(db: Path) -> None:
    add(db, posting(1, description=LONG))
    html = site(db).get("/rate").text
    assert shown(html) == (row_id(db, 1), "Role 1")
    assert "Northwind Robotics" in html and "Lisbon" in html
    # The text is shown in paragraphs, and every word of it is there.
    words = " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())
    assert LONG.strip() in words
    for fit in "12345":
        assert f'name="fit" value="{fit}"' in html
    assert "<title>0 of about 200 jobs rated | Job Ranker</title>" in html


def test_page_sets_the_sections_of_the_text_apart(db: Path) -> None:
    text = (
        "ABOUT US\nWe build tools for warehouses and ship them every week to forty sites.\n"
        "Your tasks:\nBuild <b>data</b> pipelines in Python and SQL for the planning team."
    )
    add(db, posting(1, description=text))
    html = site(db).get("/rate").text
    assert "<h3>ABOUT US</h3>" in html and "<h3>Your tasks:</h3>" in html
    assert "<p>We build tools for warehouses" in html
    # Text of a posting is never markup of the page.
    assert "<b>data</b>" not in html and "&lt;b&gt;data&lt;/b&gt;" in html


def test_page_hides_what_the_judge_said(db: Path) -> None:
    add(db, posting(1))
    with Store(db) as store:
        stored = store.get("greenhouse", "northwindrobotics", "1")
        assert stored is not None
        score = Score(
            points=points(5, 3, 4),
            reasons=("Matches the wanted roles closely.",),
            matched=("Python",),
            missing=("Kubernetes",),
            cut=False,
            model="small",
            input_tokens=1,
            output_tokens=1,
            duration_ms=1,
            cost_usd=0.0,
        )
        store.save_score(stored, score, PROFILE.judge_digest, RUBRIC.digest, PROMPT_VERSION, NOW)
    client = site(db)
    # The review page does show the answer and its reason, so the check below can fail.
    review = client.get("/").text
    assert "<strong>80</strong> of 100" in review and "Matches the wanted roles" in review
    html = client.get("/rate").text
    assert shown(html) is not None
    for hidden in ("of 100", "Role 5", "No score yet", "Matches the wanted roles", 'class="score"'):
        assert hidden not in html


def test_a_rating_is_saved_and_the_next_job_is_shown(db: Path) -> None:
    add(db, posting(1), posting(2))
    client = site(db)
    first = shown(client.get("/rate").text)
    assert first is not None
    assert rate(client, first[0], "4") == 303
    assert [(label.posting_id, label.fit) for label in labels(db)] == [(first[0], 4)]
    html = client.get("/rate").text
    second = shown(html)
    assert second is not None and second[0] != first[0]
    assert "<title>1 of about 200 jobs rated | Job Ranker</title>" in html
    # The rating just given is named, with the way back to change it.
    assert f'href="/rate?job={first[0]}"' in html
    assert re.search(r"Rated 4:\s*" + re.escape(first[1]), unescape(html))


def test_a_rating_needs_the_token_of_this_start(db: Path) -> None:
    add(db, posting(1))
    client = site(db)
    form = {"token": "wrong", "posting": str(row_id(db, 1)), "fit": "4"}
    assert client.post("/rate", data=form).status_code == 403
    assert client.post("/rate", data=form | {"token": ""}).status_code == 403
    assert labels(db) == []


@pytest.mark.parametrize("fit", ["0", "6", "", "x", "44", "-1", "4.0", " 4", "４"])
def test_a_rating_that_is_not_one_to_five_is_refused(db: Path, fit: str) -> None:
    add(db, posting(1))
    assert rate(site(db), row_id(db, 1), fit) == 400
    assert labels(db) == []


def test_only_a_job_that_is_offered_can_be_rated(db: Path) -> None:
    add(db, posting(1), posting(2, location="Oslo"))
    client = site(db)
    # Posting 2 was dropped by the rules, and no posting has row number 99.
    assert rate(client, row_id(db, 2), "3") == 404
    assert rate(client, 99, "3") == 404
    form = {"token": token_of(client, "/rate"), "posting": "one", "fit": "3"}
    assert client.post("/rate", data=form).status_code == 400
    assert labels(db) == []


@pytest.mark.parametrize(
    ("decision", "tab"), [(Decision.APPLIED, "/applied"), (Decision.DISMISSED, "/dismissed")]
)
def test_a_decided_job_is_offered_without_its_decision(
    db: Path, decision: Decision, tab: str
) -> None:
    add(db, posting(1))
    decide(db, posting(1), decision)
    client = site(db)
    # The tab of the decision shows the job with the way to undo it.
    assert 'action="/undo"' in client.get(tab).text
    html = client.get("/rate").text
    assert shown(html) == (row_id(db, 1), "Role 1")
    # The rating page shows no trace of the decision, so it cannot steer the rating.
    for trace in ('action="/undo"', "Undo", 'name="decision"', "sticker", "stamp"):
        assert trace not in html


def test_a_job_that_changed_while_the_page_was_open_is_not_rated(db: Path) -> None:
    add(db, posting(1, description="Old text."))
    client = site(db)
    row = row_id(db, 1)
    form = {
        "token": token_of(client, "/rate"),
        "posting": str(row),
        "fit": "5",
        "seen": seen_of(client.get("/rate").text),
    }
    add(db, posting(1, description="New text that nobody read."))
    response = client.post("/rate", data=form, follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "/rate?changed=1")
    assert labels(db) == []
    html = client.get("/rate?changed=1").text
    assert "that rating was not saved" in html and "New text that nobody read." in html
    # Rated from the page that shows the new text, the new text is what is kept.
    assert rate(client, row, "5") == 303
    assert [label.description for label in labels(db)] == ["New text that nobody read."]


def test_a_page_with_the_old_text_cannot_change_a_rating_of_the_new_text(db: Path) -> None:
    add(db, posting(1, description="Old text."))
    old_tab = site(db)
    row = row_id(db, 1)
    form = {
        "token": token_of(old_tab, "/rate"),
        "posting": str(row),
        "fit": "1",
        "seen": seen_of(old_tab.get("/rate").text),
    }
    add(db, posting(1, description="New text."))
    # The same dashboard, a second tab: it shows the new text and rates it.
    assert rate(old_tab, row, "5") == 303
    response = old_tab.post("/rate", data=form, follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "/rate?changed=1")
    assert [(label.fit, label.description) for label in labels(db)] == [(5, "New text.")]
    # No job is left to rate, and the page still says that the rating was not saved.
    html = old_tab.get("/rate?changed=1").text
    assert shown(html) is None and "that rating was not saved" in html


def test_page_shows_the_remote_flag_that_a_rating_keeps(db: Path) -> None:
    add(db, posting(1, remote="yes"), posting(2))
    client = site(db)
    flags = {"Role 1": "Remote: yes", "Role 2": "Remote: not stated"}
    for _ in range(2):
        html = client.get("/rate").text
        job = shown(html)
        assert job is not None and flags[job[1]] in html
        rate(client, job[0], "3")
        # The page of the rated job shows the flag that was kept.
        assert flags[job[1]] in client.get(f"/rate?job={job[0]}").text
    assert {label.title: label.remote for label in labels(db)} == {
        "Role 1": "yes",
        "Role 2": "unknown",
    }


def test_a_first_rating_without_the_shown_text_is_not_stored(db: Path) -> None:
    add(db, posting(1))
    client = site(db)
    form = {"token": token_of(client, "/rate"), "posting": str(row_id(db, 1)), "fit": "4"}
    assert client.post("/rate", data=form, follow_redirects=False).status_code == 303
    assert labels(db) == []


def test_looking_at_the_page_changes_nothing_in_the_database(db: Path) -> None:
    add(db, posting(1), posting(2))
    client = site(db)
    rate(client, row_id(db, 1), "4")
    before = db.read_bytes()
    for address in ("/rate", f"/rate?job={row_id(db, 1)}", "/rate?changed=1", "/rate?job=99"):
        assert client.get(address).status_code == 200
    assert db.read_bytes() == before


def test_linked_postings_are_rated_once(db: Path) -> None:
    add(
        db,
        posting(1, title="Data Engineer"),
        posting(2, source="lever", board="northwind", title="Data Engineer"),
    )
    client = site(db)
    first = shown(client.get("/rate").text)
    assert first is not None
    assert rate(client, first[0], "5") == 303
    assert shown(client.get("/rate").text) is None


def test_skip_shows_another_job_and_stores_nothing(db: Path) -> None:
    add(db, posting(1), posting(2))
    client = site(db)
    first = shown(client.get("/rate").text)
    assert first is not None
    form = {"token": token_of(client, "/rate"), "posting": str(first[0])}
    assert client.post("/rate/skip", data=form, follow_redirects=False).status_code == 303
    second = shown(client.get("/rate").text)
    assert second is not None and second[0] != first[0]
    assert labels(db) == []
    # With every job skipped, the skipped ones come round again.
    form = {"token": token_of(client, "/rate"), "posting": str(second[0])}
    assert client.post("/rate/skip", data=form, follow_redirects=False).status_code == 303
    assert shown(client.get("/rate").text) is not None


def test_skip_needs_the_token(db: Path) -> None:
    add(db, posting(1))
    client = site(db)
    form = {"token": "wrong", "posting": str(row_id(db, 1))}
    assert client.post("/rate/skip", data=form).status_code == 403


def test_a_rated_job_can_be_opened_again_and_changed(db: Path) -> None:
    add(db, posting(1), posting(2))
    client = site(db)
    first = shown(client.get("/rate").text)
    assert first is not None
    rate(client, first[0], "4")
    before = labels(db)[0]
    # The posting changes after the rating. The page still shows the text that was rated.
    with Store(db) as store:
        number = "1" if first[1] == "Role 1" else "2"
        store.save(posting(int(number), title="Renamed Role"), NOW)
    html = client.get(f"/rate?job={first[0]}").text
    assert shown(html) == first
    assert re.search(r'name="fit" value="4"[^>]*aria-pressed="true"', html)
    assert len(re.findall(r'aria-pressed="true"', html)) == 1
    assert 'action="/rate/skip"' not in html
    assert rate(client, first[0], "2") == 303
    after = labels(db)[0]
    assert (after.fit, after.case, after.split, after.title) == (2, 1, before.split, first[1])
    assert len(labels(db)) == 1


def test_a_job_number_without_a_rating_shows_the_next_job(db: Path) -> None:
    add(db, posting(1))
    client = site(db)
    for address in ("/rate?job=99", "/rate?job=x", "/rate?job="):
        assert shown(client.get(address).text) == (row_id(db, 1), "Role 1")


def test_page_counts_the_ratings_per_value_and_per_set(db: Path) -> None:
    add(db, *(posting(number) for number in range(1, 6)))
    client = site(db)
    for fit in ("4", "4", "4", "1"):
        job = shown(client.get("/rate").text)
        assert job is not None
        rate(client, job[0], fit)
    text = " ".join(unescape(re.sub(r"<[^>]+>", " ", client.get("/rate").text)).split())
    assert "1 × 1" in text and "4 × 3" in text and "5 × 0" in text
    assert "3 to tune on, 1 held back for the test" in text
    assert "1 left to rate" in text


def test_page_says_when_nothing_is_left(db: Path) -> None:
    client = site(db)
    assert "No jobs yet" in client.get("/rate").text
    add(db, posting(1))
    client = site(db)
    rate(client, row_id(db, 1), "3")
    html = client.get("/rate").text
    assert shown(html) is None
    assert "Every job that passed the rules is rated" in html


def test_every_rating_is_copied_to_a_file_beside_the_database(db: Path) -> None:
    add(db, posting(1))
    backup = db.parent / "labels.jsonl"
    client = site(db)
    client.get("/rate")
    assert not backup.exists()
    rate(client, row_id(db, 1), "4")
    lines = [json.loads(line) for line in backup.read_text().splitlines()]
    assert [(line["case"], line["fit"], line["title"]) for line in lines] == [(1, 4, "Role 1")]


def test_page_loads_the_key_script_and_names_the_keys(db: Path) -> None:
    add(db, posting(1))
    html = site(db).get("/rate").text
    assert '<script src="/static/rate.js" defer></script>' in html
    assert re.findall(r'data-key="([^"]+)"', html) == ["1", "2", "3", "4", "5", "s"]
    assert "<script>" not in html and "onclick" not in html
    # The script of the other pages takes over forms of this class, so none is used here.
    assert "decision" not in html
