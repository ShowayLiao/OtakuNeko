from __future__ import annotations

import argparse
import asyncio
import json
import os
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from httpx2 import AsyncClient
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

READ_ONLY_TOOLS = frozenset({"media_search", "media_get_detail", "library_list", "progress_get"})


def _is_loopback_url(url: str) -> bool:
    parsed = urlsplit(url)
    if parsed.scheme != "http" or not parsed.hostname:
        return False
    if parsed.hostname.lower() == "localhost":
        return True
    try:
        return ip_address(parsed.hostname).is_loopback
    except ValueError:
        return False


def _load_config(path: Path) -> tuple[str, str, dict[str, object]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or set(payload) != {"server_url", "operation", "arguments"}:
        raise ValueError("config must contain only server_url, operation and arguments")
    server_url = payload["server_url"]
    operation = payload["operation"]
    arguments = payload["arguments"]
    if not isinstance(server_url, str) or not _is_loopback_url(server_url):
        raise ValueError("smoke test only accepts a loopback HTTP MCP URL")
    if not isinstance(operation, str) or operation not in READ_ONLY_TOOLS:
        raise ValueError("operation must name an approved read-only MCP tool")
    if not isinstance(arguments, dict):
        raise ValueError("arguments must be an object")
    return server_url, operation, arguments


async def _run(server_url: str, operation: str, arguments: dict[str, object], token: str) -> bool:
    async with AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        timeout=10,
        follow_redirects=False,
    ) as http_client:
        transport = streamable_http_client(server_url, http_client=http_client)
        async with Client(transport, mode="legacy") as client:
            directory = await client.list_tools()
            if operation not in {tool.name for tool in directory.tools}:
                return False
            result = await client.call_tool(operation, arguments)
            envelope = result.structured_content
            return not result.is_error and isinstance(envelope, dict) and envelope.get("ok") is True


def main() -> int:
    parser = argparse.ArgumentParser(description="Run one loopback-only Business MCP read")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--mode", choices=("read-only",), required=True)
    args = parser.parse_args()
    try:
        server_url, operation, arguments = _load_config(args.config)
        bearer_token = os.environ.get("OTAKUNEKO_MCP_BEARER_TOKEN", "")
        if not bearer_token:
            raise ValueError("OTAKUNEKO_MCP_BEARER_TOKEN is required")
        succeeded = asyncio.run(_run(server_url, operation, arguments, bearer_token))
    except (OSError, ValueError):
        print("MCP smoke failed: invalid configuration or connection")
        return 2
    except Exception:
        print("MCP smoke failed: read operation unavailable")
        return 1
    if not succeeded:
        print(f"MCP smoke failed: {operation} returned a safe business error")
        return 1
    print(f"MCP smoke passed: {operation}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
