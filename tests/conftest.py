import tempfile
from pathlib import Path

import nonebot

_TMP_ROOT = Path(tempfile.mkdtemp(prefix="nb_uniagent_pytest_"))
_DEFAULT_DB_URL = f"sqlite+aiosqlite:///{(_TMP_ROOT / 'default.sqlite3').as_posix()}"
_PERM_DB_URL = f"sqlite+aiosqlite:///{(_TMP_ROOT / 'uniperm.sqlite3').as_posix()}"
_AGENT_DB_URL = f"sqlite+aiosqlite:///{(_TMP_ROOT / 'uniagent.sqlite3').as_posix()}"


def pytest_configure() -> None:
    nonebot.init(
        driver="~none",
        superusers={"super1"},
        command_start={"/"},
        alembic_startup_check=False,
        sqlalchemy_database_url=_DEFAULT_DB_URL,
        sqlalchemy_binds={"uniperm": _PERM_DB_URL, "uniagent": _AGENT_DB_URL},
        uniagent={"tracing": {"enabled": False}},
    )
    nonebot.load_plugin("uniagent")

    from tarina import lang

    lang.select("en-US")
