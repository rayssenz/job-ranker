from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from support import RUBRIC, points

from jobranker import judging
from jobranker.judge.base import Answer, JudgeFailure, LimitReached
from jobranker.judge.fake import FakeJudge
from jobranker.judge.prompt import PROMPT_VERSION
from jobranker.judging import Tally
from jobranker.models import Posting, Score
from jobranker.profile import Profile
from jobranker.rubric import Rubric
from jobranker.screening import apply_rules
from jobranker.store import Decision, Store, StoredPosting

T1 = datetime(2026, 11, 19, 8, 0, tzinfo=UTC)
PROFILE = Profile(places=["Lisbon"], skills=["Python"])
WEAK = Answer(
    points=points(1, 1, 1), reasons=["Needs five years."], matched=[], missing=["experience"]
)
Report = list[tuple[str, str | int | None]]


def now() -> datetime:
    return T1 + timedelta(days=2)


def posting(number: int, location: str = "Lisbon") -> Posting:
    return Posting(
        source="greenhouse",
        board="northwindrobotics",
        posting_id=str(number),
        company="Northwind Robotics",
        title=f"Role {number}",
        location=location,
        description="Build models.",
    )


@pytest.fixture
def store(tmp_path: Path) -> Store:
    """Five postings that pass the rules, Role 5 the newest, and one that is dropped."""
    opened = Store(tmp_path / "ranker.db")
    for number in range(1, 6):
        opened.save(posting(number), T1 + timedelta(hours=number))
    opened.save(posting(9, "Madrid"), T1)
    apply_rules(opened, PROFILE, T1)
    return opened


def run(store: Store, judge: FakeJudge, limit: int = 40) -> tuple[Tally, Report]:
    seen: Report = []

    def report(stored: StoredPosting, outcome: Score | JudgeFailure) -> None:
        said = (
            RUBRIC.total(outcome.points) if isinstance(outcome, Score) else f"fail {outcome.reason}"
        )
        seen.append((stored.posting.title, said))

    tally = judging.run(store, PROFILE, RUBRIC, judge, limit=limit, now=now, report=report)
    return tally, seen


def titles(judge: FakeJudge) -> list[str]:
    return [called.title for called in judge.calls]


def scores(store: Store) -> dict[str, int | None]:
    groups = store.review_groups(PROFILE.digest, 1)
    found = store.current_scores(
        [g.id for g in groups], PROFILE.judge_digest, RUBRIC.digest, PROMPT_VERSION
    )
    return {g.posting.title: RUBRIC.total(found[g.id].points) for g in groups if g.id in found}


def test_every_waiting_group_is_judged_once_newest_first(store: Store) -> None:
    judge = FakeJudge({"Role 3": WEAK})
    tally, seen = run(store, judge)
    assert titles(judge) == ["Role 5", "Role 4", "Role 3", "Role 2", "Role 1"]
    assert tally == Tally(scored=5, failed=0, waiting=0, stopped=None)
    assert seen == [
        ("Role 5", 100),
        ("Role 4", 100),
        ("Role 3", 0),
        ("Role 2", 100),
        ("Role 1", 100),
    ]
    assert scores(store)["Role 3"] == 0
    assert len(scores(store)) == 5


def test_second_run_judges_nothing(store: Store) -> None:
    run(store, FakeJudge())
    again = FakeJudge()
    tally, seen = run(store, again)
    assert again.calls == []
    assert seen == []
    assert tally == Tally(scored=0, failed=0, waiting=0, stopped=None)


def test_limit_judges_the_newest_and_the_next_run_goes_on(store: Store) -> None:
    first = FakeJudge()
    tally, _ = run(store, first, limit=2)
    assert titles(first) == ["Role 5", "Role 4"]
    assert tally == Tally(scored=2, failed=0, waiting=3, stopped=None)
    second = FakeJudge()
    tally, _ = run(store, second, limit=2)
    assert titles(second) == ["Role 3", "Role 2"]
    assert tally.waiting == 1


def test_decided_group_is_not_judged(store: Store) -> None:
    newest = store.review_groups(PROFILE.digest, 1)[0]
    store.decide(newest.id, Decision.DISMISSED, T1)
    judge = FakeJudge()
    run(store, judge)
    assert "Role 5" not in titles(judge)
    assert len(judge.calls) == 4


