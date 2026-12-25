"""Small pure helpers that turn stored postings into what a card shows."""

import hashlib
import json
import re
import unicodedata
from collections.abc import Collection
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from jobranker.models import Posting
from jobranker.outlining import MAX_LINES
from jobranker.profile import Profile
from jobranker.text import contains_phrase, normalise

EXCERPT_LIMIT = 280
NEW_FOR = timedelta(hours=24)
SOURCE_NAMES = {
    "greenhouse": "company page",
    "lever": "company page",
    "ashby": "company page",
    "linkedin": "LinkedIn",
}
_LINK_SCHEMES = frozenset({"http", "https"})
# Raised when `text_lines` cuts a text in another way, so older stored titles are not used.
LINES_VERSION = 1
# The longest line that is shown as the title of a section.
TITLE_LENGTH = 100
# The longest line, in characters and in words, that can be the title of a section.
_HEADING_LENGTH = 60
_HEADING_WORDS = 8
# A title that carries no mark of its own, such as a colon, has to be this short.
_SHORT_LENGTH = 32
_SHORT_WORDS = 4
# A block longer than this is cut into paragraphs of about the second length.
_WALL_LENGTH = 600
_PARAGRAPH_LENGTH = 350
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[^\W\d_])")
# A text with fewer line breaks than this lost them on the way and gets them put back.
_FEW_BREAKS = 3
# Marks that can end a line, so a capital right after one starts the next line.
_CLOSING = frozenset(').:!?"”')
# Names written with a capital inside. They are one word and never the meeting of two lines.
_NAMES = (
    "JavaScript", "TypeScript", "GitHub", "GitLab", "LinkedIn", "PyTorch", "TensorFlow",
    "DevOps", "MLOps", "DataOps", "OpenAI", "ChatGPT", "LangChain", "FastAPI", "PowerPoint",
    "PowerBI", "SharePoint", "YouTube", "WordPress", "PostgreSQL", "MySQL", "NoSQL", "GraphQL",
    "HubSpot", "BigQuery", "CloudFormation", "DynamoDB", "MongoDB", "PySpark", "NumPy",
    "SciPy", "OpenShift", "SageMaker", "WhatsApp", "PayPal", "JetBrains", "IntelliJ",
    "iPhone", "iPad", "iPadOS", "iCloud", "iMac", "eBay", "eCommerce", "eLearning",
)  # fmt: skip
_INNER_CAPITALS = tuple(
    (name, tuple(offset for offset, char in enumerate(name) if offset and char.isupper()))
    for name in _NAMES
)


def excerpt(text: str, limit: int = EXCERPT_LIMIT) -> tuple[str, bool]:
    """The text on one line, cut at a word within the limit, and whether anything was cut."""
    line = " ".join(text.split())
    if len(line) <= limit:
        return line, False
    end = line.rfind(" ", 0, limit + 1)
    # A single word longer than the limit has no place to cut, so it is cut at the limit.
    return line[: end if end > 0 else limit], True


def _led_by_symbol(line: str) -> bool:
    return unicodedata.category(line[0]) == "So"


def _is_heading(line: str, before: str | None, after: str | None) -> bool:
    """Whether a line of a posting text reads as the title of a section.

    The stored text has one line per block and no markup, so this is a guess from the
    shape of the line: it is short, text follows it, and it is written in capitals, ends
    with a colon or a question mark, or stands alone between two longer blocks.
    """
    words = line.split()
    if after is None or len(line) > _HEADING_LENGTH or len(words) > _HEADING_WORDS:
        return False
    letters = [char for char in line if char.isalpha()]
    if len(letters) < 2:
        return False
    if line.endswith(":") or all(char.isupper() for char in letters):
        return True
    if line.endswith("?"):
        return len(line) <= _SHORT_LENGTH
    # A line led by a symbol such as an emoji is a title, unless it is one of a list of such.
    if _led_by_symbol(line):
        return not _led_by_symbol(after) and not (before and _led_by_symbol(before))
    alone = (before is None or len(before) > _HEADING_LENGTH) and len(after) > _HEADING_LENGTH
    plain = line[-1] not in ".,;!" and not any(char.isdigit() for char in line)
    short = len(line) <= _SHORT_LENGTH and len(words) <= _SHORT_WORDS
    return alone and plain and short and line[0].isupper()


def _paragraphs(line: str) -> list[str]:
    """A very long block cut into paragraphs at the ends of sentences."""
    if len(line) <= _WALL_LENGTH:
        return [line]
    parts: list[str] = []
    for sentence in _SENTENCE_END.split(line):
        if parts and len(parts[-1]) < _PARAGRAPH_LENGTH:
            parts[-1] = f"{parts[-1]} {sentence}"
        else:
            parts.append(sentence)
    return parts


