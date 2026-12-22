"""The `.env` file means the same for every program, wherever it is started."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from pos_api.env import anchored

SRC = Path(__file__).parents[1] / "src"

# What each command does before it serves, without creating demo data.
START = """
import sys, types, dotenv
dotenv.find_dotenv = lambda *a, **k: sys.argv[1]
{program}
from pos_mcp import api
if {embedded} and not api.POS_API_URL:
    seed = types.ModuleType("pos_api.db.seed")  # not imported: that would open the database
    seed.ensure_demo_data = lambda: "skipped"
    sys.modules["pos_api.db.seed"] = seed
    api.prepare_embedded()
from pos_api.db.database import engine
print(api.POS_API_URL, engine.url.database, sep="|")
"""
PROGRAMS = {
    "api": ("import pos_api.cli", False),
    "mcp": ("import pos_mcp.server", True),
    "web": ("import pos_web.cli", True),
}


def start(program: str, tmp_path: Path, env_file: str, **env: str) -> list[str]:
    """[POS_API_URL, database file] of a program started in a folder without the `.env`."""
    project, elsewhere, home = (tmp_path / n for n in ("project", "elsewhere", "home"))
    for folder in (project, elsewhere, home):
        folder.mkdir()
    (project / ".env").write_text(env_file, encoding="utf-8")
    clean = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "POS_API_URL")}
    clean |= {"PYTHONPATH": str(SRC), "HOME": str(home), "USERPROFILE": str(home)}
    code, embedded = PROGRAMS[program]
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            START.format(program=code, embedded=embedded),
            str(project / ".env"),
        ],
        check=False,
        cwd=elsewhere,
        env=clean | env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip().split("|")


@pytest.mark.parametrize("program", PROGRAMS)
def test_every_program_opens_the_database_of_the_env_file(program, tmp_path):
    _, database = start(program, tmp_path, "DATABASE_URL=sqlite:///./restaurant.db\n")
    assert Path(database) == tmp_path / "project" / "restaurant.db"


def test_without_the_setting_the_web_chat_keeps_its_own_database(tmp_path):
    _, database = start("web", tmp_path, "RESTAURANT_TZ=Europe/Istanbul\n")
    assert Path(database) == tmp_path / "home" / ".restaurant-mcp-server" / "restaurant.db"


def test_the_api_address_of_the_env_file_is_used(tmp_path):
    url, _ = start("web", tmp_path, "POS_API_URL=http://127.0.0.1:8000\n")
    assert url == "http://127.0.0.1:8000"


def test_the_environment_wins_over_the_env_file(tmp_path):
    other = f"sqlite:///{(tmp_path / 'other.db').as_posix()}"
    _, database = start("web", tmp_path, "DATABASE_URL=sqlite:///./a.db\n", DATABASE_URL=other)
    assert Path(database) == tmp_path / "other.db"


@pytest.mark.parametrize(
    "url",
    [
        "sqlite:////data/restaurant.db",
        "sqlite:///:memory:",
        "sqlite://",
        "postgresql://localhost/pos",
        f"sqlite:///{Path.cwd().as_posix()}/restaurant.db",
    ],
)
def test_other_addresses_stay_as_they_are(url, tmp_path):
    assert anchored(url, tmp_path) == url
