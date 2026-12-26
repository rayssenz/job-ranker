"""The common posting record that every source produces."""

import hashlib
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StrictInt

from jobranker.text import normalise, normalise_company

_FIELD_SEPARATOR = "\x1f"
# The points the judge can give for one criterion.
POINTS = range(1, 6)
Points = Annotated[StrictInt, Field(ge=POINTS.start, le=POINTS.stop - 1)]


class Remote(StrEnum):
    YES = "yes"
    NO = "no"
    UNKNOWN = "unknown"


class Posting(BaseModel):
    """One job posting. `board` is empty for sources that have no board."""

    model_config = ConfigDict(frozen=True)

    source: str
    board: str
    posting_id: str
    company: str
    title: str
    location: str = ""
    remote: Remote = Remote.UNKNOWN
    url: str = ""
    description: str = ""

    @property
    def content_hash(self) -> str:
        parts = (self.title, self.location, self.remote.value, self.description)
        return hashlib.sha256(_FIELD_SEPARATOR.join(parts).encode()).hexdigest()

    @property
    def match_key(self) -> str:
        """Company and title in normalised form. Empty when either has no word left."""
        company, title = normalise_company(self.company), normalise(self.title)
        if not company or not title:
            return ""
        return f"{company}|{title}"


class Score(BaseModel):
    """The points the judge gave one posting, and what the call used.

    The total is no part of it. It follows from the points and the weights of the rubric.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    points: dict[str, Points] = Field(min_length=1)
    reasons: tuple[str, ...]
    matched: tuple[str, ...]
    missing: tuple[str, ...]
    # The description was longer than the judge reads and was cut.
    cut: bool
    model: str
    input_tokens: int
    output_tokens: int
    duration_ms: int
    # A notional figure from list prices. On a plan login it is not a charge.
    cost_usd: float
