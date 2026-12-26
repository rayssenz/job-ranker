"""The starter files of `jobrank init`. A file that exists is never changed."""

from pathlib import Path

from jobranker.paths import EXAMPLES
from jobranker.store import Store

_STARTERS = {
    "profile.yaml": "profile.example.yaml",
    "config/companies.yaml": "companies.example.yaml",
    "config/searches.yaml": "searches.example.yaml",
    ".env": "env.example",
}
_DATABASE = "data/ranker.db"


def create_files(folder: Path) -> dict[str, bool]:
    """Create what is missing in the folder. Gives each name and whether it was created."""
    # Only the owner may look into a new folder, because the profile and the token are private.
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    created = {}
    for name, example in _STARTERS.items():
        path = folder / name
        path.parent.mkdir(exist_ok=True)
        text = (EXAMPLES / example).read_text(encoding="utf-8")
        try:
            # Mode x fails when the file exists, so nothing can be overwritten.
            with path.open("x", encoding="utf-8") as file:
                file.write(text)
        except FileExistsError:
            created[name] = False
        else:
            created[name] = True
    # An empty database, so the dashboard opens before anything is collected. An existing one
    # is not even opened, because opening can upgrade it.
    database = folder / _DATABASE
    created[_DATABASE] = not database.exists()
    if created[_DATABASE]:
        with Store(database):
            pass
    return created
