# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``openconstructionerp-mcp``: a stdio MCP server that relays to a running instance.

For MCP clients that start servers as a local process. It holds no data and no
database connection: every message goes to ``<url>/mcp`` with the API key, so
the instance's permissions apply exactly as over HTTP.

Usage::

    OPENCONSTRUCTIONERP_URL=https://erp.example.com OPENCONSTRUCTIONERP_TOKEN=oe_... openconstructionerp-mcp
    openconstructionerp-mcp --url http://localhost:8000 --token oe_...
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

ENV_URL = "OPENCONSTRUCTIONERP_URL"
ENV_TOKEN = "OPENCONSTRUCTIONERP_TOKEN"
DEFAULT_URL = "http://localhost:8000"


def endpoint_url(url: str) -> str:
    """``https://host`` -> ``https://host/mcp``; a URL already ending in /mcp is kept."""
    base = url.strip().rstrip("/")
    return base if base.endswith("/mcp") else base + "/mcp"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Command line, with environment fallbacks."""
    parser = argparse.ArgumentParser(
        prog="openconstructionerp-mcp",
        description="Relay MCP over stdio to an OpenConstructionERP instance.",
    )
    parser.add_argument("--url", default=os.environ.get(ENV_URL, DEFAULT_URL), help=f"Instance URL (env {ENV_URL}).")
    parser.add_argument("--token", default=os.environ.get(ENV_TOKEN, ""), help=f"API key oe_... (env {ENV_TOKEN}).")
    return parser.parse_args(argv)


async def serve(url: str, token: str) -> None:
    """Connect to the instance and relay until stdin closes."""
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    from mcp.server.lowlevel import NotificationOptions, Server
    from mcp.server.lowlevel.helper_types import ReadResourceContents
    from mcp.server.stdio import stdio_server
    from mcp.types import TextResourceContents

    headers = {"Authorization": f"Bearer {token}"}
    async with (
        streamablehttp_client(endpoint_url(url), headers=headers) as (read, write, _),
        ClientSession(read, write) as remote,
    ):
        init = await remote.initialize()
        relay: Server = Server(init.serverInfo.name, version=init.serverInfo.version, instructions=init.instructions)

        @relay.list_tools()
        async def _tools() -> Any:
            return (await remote.list_tools()).tools

        @relay.call_tool(validate_input=False)
        async def _call(name: str, arguments: dict[str, Any]) -> Any:
            return await remote.call_tool(name, arguments)

        @relay.list_resources()
        async def _resources() -> Any:
            return (await remote.list_resources()).resources

        @relay.read_resource()
        async def _read(uri: Any) -> Any:
            result = await remote.read_resource(uri)
            return [
                ReadResourceContents(content=c.text, mime_type=c.mimeType)
                for c in result.contents
                if isinstance(c, TextResourceContents)
            ]

        @relay.list_prompts()
        async def _prompts() -> Any:
            return (await remote.list_prompts()).prompts

        @relay.get_prompt()
        async def _prompt(name: str, arguments: dict[str, str] | None) -> Any:
            return await remote.get_prompt(name, arguments)

        async with stdio_server() as (stdin, stdout):
            await relay.run(stdin, stdout, relay.create_initialization_options(NotificationOptions()))


def main(argv: list[str] | None = None) -> int:
    """Entry point of the ``openconstructionerp-mcp`` script."""
    args = parse_args(argv)
    if not args.token:
        print(f"Set {ENV_TOKEN} or pass --token (create an API key in the app under Settings).", file=sys.stderr)
        return 2
    import anyio

    anyio.run(serve, args.url, args.token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
