import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.responses import JSONResponse, Response

from config import Settings, get_settings
from observability.metrics import render as render_metrics
from webhook.security import (
    DELIVERY_HEADER,
    EVENT_HEADER,
    SIGNATURE_HEADER,
    SignatureError,
    verify_signature,
)

HANDLED_EVENT = "pull_request"
HANDLED_ACTIONS = frozenset({"opened", "synchronize", "reopened"})

StartRun = Callable[[str, str, str, int], Awaitable[None]]


@dataclass
class Services:
    graph: Any
    deliveries: Any
    settings: Settings
    start_run: StartRun


def create_app(*, services: Services | None = None) -> FastAPI:
    """Build the service. Passing services in skips the real wiring, which is what tests do."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if services is not None:
            yield
            return
        from webhook.wiring import build_services

        async with build_services(get_settings()) as built:
            app.state.services = built
            yield

    app = FastAPI(title="PR Sentinel", lifespan=lifespan)
    if services is not None:
        app.state.services = services

    @app.get("/healthz")
    async def healthz(request: Request) -> dict[str, Any]:
        wired = getattr(request.app.state, "services", None)
        return {"status": "ok", "graph": wired is not None and wired.graph is not None}

    @app.get("/metrics")
    async def metrics() -> Response:
        """Deliberately reads no state, so a service whose graph died is still scrapeable."""
        body, content_type = render_metrics()
        return Response(content=body, media_type=content_type)

    @app.post("/webhook/github")
    async def github_webhook(request: Request, background: BackgroundTasks) -> JSONResponse:
        wired: Services = request.app.state.services
        body = await request.body()

        try:
            verify_signature(
                body,
                request.headers.get(SIGNATURE_HEADER),
                wired.settings.github_webhook_secret,
            )
        except SignatureError as error:
            return JSONResponse({"status": "rejected", "detail": str(error)}, status_code=401)

        try:
            payload = json.loads(body)
        except ValueError:
            return JSONResponse({"status": "rejected", "detail": "body is not JSON"}, 400)

        event = request.headers.get(EVENT_HEADER, "")
        action = payload.get("action", "")
        if event != HANDLED_EVENT or action not in HANDLED_ACTIONS:
            return JSONResponse(
                {"status": "ignored", "event": event, "action": action}, status_code=202
            )

        try:
            owner, repo, number = _pull_request_of(payload)
        except (KeyError, TypeError):
            return JSONResponse(
                {"status": "rejected", "detail": "payload names no pull request"}, 400
            )

        delivery = request.headers.get(DELIVERY_HEADER) or uuid.uuid4().hex
        if await wired.deliveries.seen(delivery):
            return JSONResponse({"status": "duplicate", "delivery": delivery}, status_code=200)

        background.add_task(wired.start_run, delivery, owner, repo, number)
        return JSONResponse(
            {
                "status": "accepted",
                "run_id": delivery,
                "pull_request": f"{owner}/{repo}#{number}",
            },
            status_code=202,
        )

    from webhook.approval import register_approval_routes, register_not_found_handler

    register_approval_routes(app)
    register_not_found_handler(app)
    return app


def _pull_request_of(payload: dict[str, Any]) -> tuple[str, str, int]:
    repository = payload["repository"]
    number = payload.get("number") or payload["pull_request"]["number"]
    return repository["owner"]["login"], repository["name"], int(number)


app = create_app()
