import respx
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agent.state import new_state
from approval import issue_approval_token
from tests.webhook.conftest import register_github_routes
from webhook.runs import get_run, list_runs, run_config


async def start_run(harness, saver, run_id: str, **overrides):
    async with harness(saver, **overrides) as (graph, settings):
        await graph.ainvoke(new_state(run_id, "octocat", "hello-world", 7), run_config(run_id))
    return settings


@respx.mock
async def test_a_paused_run_is_awaiting_approval(harness):
    register_github_routes()
    saver = InMemorySaver()
    await start_run(harness, saver, "run-1")

    async with harness(saver) as (graph, _):
        view = await get_run(graph, "run-1")

    assert view.status == "awaiting_approval"
    assert (view.owner, view.repo, view.pr_number) == ("octocat", "hello-world", 7)


@respx.mock
async def test_a_paused_run_carries_the_draft_a_person_needs_to_judge(harness):
    register_github_routes()
    saver = InMemorySaver()
    await start_run(harness, saver, "run-1")

    async with harness(saver) as (graph, _):
        view = await get_run(graph, "run-1")

    assert "A short summary." in view.draft.body
    assert [c.line for c in view.draft.comments] == [2]
    assert len(view.findings) == 1


@respx.mock
async def test_an_unknown_run_is_not_found(harness):
    saver = InMemorySaver()

    async with harness(saver) as (graph, _):
        assert await get_run(graph, "never-existed") is None


@respx.mock
async def test_an_approved_run_reports_as_posted(harness):
    register_github_routes()
    saver = InMemorySaver()
    settings = await start_run(harness, saver, "run-1", allow_posting=True)
    token = issue_approval_token("run-1", "octocat", "hello-world", 7, settings=settings)

    async with harness(saver, allow_posting=True) as (graph, _):
        await graph.ainvoke(
            Command(resume={"status": "approved", "token": token}), run_config("run-1")
        )
        view = await get_run(graph, "run-1")

    assert view.status == "posted"
    assert view.posted["id"] == 99


@respx.mock
async def test_a_rejected_run_reports_as_rejected_and_keeps_the_reason(harness):
    register_github_routes()
    saver = InMemorySaver()
    await start_run(harness, saver, "run-1")

    async with harness(saver) as (graph, _):
        await graph.ainvoke(
            Command(resume={"status": "rejected", "reason": "too noisy"}), run_config("run-1")
        )
        view = await get_run(graph, "run-1")

    assert view.status == "rejected"
    assert view.approval["reason"] == "too noisy"
    assert view.posted is None


@respx.mock
async def test_listing_returns_every_run_once(harness):
    register_github_routes()
    saver = InMemorySaver()
    for run_id in ("run-1", "run-2", "run-3"):
        await start_run(harness, saver, run_id)

    async with harness(saver) as (graph, _):
        views = await list_runs(graph)

    assert sorted(view.run_id for view in views) == ["run-1", "run-2", "run-3"]


@respx.mock
async def test_listing_puts_the_newest_run_first(harness):
    register_github_routes()
    saver = InMemorySaver()
    for run_id in ("run-old", "run-new"):
        await start_run(harness, saver, run_id)

    async with harness(saver) as (graph, _):
        views = await list_runs(graph)

    assert views[0].run_id == "run-new"


@respx.mock
async def test_listing_is_empty_before_anything_has_run(harness):
    saver = InMemorySaver()

    async with harness(saver) as (graph, _):
        assert await list_runs(graph) == []


@respx.mock
async def test_a_declined_pull_request_still_pauses_for_a_person(harness):
    register_github_routes(changed_files=500)
    saver = InMemorySaver()
    await start_run(harness, saver, "run-1", max_changed_files=100)

    async with harness(saver) as (graph, _):
        view = await get_run(graph, "run-1")

    assert view.status == "awaiting_approval"
    assert view.draft.comments == []
    assert "not reviewed" in view.draft.body


def test_the_run_config_addresses_one_thread():
    assert run_config("run-1")["configurable"]["thread_id"] == "run-1"
