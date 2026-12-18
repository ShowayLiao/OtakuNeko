import signal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import uvicorn

from otakuneko_backend import dev_reload, http_api
from otakuneko_backend.mcp import server as mcp_server


@pytest.mark.parametrize("reload_enabled", [False, True])
def test_backend_reload_uses_single_worker_app_factory(
    monkeypatch: pytest.MonkeyPatch, reload_enabled: bool
) -> None:
    monkeypatch.setenv("OTAKUNEKO_DEV_RELOAD", "1" if reload_enabled else "0")
    config = SimpleNamespace(
        http_host="127.0.0.1",
        http_port=18000,
        http_tls_certfile=Path("cert.pem"),
        http_tls_keyfile=Path("key.pem"),
    )
    create_app = Mock()
    run = Mock()
    reload = Mock()
    monkeypatch.setattr(http_api.BackendConfig, "from_env", lambda: config)
    monkeypatch.setattr(http_api, "create_app", create_app)
    monkeypatch.setattr(uvicorn, "run", run)
    monkeypatch.setattr(dev_reload, "run_dev_reload", reload)

    http_api.main()

    if reload_enabled:
        create_app.assert_not_called()
        run.assert_not_called()
        options, source_dir = reload.call_args.args
        assert options.app == "otakuneko_backend.http_api:create_app"
        assert (options.host, options.port) == ("127.0.0.1", 18000)
        assert (options.ssl_certfile, options.ssl_keyfile) == ("cert.pem", "key.pem")
        assert options.factory is True
        assert options.workers == 1
        assert source_dir == Path(http_api.__file__).resolve().parents[1]
        assert options.timeout_graceful_shutdown == 5
    else:
        reload.assert_not_called()
        create_app.assert_called_once_with(config=config)
        args, options = run.call_args
        assert (options["host"], options["port"]) == ("127.0.0.1", 18000)
        assert (options["ssl_certfile"], options["ssl_keyfile"]) == ("cert.pem", "key.pem")
        assert args == (create_app.return_value,)
        assert not options.get("reload")


@pytest.mark.parametrize("catalog", ["business", "bangumi"])
def test_mcp_catalog_reload_uses_its_own_listener(
    monkeypatch: pytest.MonkeyPatch, catalog: str
) -> None:
    monkeypatch.setenv("OTAKUNEKO_DEV_RELOAD", "1")
    port = 18001 if catalog == "business" else 18002
    settings = mcp_server.MCPHTTPSettings(
        issuer_url=f"http://127.0.0.1:{port}",
        resource_server_url=f"http://127.0.0.1:{port}/mcp",
        port=port,
        catalog=catalog,
    )
    serve = AsyncMock()
    reload = Mock()
    monkeypatch.setattr(mcp_server.MCPHTTPSettings, "from_env", lambda: settings)
    monkeypatch.setattr(mcp_server, "_serve", serve)
    monkeypatch.setattr(dev_reload, "run_dev_reload", reload)

    assert mcp_server.main() == 0

    serve.assert_not_awaited()
    options, source_dir = reload.call_args.args
    assert options.app == "otakuneko_backend.mcp.server:create_configured_mcp_app"
    assert (options.host, options.port) == ("127.0.0.1", port)
    assert options.factory is True
    assert options.workers == 1
    assert source_dir == Path(mcp_server.__file__).resolve().parents[2]
    assert options.timeout_graceful_shutdown == 5


def test_reload_launcher_cleans_up_when_interrupted_during_worker_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    handlers = {signal.SIGINT: signal.default_int_handler, signal.SIGTERM: signal.SIG_DFL}
    context = Mock()
    worker = context.Process.return_value
    worker.is_alive.return_value = False

    def set_handler(signum, handler):
        previous = handlers[signum]
        handlers[signum] = handler
        return previous

    worker.start.side_effect = lambda: handlers[signal.SIGINT](signal.SIGINT, None)
    monkeypatch.setattr(dev_reload.signal, "signal", set_handler)
    monkeypatch.setattr(dev_reload.multiprocessing, "get_context", lambda _mode: context)

    dev_reload.run_dev_reload(uvicorn.Config("unused:app"), tmp_path)

    context.Event.return_value.set.assert_called_once_with()
    worker.join.assert_called_once()
    worker.close.assert_called_once_with()
    assert handlers[signal.SIGINT] is signal.default_int_handler
