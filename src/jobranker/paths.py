"""Where the private files are: in a copy of the repository, or else in one folder per user."""

import os
import stat
import sys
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
    try:
        top, marker = os.stat(folder), os.stat(folder / _MARKER)
    except OSError:
        # The marker is missing, or a folder cannot be read.
        return False
    if not stat.S_ISREG(marker.st_mode):
        return False
    if sys.platform == "win32":
        return True
    # In a shared folder such as /tmp another account could plant a copy. Its searches would
    # then run on the token of the person who starts a command below it.
    shared = bool(top.st_mode & stat.S_ISVTX)
    return not shared and top.st_uid == marker.st_uid == os.geteuid()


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
