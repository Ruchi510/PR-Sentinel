"""Exercises the MCP server against a real public pull request, to check credentials and wiring."""

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult


class LiveCheckError(RuntimeError):
    """A tool call failed, or a safety gate did not behave the way it must."""


def unwrap(result: CallToolResult, tool: str) -> dict:
    if result.isError:
        text = " ".join(getattr(block, "text", "") for block in result.content)
        raise LiveCheckError(f"{tool} failed: {text.strip()}")
    if result.structuredContent is None:
        raise LiveCheckError(f"{tool} returned no structured output.")
    return result.structuredContent


async def run(owner: str, repo: str, pr_number: int) -> None:
    coords = {"owner": owner, "repo": repo, "pr_number": pr_number}
    params = StdioServerParameters(
        command="uv", args=["run", "pr-sentinel-mcp"], env=dict(os.environ)
    )

    with Path(os.devnull).open("w") as quiet:
        async with (
            stdio_client(params, errlog=quiet) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()

            meta = unwrap(await session.call_tool("get_pr_metadata", coords), "get_pr_metadata")
            print(f"PR #{meta['number']}  {meta['title']}")
            print(f"  {meta['author']}, {meta['base_ref']} <- {meta['head_ref']}")
            print(
                f"  head {meta['head_sha'][:12]}, {meta['changed_files']} changed files, "
                f"+{meta['additions']} -{meta['deletions']}"
            )
            print()

            diff = unwrap(await session.call_tool("get_pr_diff", coords), "get_pr_diff")
            print(
                f"diff: reviewed={diff['reviewed']} skipped={diff['skipped']} "
                f"truncated={diff['truncated']} over_size_cap={diff['over_size_cap']}"
            )
            for entry in diff["files"]:
                if entry["skipped"]:
                    print(f"  skip  {entry['filename']}  ({entry['skip_reason']})")
                else:
                    anchors = entry["addressable_lines"]
                    span = f"{min(anchors)}-{max(anchors)}" if anchors else "none"
                    mark = "  TRUNCATED" if entry["truncated"] else ""
                    print(
                        f"  read  {entry['filename']}  [{entry['status']}]  "
                        f"{len(anchors)} anchors [{span}]{mark}"
                    )
            print()

            checks = unwrap(
                await session.call_tool(
                    "get_ci_status", {"owner": owner, "repo": repo, "ref": meta["head_sha"]}
                ),
                "get_ci_status",
            )
            print(
                f"ci: {checks['state']}  passed={checks['passed']} "
                f"failed={checks['failed']} pending={checks['pending']}"
            )

            existing = unwrap(
                await session.call_tool("get_existing_review_comments", coords),
                "get_existing_review_comments",
            )
            print(f"existing review comments: {existing['count']}")
            print()

            await check_posting_is_refused(session, coords, diff)


async def check_posting_is_refused(session: ClientSession, coords: dict, diff: dict) -> None:
    anchored = [f for f in diff["files"] if not f["skipped"] and f["addressable_lines"]]
    if not anchored:
        print("posting gate: this diff has no anchorable line, skipping the check")
        return

    target = anchored[0]
    result = await session.call_tool(
        "post_review",
        {
            **coords,
            "body": "PR Sentinel live check. This must never reach GitHub.",
            "event": "COMMENT",
            "inline_comments": [
                {
                    "path": target["filename"],
                    "line": target["addressable_lines"][0],
                    "body": "live check, not a real comment",
                }
            ],
            "approval_token": "",
        },
    )
    if not result.isError:
        raise LiveCheckError("posting gate FAILED: a review was accepted without an approval.")
    reason = " ".join(getattr(block, "text", "") for block in result.content).strip()
    print(f"posting gate held: {reason}")


def messages(error: BaseException) -> list[str]:
    if isinstance(error, BaseExceptionGroup):
        return [line for sub in error.exceptions for line in messages(sub)]
    return [str(error)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("owner")
    parser.add_argument("repo")
    parser.add_argument("pr_number", type=int)
    args = parser.parse_args()

    logging.getLogger("httpx").setLevel(logging.WARNING)

    configured = os.environ.get("GITHUB_TOKEN") or os.environ.get("GITHUB_APP_ID")
    if not configured and not Path(".env").exists():
        print(
            "No GitHub credentials found. Put GITHUB_TOKEN in .env first, see SETUP.md.",
            file=sys.stderr,
        )
        raise SystemExit(2)

    try:
        asyncio.run(run(args.owner, args.repo, args.pr_number))
    except (LiveCheckError, BaseExceptionGroup) as error:
        for line in messages(error):
            print(line, file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
