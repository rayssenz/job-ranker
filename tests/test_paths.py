import os
from pathlib import Path
from typing import Any

import pytest

from jobranker import paths


@pytest.fixture
def elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A working folder that is no project folder, with a per-user folder beside it."""
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setattr(paths, "user_folder", lambda: tmp_path / "user")
    return work


def test_outside_a_project_folder_everything_is_in_the_user_folder(
    tmp_path: Path, elsewhere: Path
) -> None:
    user = tmp_path / "user"
    assert paths.folder() == user
    assert paths.profile() == user / "profile.yaml"
    assert paths.companies() == user / "config" / "companies.yaml"
    assert paths.searches() == user / "config" / "searches.yaml"
    assert paths.env_file() == user / ".env"
    assert paths.database() == user / "data" / "ranker.db"
    assert not user.exists()


def make_copy(folder: Path) -> None:
    (folder / "src" / "jobranker").mkdir(parents=True)
    (folder / "src" / "jobranker" / "cli.py").touch()


def test_inside_a_copy_of_the_repository_the_paths_stay_as_they_were(elsewhere: Path) -> None:
    make_copy(elsewhere)
    assert paths.profile() == Path("profile.yaml")
    assert paths.companies() == Path("config/companies.yaml")
    assert paths.searches() == Path("config/searches.yaml")
    assert paths.env_file() == Path(".env")
    assert paths.database() == Path("data/ranker.db")


def test_a_subfolder_of_a_copy_uses_the_copy(
    elsewhere: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_copy(elsewhere)
    below = elsewhere / "docs" / "specs"
    below.mkdir(parents=True)
    monkeypatch.chdir(below)
    assert paths.folder() == elsewhere


@pytest.mark.parametrize(
    "name", ["profile.yaml", "config/companies.yaml", "config/searches.yaml", "data/ranker.db"]
)
def test_files_with_common_names_do_not_make_a_folder_ours(
    tmp_path: Path, elsewhere: Path, name: str
) -> None:
    (elsewhere / name).parent.mkdir(exist_ok=True)
    (elsewhere / name).touch()
    assert paths.folder() == tmp_path / "user"


def test_a_folder_that_cannot_be_read_is_not_a_copy(
    tmp_path: Path, elsewhere: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Path.is_file raises here on Python 3.12 and 3.13. Root can read every folder, so the
    # refusal is simulated.
    real = os.stat

    def refuse(path: Any, *args: Any, **options: Any) -> os.stat_result:
        if str(path).endswith("cli.py"):
            raise PermissionError(13, "Permission denied")
        return real(path, *args, **options)

    monkeypatch.setattr(os, "stat", refuse)
    assert paths.folder() == tmp_path / "user"


def test_a_current_folder_that_is_gone_is_not_a_copy(tmp_path: Path, elsewhere: Path) -> None:
    elsewhere.rmdir()
    assert paths.folder() == tmp_path / "user"


def test_the_user_folder_is_in_the_home_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert paths.user_folder().parent == tmp_path
    assert paths.user_folder().name in (".jobranker", "jobranker")


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such owners")
@pytest.mark.parametrize("planted", [".", "src/jobranker/cli.py"])
def test_a_copy_of_another_account_is_not_used(
    tmp_path: Path, elsewhere: Path, monkeypatch: pytest.MonkeyPatch, planted: str
) -> None:
    # Its searches would run on the Apify token of the person who starts the command.
    make_copy(elsewhere)
    below = elsewhere / "below"
    below.mkdir()
    real = os.stat
    theirs = real(elsewhere / planted).st_ino

    def other_owner(path: Any, *args: Any, **options: Any) -> os.stat_result:
        found = real(path, *args, **options)
        if found.st_ino != theirs:
            return found
        return os.stat_result([*found[:4], found.st_uid + 1, *found[5:]])

    monkeypatch.setattr(os, "stat", other_owner)
    assert paths.folder() == tmp_path / "user"
    monkeypatch.chdir(below)
    assert paths.folder() == tmp_path / "user"


@pytest.mark.skipif(os.name == "nt", reason="Windows has no permission bits")
def test_a_shared_folder_such_as_tmp_is_not_a_copy(tmp_path: Path, elsewhere: Path) -> None:
    make_copy(elsewhere)
    elsewhere.chmod(0o1777)
    assert paths.folder() == tmp_path / "user"
