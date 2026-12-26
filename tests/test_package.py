"""The built package: what is in it, and that it works without the repository."""

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from test_repo_hygiene import is_private

ROOT = Path(__file__).resolve().parents[1]
PLANTED = "planted-private-text"
UV = shutil.which("uv")

pytestmark = pytest.mark.skipif(UV is None, reason="needs uv")


def listed_files() -> list[str]:
    """Every file git tracks or would add. An ignored file is not among them."""
    command = ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    out = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True)
    return [path for path in out.stdout.split("\0") if path and (ROOT / path).is_file()]


@pytest.fixture(scope="module")
def wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A wheel built from a copy of the repository that also holds private files."""
    copy = tmp_path_factory.mktemp("copy")
    for name in listed_files():
        (copy / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, copy / name)
    for folder in (copy, copy / "src" / "jobranker", copy / "src" / "jobranker" / "examples"):
        (folder / "data").mkdir()
        for name in ("profile.yaml", "companies.yaml", "searches.yaml", ".env", "labels.jsonl"):
            (folder / name).write_text(PLANTED)
        (folder / "data" / "ranker.db").write_text(PLANTED)
    out = tmp_path_factory.mktemp("dist")
    assert UV is not None
    subprocess.run([UV, "build", "--wheel", "--out-dir", str(out), str(copy)], check=True)
    [built] = out.glob("*.whl")
    return built


def test_wheel_holds_the_files_of_the_package_and_nothing_private(wheel: Path) -> None:
    with zipfile.ZipFile(wheel) as archive:
        names = [name for name in archive.namelist() if ".dist-info/" not in name]
        texts = [archive.read(name) for name in archive.namelist()]
    package = [n.removeprefix("src/") for n in listed_files() if n.startswith("src/jobranker/")]
    assert sorted(names) == sorted(package)
    assert [name for name in names if is_private(name)] == []
    assert not any(PLANTED.encode() in text for text in texts)
    for needed in ("templates/cards.html", "static/dashboard.css", "static/icon.svg"):
        assert f"jobranker/web/{needed}" in names
    assert "jobranker/examples/profile.example.yaml" in names


def test_installed_wheel_sets_itself_up_outside_the_repository(wheel: Path, tmp_path: Path) -> None:
    assert UV is not None
    work = tmp_path / "work"
    work.mkdir()
    cache = subprocess.run([UV, "cache", "dir"], capture_output=True, text=True, check=True)
    home = {"HOME": str(tmp_path), "APPDATA": str(tmp_path), "USERPROFILE": str(tmp_path)}
    result = subprocess.run(
        [UV, "tool", "run", "--python", sys.executable, "--from", str(wheel), "jobrank", "init"],
        cwd=work,
        env={**os.environ, **home, "UV_CACHE_DIR": cache.stdout.strip()},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "created profile.yaml" in result.stdout
    assert list(work.iterdir()) == []
