"""Where the private files are: in a project folder, or else in one folder per user."""

from pathlib import Path

import typer

EXAMPLES = Path(__file__).parent / "examples"
# One of these in the current folder makes it a project folder. A `profile.yaml` alone does not,
# because other programs use that name too.
_MARKERS = (
    "src/jobranker/cli.py",
    "config/companies.yaml",
    "config/searches.yaml",
    "data/ranker.db",
)


def user_folder() -> Path:
    """The folder of an installed copy: `~/.jobranker`, or `jobranker` in APPDATA on Windows."""
    return Path(typer.get_app_dir("jobranker", force_posix=True))


def folder() -> Path:
    """The current folder when it is a project folder, else the folder of the user."""
    here = Path()
    return here if any((here / marker).is_file() for marker in _MARKERS) else user_folder()


def profile() -> Path:
    return folder() / "profile.yaml"


def companies() -> Path:
    return folder() / "config" / "companies.yaml"


def searches() -> Path:
    return folder() / "config" / "searches.yaml"


def env_file() -> Path:
    return folder() / ".env"


def database() -> Path:
    return folder() / "data" / "ranker.db"
