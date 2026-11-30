import ast
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
import yaml
from pydantic import SecretStr

from tgjob.common.logging import redact_secrets
from tgjob.common.security import constant_time_token_match
from tgjob.mcp_gateway.server import create_app, create_mcp
from tgjob.settings import GatewaySettings


class StubClient:
    async def get(self, path: str, params: object = None) -> dict[str, object]:
        return {"path": path}

    async def post(self, path: str, payload: object) -> dict[str, object]:
        return {"path": path}

    async def close(self) -> None:
        return None


def test_secret_redaction() -> None:
    values = {
        "event": "x",
        "telegram_api_hash": "secret-a",
        "authorization": "Bearer secret-b",
        "mcp_token": "secret-c",
    }
    redacted = redact_secrets(None, "event", values)
    assert all("secret-" not in str(value) for value in redacted.values())
    assert constant_time_token_match("abc", "abc")
    assert not constant_time_token_match("abc", "abd")


@pytest.mark.asyncio
async def test_mcp_has_exact_allowlisted_tool_names() -> None:
    mcp = create_mcp(StubClient())  # type: ignore[arg-type]
    tools = await mcp.list_tools()
    assert {tool.name for tool in tools} == {
        "telegram_health",
        "telegram_registry_stats",
        "telegram_list_channels",
        "telegram_get_channel",
        "telegram_discover_channels",
        "telegram_preview_channel",
        "telegram_start_sync",
        "telegram_get_sync_status",
        "telegram_list_sync_runs",
        "telegram_search_messages",
        "telegram_batch_search_messages",
        "telegram_get_message",
        "telegram_recent_messages",
        "telegram_find_exact_reposts",
    }


def test_no_forbidden_telegram_calls_in_production_source() -> None:
    forbidden = {
        "send_message",
        "send_file",
        "edit_message",
        "delete_messages",
        "forward_messages",
        "pin_message",
        "unpin_message",
        "iter_dialogs",
        "get_dialogs",
        "get_contacts",
        "iter_participants",
        "get_participants",
        "send_reaction",
        "JoinChannelRequest",
        "LeaveChannelRequest",
        "InviteToChannelRequest",
        "EditAdminRequest",
        "EditChannelRequest",
        "DeleteChannelRequest",
        "SearchGlobalRequest",
    }
    found: set[str] = set()
    for path in Path("src/tgjob").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        found.update(
            node.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute) and node.attr in forbidden
        )
        found.update(
            node.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Name) and node.id in forbidden
        )
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr == "iter_messages":
                assert not (
                    node.args
                    and isinstance(node.args[0], ast.Constant)
                    and node.args[0].value is None
                )
                assert all(keyword.arg != "search" for keyword in node.keywords)
    assert found == set()


def test_gateway_source_has_no_telethon_import() -> None:
    for path in Path("src/tgjob/mcp_gateway").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all(not item.name.startswith("telethon") for item in node.names)
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("telethon")
                assert not (node.module or "").startswith("tgjob.telegram")


def test_gateway_dependency_graph_does_not_load_telethon() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import tgjob.mcp_gateway.server; "
            "assert not any(x == 'telethon' or x.startswith('telethon.') for x in sys.modules)",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_demo_compose_has_no_telegram_credentials() -> None:
    compose = yaml.safe_load(Path("docker-compose.demo.yml").read_text(encoding="utf-8"))
    reader = compose["services"]["tg-reader"]
    gateway = compose["services"]["mcp-gateway"]
    assert "ports" not in reader
    assert all(not key.startswith("TELEGRAM_") for key in reader["environment"])
    assert all(not key.startswith("TELEGRAM_") for key in gateway["environment"])
    assert gateway.get("volumes") is None
    dockerfile = Path("Dockerfile.demo").read_text(encoding="utf-8")
    assert "--extra reader" not in dockerfile
    assert "TELEGRAM_" not in dockerfile


def test_dockerignore_excludes_sessions_and_secrets() -> None:
    ignore = Path(".dockerignore").read_text(encoding="utf-8")
    for pattern in (".env", "*.session", "*.session-journal", "*.db", "data"):
        assert pattern in ignore
    gitignore = Path(".gitignore").read_text(encoding="utf-8")
    for pattern in (".env", "*.session", "*.db", ".venv/"):
        assert pattern in gitignore


def test_gateway_image_does_not_install_reader_extra() -> None:
    dockerfile = Path("Dockerfile.mcp").read_text(encoding="utf-8")
    assert "--extra reader" not in dockerfile
    assert "TELEGRAM_" not in dockerfile


@pytest.mark.asyncio
async def test_gateway_bearer_auth_protects_mcp_route() -> None:
    settings = GatewaySettings(
        app_env="test", mcp_auth_token=SecretStr("mcp-secret"), _env_file=None
    )
    app = create_app(settings, StubClient())  # type: ignore[arg-type]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        assert (await client.get("/health")).status_code == 200
        denied = await client.get("/mcp", headers={"Authorization": "Bearer wrong"})
        assert denied.status_code == 401


def test_compose_isolates_reader_and_gateway_secrets() -> None:
    compose = yaml.safe_load(Path("docker-compose.yml").read_text(encoding="utf-8"))
    reader = compose["services"]["tg-reader"]
    gateway = compose["services"]["mcp-gateway"]
    assert "ports" not in reader
    assert set(reader["networks"]) == {"backend", "telegram_egress"}
    assert gateway.get("volumes") is None
    assert not any(key.startswith("TELEGRAM_") for key in gateway["environment"])
    assert reader["environment"]["MCP_MAX_SEARCH_RESULTS"] == "${MCP_MAX_SEARCH_RESULTS:-200}"
    assert reader["environment"]["MAX_MESSAGE_RESPONSE_CHARS"] == (
        "${MAX_MESSAGE_RESPONSE_CHARS:-12000}"
    )
    assert gateway["environment"]["MCP_MAX_BATCH_SEARCHES"] == ("${MCP_MAX_BATCH_SEARCHES:-20}")
    assert compose["networks"]["backend"]["internal"] is True
    assert "telegram_egress" not in gateway["networks"]
