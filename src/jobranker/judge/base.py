"""What every judge shares: the answer, the ways a call can fail and the interface."""

from typing import Annotated, Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from jobranker.models import POINTS, Points, Posting, Score
from jobranker.profile import Profile
from jobranker.rubric import Rubric

MAX_REASONS = 3
REASON_LENGTH = 300
MAX_REQUIREMENTS = 30
REQUIREMENT_LENGTH = 100

_Reason = Annotated[str, StringConstraints(min_length=1, max_length=REASON_LENGTH)]
_Requirement = Annotated[str, StringConstraints(max_length=REQUIREMENT_LENGTH)]


class Answer(BaseModel):
    """What the model has to return. Anything else is a failed call."""

    model_config = ConfigDict(extra="forbid", strict=True)

    points: dict[str, Points] = Field(min_length=1)
    reasons: list[_Reason] = Field(min_length=1, max_length=MAX_REASONS)
    matched: list[_Requirement] = Field(max_length=MAX_REQUIREMENTS)
    missing: list[_Requirement] = Field(max_length=MAX_REQUIREMENTS)


# The same limits in the form the model provider reads. Written out, so the text that goes
# over the wire does not change with a new version of a library.
_REQUIREMENTS: dict[str, Any] = {
    "type": "array",
    "maxItems": MAX_REQUIREMENTS,
    "items": {"type": "string", "maxLength": REQUIREMENT_LENGTH},
}


def answer_schema(rubric: Rubric) -> dict[str, Any]:
    """The form of an answer, with one number for each criterion of this rubric."""
    points = {"type": "integer", "enum": list(POINTS)}
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["matched", "missing", "reasons", "points"],
        # The points come last, so the model writes down what it found before it gives them.
        "properties": {
            "matched": _REQUIREMENTS,
            "missing": _REQUIREMENTS,
            "reasons": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_REASONS,
                "items": {"type": "string", "minLength": 1, "maxLength": REASON_LENGTH},
            },
            "points": {
                "type": "object",
                "additionalProperties": False,
                "required": list(rubric.names),
                "properties": {name: points for name in rubric.names},
            },
        },
    }


# A failure is reported with one of these words and never with text from a posting or a model.
REASONS = frozenset({"timeout", "not JSON", "no answer", "bad answer", "error", "plan limit"})


class JudgeFailure(Exception):
    """One call gave no usable answer. The posting is judged again on a later run."""

    def __init__(self, reason: str) -> None:
        if reason not in REASONS:
            raise ValueError("a failure reason is one of the fixed words")
        super().__init__(reason)
        self.reason = reason


def read_answer(data: object, rubric: Rubric) -> Answer:
    """The answer of a model, when it has points for exactly the criteria of the rubric."""
    try:
        answer = Answer.model_validate(data)
    except ValidationError:
        raise JudgeFailure("bad answer") from None
    if set(answer.points) != set(rubric.names):
        raise JudgeFailure("bad answer")
    return answer


class LimitReached(JudgeFailure):
    """A usage limit of the account is reached, so no further call can succeed for now.

    `spend` is set when the limit is a spend limit. That limit exists only when the account
    pays for use beyond the plan.
    """

    def __init__(self, *, spend: bool = False) -> None:
        super().__init__("plan limit")
        self.spend = spend


class JudgeUnavailable(Exception):
    """The judge cannot start. The message is a fixed sentence that is shown to the user."""


class Judge(Protocol):
    """Anything that can score one posting."""

    model: str

    def judge(self, posting: Posting, profile: Profile) -> Score: ...


def to_score(
    answer: Answer,
    *,
    cut: bool,
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    duration_ms: int = 0,
    cost_usd: float = 0.0,
) -> Score:
    """The answer of the model together with what the call used."""
    return Score(
        points=answer.points,
        reasons=tuple(answer.reasons),
        matched=tuple(answer.matched),
        missing=tuple(answer.missing),
        cut=cut,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        duration_ms=duration_ms,
        cost_usd=cost_usd,
    )