def _inside_a_name(text: str, index: int) -> bool:
    """Whether the capital at `index` is the inner capital of a known name."""
    return any(
        text.startswith(name, index - offset) and _starts_a_word(text, index - offset)
        for name, offsets in _INNER_CAPITALS
        for offset in offsets
        if index >= offset
    )


def _starts_a_word(text: str, start: int) -> bool:
    """Whether a name found at `start` is a word of its own, when it begins with a small letter.

    "iPhone" is also found in "wikiPhone", where a line that ends with "wiki" met a line
    that begins with "Phone". A name with a capital at its start has its own break before it.
    """
    return text[start].isupper() or start == 0 or not text[start - 1].isalpha()


def _unglued(text: str) -> str:
    """A text that lost its line breaks, with a break put back where two lines met.

    One source gives the text of a posting without its line breaks, so the last word of a
    line and the first word of the next stand together, as in "PythonBuild". A break is
    put where a small letter or a closing mark is followed at once by a capital that
    starts a word, and before a symbol such as an emoji that follows a letter at once.
    """
    parts: list[str] = []
    start = 0
    for index in range(1, len(text) - 1):
        before, here, after = text[index - 1], text[index], text[index + 1]
        capital = here.isupper() and after.islower()
        met = before.islower() or before in _CLOSING
        symbol = unicodedata.category(here) == "So" and before.isalpha()
        if (capital and met and not _inside_a_name(text, index)) or symbol:
            parts.append(text[start:index])
            start = index
    parts.append(text[start:])
    return "\n".join(parts)


def text_lines(text: str) -> list[str]:
    """The lines of a posting text, with the breaks put back that a source dropped."""
    if text.count("\n") < _FEW_BREAKS and len(text) > _HEADING_LENGTH:
        text = _unglued(text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return [line for line in lines if line]


def outline_key(text: str) -> str:
    """Names the lines of a text, so stored titles are used only for the lines they name."""
    joined = json.dumps([LINES_VERSION, text], ensure_ascii=False)
    return hashlib.sha256(joined.encode()).hexdigest()


def outline(text: str, titles: Collection[int] | None = None) -> list[tuple[str, str]]:
    """The text of a posting as blocks to show: ("head", line) or ("text", line).

    `titles` are the numbers of the lines that a model named as titles of sections.
    Without them, and past the lines a model is sent, the titles are guessed from the shape
    of the lines. Only how the text is
    shown changes. Every character stays, in its order, and only the breaks between the
    blocks are new.
    """
    lines = text_lines(text)
    blocks: list[tuple[str, str]] = []
    for index, line in enumerate(lines):
        before = lines[index - 1] if index else None
        after = lines[index + 1] if index + 1 < len(lines) else None
        if titles is None or index >= MAX_LINES:
            head = _is_heading(line, before, after)
        else:
            # A whole paragraph is never shown as a title, whatever was named.
            head = index in titles and len(line) <= TITLE_LENGTH
        if head:
            blocks.append(("head", line))
        else:
            blocks.extend(("text", part) for part in _paragraphs(line))
    return blocks


def safe_link(url: str) -> str | None:
    """The address when it is a plain web address with a host, else None.

    A posting comes from a third party, so its link could carry a script. Anything that is
    not `http` or `https` with a host is shown as text and never as a link.
    """
    address = url.strip()
    # A browser drops tabs and line breaks inside an address, which could hide a scheme.
    if not address or any(char.isspace() or not char.isprintable() for char in address):
        return None
    try:
        parts = urlsplit(address)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme not in _LINK_SCHEMES or not host:
        return None
    return address


def age(first_seen: datetime, now: datetime) -> str:
    """How long ago a posting was first seen, in whole days."""
    days = (now - first_seen).days
    if days < 1:
        return "today"
    return "1 day ago" if days == 1 else f"{days} days ago"


def is_new(first_seen: datetime, now: datetime) -> bool:
    """Whether a posting was first seen in the last 24 hours."""
    return now - first_seen < NEW_FOR


def is_entry_level(title: str, profile: Profile) -> bool:
    """Whether the title holds a phrase from `levels.accept` of the profile."""
    words = normalise(title).split()
    return any(contains_phrase(words, phrase) for phrase in profile.levels.accept)


def matches(posting: Posting, query: str) -> bool:
    """Whether every word of the query is in the title, the company or the location."""
    text = " ".join(normalise(part) for part in (posting.title, posting.company, posting.location))
    return all(word in text for word in normalise(query).split())
