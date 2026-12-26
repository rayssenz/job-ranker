"""The starter files of `jobrank init`. A file that exists is never changed."""

import os
from pathlib import Path

from jobranker import paths
from jobranker.store import Store

_STARTERS = {
    "profile.yaml": "profile.example.yaml",
    "config/companies.yaml": "companies.example.yaml",
    "config/searches.yaml": "searches.example.yaml",
    ".env": "env.example",
}
_DATABASE = "data/ranker.db"
# The profile, the token and the database are private, so other accounts get no access.
_OWN_FOLDER = 0o700
_OWN_FILE = 0o600


def _write(descriptor: int, data: bytes) -> None:
    with os.fdopen(descriptor, "wb") as file:
        file.write(data)


def _create(path: Path, data: bytes) -> bool:
    """Create the file, or give False when the name is taken, also by a link that leads nowhere."""
    path.parent.mkdir(mode=_OWN_FOLDER, exist_ok=True)
    try:
        # O_EXCL fails when the name is taken, so nothing can be overwritten.
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _OWN_FILE)
    except FileExistsError:
        return False
    try:
        _write(descriptor, data)
    except BaseException:
        # Half a file would be kept by the next run as if it were the person's own.
        path.unlink(missing_ok=True)
        raise
    return True


def create_files(folder: Path) -> dict[str, bool]:
    """Create what is missing in the folder. Gives each name and whether it was created."""
    folder.mkdir(mode=_OWN_FOLDER, parents=True, exist_ok=True)
    if folder == paths.user_folder():
        # It may have existed before, open to others. A copy of the repository is left as it is.
        folder.chmod(_OWN_FOLDER)
    created = {
        name: _create(folder / name, (paths.EXAMPLES / example).read_bytes())
        for name, example in _STARTERS.items()
    }
    # An empty database, so the dashboard opens before anything is collected. An existing one
    # is not even opened, because opening can upgrade it.
    created[_DATABASE] = _create(folder / _DATABASE, b"")
    if created[_DATABASE]:
        with Store(folder / _DATABASE):
            pass
    return created
