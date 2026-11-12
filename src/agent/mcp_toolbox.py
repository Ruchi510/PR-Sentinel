import os
import shlex
from collections.abc import AsyncIterator, Sequence
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
from typing import Any, Self, TextIO

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.tools import load_mcp_tools
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult

from config import Settings
from observability.metrics import time_tool

CONTEXT_TOOL_NAMES = ("get_file_contents",)


class ToolboxError(RuntimeError):
    """Raised when an MCP tool call fails, so a bad fetch cannot become an empty review."""


class Toolbox:
    """The agent's only route to GitHub, wrapping one MCP session."""

    def __init__(self, settings: Settings, session: ClientSession) -> None:
        self._settings = settings
        self._session = session
        self._context_tools: list[BaseTool] | None = None

    @classmethod
    @asynccontextmanager
    async def spawn(
        cls, settings: Settings, *, server_log: TextIO | None = None
    ) -> AsyncIterator[Self]:
        """Start the MCP server as a subprocess. Its stderr is dropped unless a sink is given."""
        command, *args = shlex.split(settings.mcp_server_command)
        params = StdioServerParameters(command=command, args=args, env=dict(os.environ))
        with ExitStack() as stack:
            errlog = server_log or stack.enter_context(Path(os.devnull).open("w"))
            async with (
                stdio_client(params, errlog=errlog) as (read, write),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                yield cls(settings, session)

    async def pull_request(self, owner: str, repo: str, pr_number: int) -> dict[str, Any]:
        return await self._call(
            "get_pr_metadata", {"owner": owner, "repo": repo, "pr_number": pr_number}
        )

    async def diff(self, owner: str, repo: str, pr_number: int) -> dict[str, Any]:
        return await self._call(
            "get_pr_diff", {"owner": owner, "repo": repo, "pr_number": pr_number}
        )

    async def existing_comments(self, owner: str, repo: str, pr_number: int) -> dict[str, Any]:
        return await self._call(
            "get_existing_review_comments",
            {"owner": owner, "repo": repo, "pr_number": pr_number},
        )

    async def ci_status(self, owner: str, repo: str, ref: str) -> dict[str, Any]:
        return await self._call("get_ci_status", {"owner": owner, "repo": repo, "ref": ref})

    async def post(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        body: str,
        event: str,
        comments: Sequence[dict[str, Any]],
        approval_token: str,
    ) -> dict[str, Any]:
        return await self._call(
            "post_review",
            {
                "owner": owner,
                "repo": repo,
                "pr_number": pr_number,
                "body": body,
                "event": event,
                "inline_comments": list(comments),
                "approval_token": approval_token,
            },
        )

    async def context_tools(self) -> list[BaseTool]:
        """The subset of tools reviewers may call, which is reading files and nothing else."""
        if self._context_tools is None:
            loaded = await load_mcp_tools(self._session)
            self._context_tools = [tool for tool in loaded if tool.name in CONTEXT_TOOL_NAMES]
        return self._context_tools

    async def _call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        async with time_tool(name):
            result = await self._session.call_tool(name, arguments)
        if result.isError:
            raise ToolboxError(f"{name} failed: {_text_of(result)}")
        if result.structuredContent is None:
            raise ToolboxError(f"{name} returned no structured output.")
        return result.structuredContent


def _text_of(result: CallToolResult) -> str:
    return " ".join(getattr(block, "text", "") for block in result.content).strip()
