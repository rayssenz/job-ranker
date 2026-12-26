"""A judge with fixed answers, for tests. It calls no model."""

from collections.abc import Mapping

from jobranker.judge import prompt
from jobranker.judge.base import Answer, JudgeFailure, to_score
from jobranker.models import Posting, Score
from jobranker.profile import Profile

_FULL = Answer(
    points={"role": 5, "skills": 5, "level": 5},
    reasons=["Fits the profile."],
    matched=[],
    missing=[],
)


class FakeJudge:
    """Answers by posting title, and with `default` for every other title."""

    def __init__(
        self,
        answers: Mapping[str, Answer | JudgeFailure] | None = None,
        default: Answer | None = None,
        model: str = "fake",
    ) -> None:
        self._answers = dict(answers or {})
        self._default = default or _FULL
        self.model = model
        self.calls: list[Posting] = []

    def judge(self, posting: Posting, profile: Profile) -> Score:
        self.calls.append(posting)
        answer = self._answers.get(posting.title, self._default)
        if isinstance(answer, JudgeFailure):
            raise answer
        _, cut = prompt.build(posting, profile)
        return to_score(answer, cut=cut, model=self.model)
