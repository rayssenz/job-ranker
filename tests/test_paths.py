from pathlib import Path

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


@pytest.mark.parametrize(
    "marker",
    ["src/jobranker/cli.py", "config/companies.yaml", "config/searches.yaml", "data/ranker.db"],
)
def test_inside_a_project_folder_the_paths_stay_as_they_were(elsewhere: Path, marker: str) -> None:
    (elsewhere / marker).parent.mkdir(parents=True)
    (elsewhere / marker).touch()
    assert paths.profile() == Path("profile.yaml")
    assert paths.companies() == Path("config/companies.yaml")
    assert paths.searches() == Path("config/searches.yaml")
    assert paths.env_file() == Path(".env")
    assert paths.database() == Path("data/ranker.db")


def test_a_profile_of_another_program_does_not_make_a_project_folder(
    tmp_path: Path, elsewhere: Path
) -> None:
    (elsewhere / "profile.yaml").write_text("theme: dark\n")
    assert paths.folder() == tmp_path / "user"


def test_the_user_folder_is_in_the_home_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert paths.user_folder().parent == tmp_path
    assert paths.user_folder().name in (".jobranker", "jobranker")
