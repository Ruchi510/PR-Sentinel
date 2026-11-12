import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from agent.graph import Models, build_graph
from agent.mcp_toolbox import Toolbox
from agent.runner import start_review
from config import Settings
from observability.tracing import tracing_callbacks
from webhook.app import Services
from webhook.deliveries import DeliveryLog

log = logging.getLogger("pr_sentinel.webhook")


def delivery_log_path(settings: Settings) -> Path:
    return Path(settings.sqlite_path).with_name("deliveries.sqlite3")


@asynccontextmanager
async def build_services(settings: Settings) -> AsyncIterator[Services]:
    """Open everything the service needs for its lifetime, and close it on the way out."""
    Path(settings.sqlite_path).parent.mkdir(parents=True, exist_ok=True)

    # One MCP subprocess for the whole service. The approval endpoints resume runs, and
    # resuming reaches the poster, so the toolbox has to outlive the request that started it.
    async with (
        AsyncSqliteSaver.from_conn_string(str(settings.sqlite_path)) as saver,
        DeliveryLog.open(str(delivery_log_path(settings))) as deliveries,
        Toolbox.spawn(settings) as toolbox,
    ):
        graph = build_graph(
            toolbox=toolbox,
            models=Models.from_settings(settings),
            settings=settings,
            checkpointer=saver,
        )

        callbacks = tracing_callbacks(settings)

        async def start_run(run_id: str, owner: str, repo: str, pr_number: int) -> None:
            log.info("starting review %s for %s/%s#%s", run_id, owner, repo, pr_number)
            try:
                await start_review(graph, run_id, owner, repo, pr_number, callbacks)
            except Exception:
                log.exception("review %s failed before it reached the approval gate", run_id)

        yield Services(graph=graph, deliveries=deliveries, settings=settings, start_run=start_run)
