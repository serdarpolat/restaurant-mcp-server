"""Settings from the `.env` file, the same for the POS API, the MCP server and the web chat."""

import os
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

SQLITE = "sqlite:///"


def load_env() -> None:
    """Load `.env`. Variables that are already set win over the file."""
    file = find_dotenv()
    if not file:
        return
    from_file = "DATABASE_URL" not in os.environ
    load_dotenv(file)
    url = os.environ.get("DATABASE_URL")
    if from_file and url:
        os.environ["DATABASE_URL"] = anchored(url, Path(file).parent)


def anchored(url: str, folder: Path) -> str:
    """A relative SQLite path, read from `folder`.

    An MCP client starts the server in a folder of its own choice: there, the same `.env`
    would otherwise mean another database.
    """
    path = url.removeprefix(SQLITE)
    if path == url or not path or path.startswith(("/", ":memory:", "file:")):
        return url
    if Path(path).is_absolute():
        return url
    return f"{SQLITE}{(folder / path).as_posix()}"