def test_another_model_judges_everything_again(store: Store) -> None:
    run(store, FakeJudge(model="model-a"))
    other = FakeJudge(model="model-b")
    run(store, other)
    assert len(other.calls) == 5
    assert judging.waiting(store, PROFILE, RUBRIC, "model-a") != []
    assert judging.waiting(store, PROFILE, RUBRIC, "model-b") == []


def test_one_failure_stores_nothing_for_it_and_the_run_goes_on(store: Store) -> None:
    judge = FakeJudge({"Role 4": JudgeFailure("timeout")})
    tally, seen = run(store, judge)
    assert len(judge.calls) == 5
    assert tally == Tally(scored=4, failed=1, waiting=1, stopped=None)
    assert ("Role 4", "fail timeout") in seen
    assert "Role 4" not in scores(store)
    # The failed posting is tried again on the next run.
    again = FakeJudge()
    assert run(store, again)[0] == Tally(scored=1, failed=0, waiting=0, stopped=None)
    assert titles(again) == ["Role 4"]


def test_three_failures_in_a_row_stop_the_run(store: Store) -> None:
    failure = JudgeFailure("bad answer")
    judge = FakeJudge({"Role 4": failure, "Role 3": failure, "Role 2": failure})
    tally, _ = run(store, judge)
    assert titles(judge) == ["Role 5", "Role 4", "Role 3", "Role 2"]
    assert tally == Tally(scored=1, failed=3, waiting=4, stopped="failures")
    assert judging.FAILURES_IN_A_ROW == 3


def test_a_success_between_failures_starts_the_count_again(store: Store) -> None:
    failure = JudgeFailure("error")
    judge = FakeJudge({"Role 5": failure, "Role 4": failure, "Role 2": failure, "Role 1": failure})
    tally, _ = run(store, judge)
    assert len(judge.calls) == 5
    assert tally == Tally(scored=1, failed=4, waiting=4, stopped=None)


def test_reached_plan_limit_stops_at_once_and_keeps_what_was_stored(store: Store) -> None:
    judge = FakeJudge({"Role 3": LimitReached()})
    tally, seen = run(store, judge)
    assert titles(judge) == ["Role 5", "Role 4", "Role 3"]
    assert tally == Tally(scored=2, failed=0, waiting=3, stopped="plan limit")
    assert [title for title, _ in seen] == ["Role 5", "Role 4"]
    assert set(scores(store)) == {"Role 5", "Role 4"}
    later = FakeJudge()
    assert run(store, later)[0] == Tally(scored=3, failed=0, waiting=0, stopped=None)
    assert titles(later) == ["Role 3", "Role 2", "Role 1"]


def test_reached_spend_limit_is_named_as_such(store: Store) -> None:
    tally, _ = run(store, FakeJudge({"Role 5": LimitReached(spend=True)}))
    assert tally == Tally(scored=0, failed=0, waiting=5, stopped="spend limit")


def test_score_is_stored_before_the_next_call(store: Store) -> None:
    class Checking(FakeJudge):
        def judge(self, posting: Posting, profile: Profile) -> Score:
            # Every earlier posting of this run already has its score.
            assert len(scores(store)) == len(self.calls)
            return super().judge(posting, profile)

    run(store, Checking())
    assert len(scores(store)) == 5


def test_postings_that_keep_failing_do_not_block_the_ones_behind_them(store: Store) -> None:
    failure = JudgeFailure("no answer")
    stuck = {"Role 5": failure, "Role 4": failure, "Role 3": failure}
    first = FakeJudge(stuck)
    assert run(store, first)[0].stopped == "failures"
    assert titles(first) == ["Role 5", "Role 4", "Role 3"]
    second = FakeJudge(stuck)
    tally, _ = run(store, second)
    assert titles(second) == ["Role 2", "Role 1", "Role 5", "Role 4", "Role 3"]
    assert (tally.scored, tally.failed, tally.waiting) == (2, 3, 3)
    assert set(scores(store)) == {"Role 2", "Role 1"}


def test_a_change_of_what_the_judge_reads_of_the_rubric_judges_again(store: Store) -> None:
    run(store, FakeJudge())
    weights, words = RUBRIC.model_dump(), RUBRIC.model_dump()
    weights["criteria"][0]["weight"] = 1
    words["criteria"][0]["description"] = "Something else."
    # New weights change only the sum, so no posting has to be read again.
    assert judging.waiting(store, PROFILE, Rubric.model_validate(weights), "fake") == []
    assert len(judging.waiting(store, PROFILE, Rubric.model_validate(words), "fake")) == 5
