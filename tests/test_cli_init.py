import os
import stat
from pathlib import Path

import pytest
from fastapi import FastAPI
from support import routes
from typer.testing import CliRunner

from jobranker import cli, paths
from jobranker.cli import app
from jobranker.config import load_companies, load_searches, read_token
from jobranker.judge.base import JudgeUnavailable
from jobranker.profile import load_profile
from jobranker.store import Store

runner = CliRunner()
CREATED = ["profile.yaml", "config/companies.yaml", "config/searches.yaml", ".env"]


@pytest.fixture
def user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The per-user folder of an installed copy, started from a folder of no project."""
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    monkeypatch.setattr(paths, "user_folder", lambda: tmp_path / "user folder")
    monkeypatch.setattr(cli, "check_ready", lambda: None)
    return tmp_path / "user folder"


def test_init_creates_files_that_every_command_can_read(user: Path) -> None:
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0
    assert str(user) in result.output
    for name in CREATED:
        assert f"created {name}" in result.output
    assert load_profile(user / "profile.yaml").places
    assert load_companies(user / "config" / "companies.yaml")
    assert load_searches(user / "config" / "searches.yaml")
    assert read_token({}, user / ".env") is None
    with Store(user / "data" / "ranker.db") as store:
        assert store.count() == 0
    # Nothing is left in the folder the command was started from.
    assert list(Path.cwd().iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="Windows has no permission bits")
def test_only_the_owner_can_open_a_new_folder(user: Path) -> None:
    runner.invoke(app, ["init"])
    assert stat.S_IMODE(user.stat().st_mode) == 0o700


def test_init_never_overwrites_a_file(user: Path) -> None:
    (user / "config").mkdir(parents=True)
    (user / "data").mkdir()
    mine = {
        "profile.yaml": "places: [Porto]\n",
        "config/companies.yaml": "",
        ".env": "APIFY_TOKEN=secret-token\n",
        "data/ranker.db": "not a database",
    }
    for name, text in mine.items():
        (user / name).write_text(text)
    for _ in range(2):
        result = runner.invoke(app, ["init"])
        assert result.exit_code == 0
        for name, text in mine.items():
            assert f"kept    {name}" in result.output
            assert (user / name).read_text() == text
        assert "secret-token" not in result.output
    assert "kept    config/searches.yaml" in result.output


def test_init_in_a_project_folder_fills_that_folder(user: Path) -> None:
    Path("config").mkdir()
    Path("config/companies.yaml").write_text("companies: []\n")
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0
    assert str(Path.cwd()) in result.output
    assert Path("profile.yaml").is_file()
    assert Path("config/companies.yaml").read_text() == "companies: []\n"
    assert not user.exists()


def test_init_reports_a_folder_it_cannot_use(user: Path) -> None:
    user.write_text("a file")
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 1
    assert str(user) in result.output
    assert "Traceback" not in result.output


def test_init_says_when_claude_code_is_ready(user: Path) -> None:
    assert "Claude Code is ready" in runner.invoke(app, ["init"]).output


def test_init_without_claude_code_still_sets_up_the_rest(
    user: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse() -> None:
        raise JudgeUnavailable("Claude Code is not installed.")

    monkeypatch.setattr(cli, "check_ready", refuse)
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0
    assert "Claude Code is not installed." in result.output
    assert "jobrank judge" in result.output
    assert "Claude Code is ready" not in result.output
    assert (user / "profile.yaml").is_file()


def test_the_board_opens_right_after_init(user: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    served: list[FastAPI] = []
    monkeypatch.setattr(cli, "serve", lambda application, listener: served.append(application))
    runner.invoke(app, ["init"])
    result = runner.invoke(app, ["dashboard", "--no-open", "--port", "18765"])
    assert result.exit_code == 0, result.output
    assert len(served) == 1


def test_every_command_uses_the_user_folder(user: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "make_client", lambda: routes().client)
    runner.invoke(app, ["init"])
    assert runner.invoke(app, ["collect"]).exit_code == 0
    with Store(user / "data" / "ranker.db") as store:
        assert store.count() > 0
    for command in (
        ["rules"],
        ["list"],
        ["labels"],
        ["judge", "--dry-run"],
        ["outline", "--dry-run"],
    ):
        result = runner.invoke(app, command)
        assert result.exit_code == 0, result.output
    assert list(Path.cwd().iterdir()) == []


@pytest.mark.parametrize("command", ["collect", "rules", "dashboard"])
def test_before_init_the_message_names_init(user: Path, command: str) -> None:
    result = runner.invoke(app, [command])
    assert result.exit_code == 1
    assert "jobrank init" in result.output
    assert not user.exists()
