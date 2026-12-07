from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from uniagent.config import Config
from uniagent.runtime import sandbox as sandbox_mod


@pytest.mark.asyncio
async def test_sandbox_runtime_docker_backend_and_shutdown():
    cfg = Config(
        uniagent_sandbox_backend="docker",
        uniagent_sandbox_image="ghcr.io/example/sandbox:latest",
        uniagent_sandbox_network="none",
    )
    store = sandbox_mod.SandboxStateStore(cfg)
    fake_docker = MagicMock()
    fake_client = object()

    with (
        patch.object(sandbox_mod, "_docker_from_env", return_value=fake_docker) as factory,
        patch.object(
            sandbox_mod.sandboxes,
            "DockerSandboxClient",
            return_value=fake_client,
            create=True,
        ) as client_cls,
        patch.object(
            sandbox_mod.sandboxes,
            "DockerSandboxClientOptions",
            side_effect=lambda **kw: SimpleNamespace(**kw),
            create=True,
        ),
    ):
        assert store.is_available() is True
        run_cfg = await store.make_run_config("sess-1")
        assert run_cfg is not None
        assert run_cfg.client is fake_client
        assert run_cfg.options.image == "ghcr.io/example/sandbox:latest"
        assert run_cfg.options.network_mode == "none"
        factory.assert_called_once()
        client_cls.assert_called_once_with(fake_docker)

        await store.shutdown_all()
        fake_docker.close.assert_called_once()


@pytest.mark.asyncio
async def test_sandbox_runtime_local_backend():
    cfg = Config(uniagent_sandbox_backend="local")
    store = sandbox_mod.SandboxStateStore(cfg)
    fake_local = object()
    with patch.object(sandbox_mod, "_UnixLocalSandboxClient", return_value=fake_local):
        assert store.is_available() is True
        run_cfg = await store.make_run_config("sess-local")
        assert run_cfg is not None
        assert run_cfg.client is fake_local


def test_sandbox_runtime_disabled_by_default():
    store = sandbox_mod.SandboxStateStore(Config())
    assert store.is_available() is False
