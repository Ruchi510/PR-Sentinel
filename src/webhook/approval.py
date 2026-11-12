from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from langgraph.types import Command

from approval import issue_approval_token
from observability.metrics import record_run_finished
from webhook.runs import RunView, get_run, list_runs, run_config

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def register_approval_routes(app: FastAPI) -> None:
    """Add the pages a person uses to read a draft and decide what happens to it."""

    @app.get("/runs", response_class=HTMLResponse)
    async def runs_index(request: Request) -> HTMLResponse:
        services = request.app.state.services
        return TEMPLATES.TemplateResponse(
            request, "runs.html", {"runs": await list_runs(services.graph)}
        )

    @app.get("/runs/{run_id}", response_class=HTMLResponse)
    async def run_page(request: Request, run_id: str) -> HTMLResponse:
        view = await _require(request, run_id)
        return TEMPLATES.TemplateResponse(request, "run.html", {"run": view, "error": None})

    @app.post("/runs/{run_id}/approve", response_class=HTMLResponse)
    async def approve(request: Request, run_id: str) -> HTMLResponse:
        services = request.app.state.services
        view = await _require(request, run_id)
        if not view.is_awaiting_approval:
            return _conflict(request, view)

        # Minted here and passed straight to the graph. A human clicking this button is
        # the authority the token stands for, so it never travels through the browser.
        token = issue_approval_token(
            run_id, view.owner, view.repo, view.pr_number, settings=services.settings
        )
        return await _resume(request, run_id, {"status": "approved", "token": token})

    @app.post("/runs/{run_id}/reject", response_class=HTMLResponse)
    async def reject(request: Request, run_id: str) -> HTMLResponse:
        view = await _require(request, run_id)
        if not view.is_awaiting_approval:
            return _conflict(request, view)
        form = await request.form()
        reason = str(form.get("reason") or "No reason given.")
        return await _resume(request, run_id, {"status": "rejected", "reason": reason})


async def _require(request: Request, run_id: str) -> RunView:
    view = await get_run(request.app.state.services.graph, run_id)
    if view is None:
        raise RunNotFoundError(run_id)
    return view


async def _resume(request: Request, run_id: str, decision: dict) -> HTMLResponse:
    services = request.app.state.services
    try:
        await services.graph.ainvoke(Command(resume=decision), run_config(run_id))
    except Exception as error:
        view = await get_run(services.graph, run_id)
        return TEMPLATES.TemplateResponse(
            request, "run.html", {"run": view, "error": _cause(error)}, status_code=502
        )

    # Count what actually happened rather than what was asked for, since an approval
    # that the poster refused is not a posted review.
    decided = await get_run(services.graph, run_id)
    if decided is not None and decided.status in ("posted", "rejected"):
        record_run_finished(decided.status)
    return RedirectResponse(f"/runs/{run_id}", status_code=303)


def _conflict(request: Request, view: RunView) -> HTMLResponse:
    return TEMPLATES.TemplateResponse(
        request,
        "run.html",
        {
            "run": view,
            "error": f"This run is already {view.status}, so it cannot be decided again.",
        },
        status_code=409,
    )


def _cause(error: BaseException) -> str:
    """Async task groups nest failures, and the page should name the real cause."""
    if isinstance(error, BaseExceptionGroup):
        return "; ".join(_cause(inner) for inner in error.exceptions)
    return str(error)


class RunNotFoundError(Exception):
    def __init__(self, run_id: str) -> None:
        super().__init__(f"No run named {run_id}.")
        self.run_id = run_id


def register_not_found_handler(app: FastAPI) -> None:
    @app.exception_handler(RunNotFoundError)
    async def handle(_: Request, error: RunNotFoundError) -> HTMLResponse:
        return HTMLResponse(f"<h1>No run named {error.run_id}</h1>", status_code=404)
