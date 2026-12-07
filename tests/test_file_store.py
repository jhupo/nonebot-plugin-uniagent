from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest
from agents.sandbox import SandboxAgent

from uniagent import (
    TurnContext,
    file_store,
    get_session_file,
    list_session_files,
    prepare_input,
    save_session_file,
)
from uniagent.config import Config
from uniagent.execution.prepare import prepare_agent
from uniagent.runtime.files import SessionFileStore


@dataclass
class _FakeSeg:
    type: str
    data: dict[str, object]


@pytest.mark.asyncio
async def test_session_file_store_save_lookup_quota_and_sandbox_mount(tmp_path: Path) -> None:
    from nonebot_plugin_orm import init_orm

    await init_orm()

    store = SessionFileStore(
        Config(
            uniagent_files_dir=str(tmp_path / "files"),
            uniagent_max_session_files=2,
            uniagent_file_ttl=3600,
        )
    )
    key = "test-session-files"
    first = await store.save(key, name="../report.xlsx", data=b"sheet-1")
    second = await store.save(key, name="notes.md", data=b"# Notes")
    assert first.name == "report.xlsx"
    assert first.path.is_file()
    assert await first.aread_bytes() == b"sheet-1"

    assert (await store.get_file(key)).id == second.id
    assert (await store.get_file(key, first.id)).id == first.id
    assert (await store.get_file(key, "report.xlsx")).id == first.id

    # Quota eviction keeps only the 2 newest files and removes evicted bytes from disk.
    third = await store.save(key, name="manual.pdf", data=b"%PDF-1.4")
    listed = await store.list_files(key)
    assert [f.id for f in listed] == [third.id, second.id]
    assert not first.path.exists()
    assert await store.clear_session(key) == 2
    assert await store.list_files(key) == []


@pytest.mark.asyncio
async def test_prepare_input_persists_file_and_mounts_on_sandbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nonebot_plugin_orm import init_orm

    await init_orm()
    monkeypatch.setattr(file_store._cfg, "uniagent_files_dir", str(tmp_path / "persisted"))

    key = "sandbox-upload-session"
    ctx = TurnContext(session_key=key)
    seg = _FakeSeg(type="file", data={"name": "data.xlsx", "raw": b"PK\x03\x04xlsx"})
    text = await prepare_input([seg], context=ctx)
    assert isinstance(text, str)
    assert 'name="data.xlsx"' in text
    assert "file_id=f_" in text
    assert len(ctx.attachments) == 1
    file_id = ctx.attachments[0]["file_id"]

    # Accessible across turns via public API even with a fresh TurnContext.
    fetched = await get_session_file(key, file_id)
    assert fetched is not None
    assert fetched.read_bytes() == b"PK\x03\x04xlsx"
    assert len(await list_session_files(key)) == 1

    # SandboxAgent automatically mounts uploads/ and lists files in instructions.
    sbox = SandboxAgent(name="cleaner", instructions="Clean uploaded files.")
    prepared = await prepare_agent(sbox, context=TurnContext(session_key=key))
    assert "uploads" in prepared.default_manifest.entries
    assert not prepared.default_manifest.extra_path_grants
    assert "uploads/" in prepared.instructions
    assert "data.xlsx" in prepared.instructions

    # Docker backend also receives a read-only host_path grant for /uploads.
    from uniagent.config import plugin_config

    monkeypatch.setattr(plugin_config, "uniagent_sandbox_backend", "docker")
    docker_prepared = await prepare_agent(sbox, context=TurnContext(session_key=key))
    assert any(
        g.path == "/uploads" and g.read_only
        for g in docker_prepared.default_manifest.extra_path_grants
    )

    # Also verify save_session_file top-level helper.
    extra = await save_session_file(key, name="extra.txt", data=b"hi")
    assert extra.name == "extra.txt"
    await file_store.clear_session(key)
    _ = SimpleNamespace()
