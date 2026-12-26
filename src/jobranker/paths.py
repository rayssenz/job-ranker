"""Where the private files are: in a copy of the repository, or else in one folder per user."""

import os
from pathlib import Path

import typer

EXAMPLES = Path(__file__).parent / "examples"
# This file makes a folder a copy of the repository. Names such as `config/companies.yaml` do
# not count, because a folder of another program can hold them too.
_MARKER = Path("src/jobranker/cli.py")


def user_folder() -> Path:
    """The folder of an installed copy: `~/.jobranker`, or `jobranker` in APPDATA on Windows."""
    return Path(typer.get_app_dir("jobranker", force_posix=True))


def _is_copy(folder: Path) -> bool:
    # Not Path.is_file, which raises on Python 3.12 and 3.13 when a folder cannot be read.
    return os.path.isfile(folder / _MARKER)


def folder() -> Path:
    """The copy of the repository the command is started in, else the folder of the user."""
    here = Path()
    if _is_copy(here):
        return here
    try:
        parents = Path.cwd().parents
    except OSError:
        # The current folder was deleted.
        return user_folder()
    return next((parent for parent in parents if _is_copy(parent)), user_folder())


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
