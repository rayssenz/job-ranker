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
    StrictInt,
    StringConstraints,
    ValidationError,
    model_validator,
)

from jobranker.config import Text
from jobranker.models import POINTS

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


class Rubric(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    criteria: tuple[Criterion, ...] = Field(min_length=1, max_length=MAX_CRITERIA)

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

        The weights are left out: the judge does not see them, and a new weight changes how
        stored points add up and not the points.
        """
        read = [[criterion.name, criterion.description] for criterion in self.criteria]
        return hashlib.sha256(json.dumps(read).encode()).hexdigest()

    def total(self, points: Mapping[str, int]) -> int | None:
        """The total from 0 to 100, or None when the points are for other criteria.

        The lowest points count as 0 and the highest as 100, and the weights say how much
        each criterion adds. Whole numbers only, and a half is rounded up, so the same
        points and weights give the same total on every machine.
        """
        if set(points) != set(self.names):
            return None
        lowest, highest = POINTS.start, POINTS.stop - 1
        gained = sum(c.weight * (points[c.name] - lowest) for c in self.criteria)
        possible = sum(c.weight for c in self.criteria) * (highest - lowest)
        return (2 * FULL_TOTAL * gained + possible) // (2 * possible)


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
