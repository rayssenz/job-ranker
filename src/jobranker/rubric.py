"""The rubric: the criteria the judge gives points for, and how the points add up."""

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Self

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    ValidationError,
    model_validator,
)

from jobranker.config import Text
from jobranker.models import POINTS

# The rubric that comes with the program, and the place of a person's own one.
DEFAULT_RUBRIC = Path(__file__).with_name("rubric.yaml")
OWN_RUBRIC = Path("config/rubric.yaml")
FULL_TOTAL = 100
MAX_CRITERIA = 10


class RubricError(Exception):
    """A rubric that cannot be used. The message names the file and the field."""


class Criterion(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # The name is a key of the answer of the judge, so it is kept to one plain word.
    name: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,29}$")]
    weight: Annotated[StrictInt, Field(ge=1, le=1000)]
    description: Text
    # With the lowest points here, the total of the posting is capped.
    dealbreaker: StrictBool = False


class Rubric(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    criteria: tuple[Criterion, ...] = Field(min_length=1, max_length=MAX_CRITERIA)
    # The highest total of a posting with a dealbreaker.
    dealbreaker_cap: Annotated[StrictInt, Field(ge=0, le=FULL_TOTAL)] = 40

    @model_validator(mode="after")
    def _names_differ(self) -> Self:
        if len(set(self.names)) != len(self.names):
            raise ValueError("two criteria have the same name")
        return self

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(criterion.name for criterion in self.criteria)

    @property
    def digest(self) -> str:
        """A hash of what the judge reads of the rubric. Stored with each score.

        The weights, the dealbreakers and the cap are left out: the judge does not see them,
        and they change how stored points add up and not the points.
        """
        # Sorted, so that moving a criterion in the file makes no score stale.
        read = sorted([criterion.name, criterion.description] for criterion in self.criteria)
        return hashlib.sha256(json.dumps(read).encode()).hexdigest()

    def total(self, points: Mapping[str, int]) -> int | None:
        """The total from 0 to 100, or None when the points are for other criteria.

        The lowest points count as 0 and the highest as 100, and the weights say how much
        each criterion adds. The lowest points for a dealbreaker cap the total. Whole
        numbers only, and a half is rounded up, so the same points and the same rubric give
        the same total on every machine.
        """
        summed = self._summed(points)
        if summed is None:
            return None
        return min(summed, self.dealbreaker_cap) if self._broken(points) else summed

    def capped_by(self, points: Mapping[str, int]) -> tuple[str, ...]:
        """The dealbreakers that lowered the total, or nothing when it was not lowered."""
        summed = self._summed(points)
        if summed is None or summed <= self.dealbreaker_cap:
            return ()
        return self._broken(points)

    def _broken(self, points: Mapping[str, int]) -> tuple[str, ...]:
        return tuple(
            c.name for c in self.criteria if c.dealbreaker and points[c.name] == POINTS.start
        )

    def _summed(self, points: Mapping[str, int]) -> int | None:
        if set(points) != set(self.names):
            return None
        lowest, highest = POINTS.start, POINTS.stop - 1
        gained = sum(c.weight * (points[c.name] - lowest) for c in self.criteria)
        possible = sum(c.weight for c in self.criteria) * (highest - lowest)
        return (2 * FULL_TOTAL * gained + possible) // (2 * possible)


def default_rubric() -> Path:
    """The rubric in the current folder when there is one, else the one of the package."""
    return OWN_RUBRIC if OWN_RUBRIC.is_file() else DEFAULT_RUBRIC


def load_rubric(path: Path) -> Rubric:
    """Read the rubric, or raise `RubricError` with a short message."""
    if not path.exists():
        raise RubricError(f"{path}: not found.")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as error:
        raise RubricError(f"{path}: cannot be read ({type(error).__name__})") from None
    except (yaml.YAMLError, ValueError) as error:
        raise RubricError(f"{path}: not valid YAML ({type(error).__name__})") from None
    if not isinstance(data, dict):
        raise RubricError(f"{path}: expected a list under 'criteria:'")
    try:
        return Rubric.model_validate(data)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in issue['loc']) or 'criteria'}: {issue['msg']}"
            for issue in error.errors(include_input=False, include_url=False)
        )
        raise RubricError(f"{path}: {problems}") from None
