import pytest
from langchain_core.runnables import RunnableLambda

from agent.models import Category, FileAssignment, ReviewPlan
from agent.nodes.planner import build_planner, render_files_block
from agent.state import new_state
from config import Settings


def changed_file(name: str, *, skipped: bool = False, anchors: list[int] | None = None) -> dict:
    return {
        "filename": name,
        "status": "modified",
        "additions": 3,
        "deletions": 1,
        "patch": f"@@ -1,2 +1,3 @@\n a\n+b in {name}\n c\n",
        "truncated": False,
        "skipped": skipped,
        "skip_reason": "*.lock" if skipped else None,
        "addressable_lines": anchors if anchors is not None else [1, 2, 3],
    }


def diff_payload(files: list[dict], *, over_size_cap: bool = False) -> dict:
    reviewable = [f for f in files if not f["skipped"]]
    return {
        "total_changed_files": len(files),
        "reviewed": len(reviewable),
        "skipped": len(files) - len(reviewable),
        "truncated": 0,
        "over_size_cap": over_size_cap,
        "size_cap": 100,
        "files": files,
    }


def state_with(files: list[dict], **diff_overrides) -> dict:
    state = new_state("run-1", "octocat", "hello-world", 7)
    state["diff"] = diff_payload(files, **diff_overrides)
    state["metadata"] = {"title": "Add a cache", "body": "Speeds things up.", "head_sha": "abc"}
    state["ci"] = {"state": "success"}
    return state


def stub_model(plan: ReviewPlan, recorder: list[str] | None = None) -> RunnableLambda:
    def respond(prompt: str) -> ReviewPlan:
        if recorder is not None:
            recorder.append(prompt)
        return plan

    return RunnableLambda(respond)


def settings(**overrides) -> Settings:
    return Settings(_env_file=None, github_token="ghp_example", **overrides)


async def test_a_clean_plan_passes_through_untouched():
    files = [changed_file("src/app.py"), changed_file("tests/test_app.py")]
    plan = ReviewPlan(
        assignments=[
            FileAssignment(file="src/app.py", reviewers=[Category.security, Category.logic]),
            FileAssignment(file="tests/test_app.py", reviewers=[Category.tests]),
        ]
    )
    node = build_planner(stub_model(plan), settings())

    result = await node(state_with(files))

    assert [a.file for a in result["plan"].assignments] == ["src/app.py", "tests/test_app.py"]


async def test_an_assignment_for_a_file_not_in_the_diff_is_dropped_and_recorded():
    plan = ReviewPlan(
        assignments=[
            FileAssignment(file="src/app.py", reviewers=[Category.logic]),
            FileAssignment(file="src/imaginary.py", reviewers=[Category.logic]),
        ]
    )
    node = build_planner(stub_model(plan), settings())

    result = await node(state_with([changed_file("src/app.py")]))

    assert [a.file for a in result["plan"].assignments] == ["src/app.py"]
    assert any(s.file == "src/imaginary.py" for s in result["plan"].skipped)


async def test_an_assignment_for_a_file_the_diff_already_skipped_is_dropped():
    files = [changed_file("src/app.py"), changed_file("uv.lock", skipped=True)]
    plan = ReviewPlan(
        assignments=[
            FileAssignment(file="uv.lock", reviewers=[Category.security]),
            FileAssignment(file="src/app.py", reviewers=[Category.logic]),
        ]
    )
    node = build_planner(stub_model(plan), settings())

    result = await node(state_with(files))

    assert [a.file for a in result["plan"].assignments] == ["src/app.py"]


async def test_a_file_assigned_no_reviewer_is_dropped():
    plan = ReviewPlan(assignments=[FileAssignment(file="src/app.py", reviewers=[])])
    node = build_planner(stub_model(plan), settings())

    result = await node(state_with([changed_file("src/app.py")]))

    assert result["plan"].assignments == []
    assert any("reviewer" in s.reason for s in result["plan"].skipped)


async def test_assignments_beyond_the_file_cap_are_truncated_and_recorded():
    files = [changed_file(f"src/module_{index}.py") for index in range(5)]
    plan = ReviewPlan(
        assignments=[
            FileAssignment(file=f"src/module_{index}.py", reviewers=[Category.logic])
            for index in range(5)
        ]
    )
    node = build_planner(stub_model(plan), settings(max_files_per_review=2))

    result = await node(state_with(files))

    assert len(result["plan"].assignments) == 2
    assert sum("cap" in s.reason for s in result["plan"].skipped) == 3


async def test_a_repeated_file_is_collapsed_to_one_assignment():
    plan = ReviewPlan(
        assignments=[
            FileAssignment(file="src/app.py", reviewers=[Category.logic]),
            FileAssignment(file="src/app.py", reviewers=[Category.security]),
        ]
    )
    node = build_planner(stub_model(plan), settings())

    result = await node(state_with([changed_file("src/app.py")]))

    assert len(result["plan"].assignments) == 1


async def test_an_oversized_pull_request_is_declined_without_calling_the_model():
    calls: list[str] = []
    node = build_planner(stub_model(ReviewPlan(), calls), settings())

    result = await node(state_with([], over_size_cap=True))

    assert result["plan"].declined is True
    assert result["plan"].assignments == []
    assert calls == []


async def test_a_diff_with_nothing_reviewable_declines_without_calling_the_model():
    calls: list[str] = []
    node = build_planner(stub_model(ReviewPlan(), calls), settings())

    result = await node(state_with([changed_file("uv.lock", skipped=True)]))

    assert result["plan"].assignments == []
    assert calls == []


async def test_the_prompt_carries_the_patch_and_the_anchor_lines():
    calls: list[str] = []
    plan = ReviewPlan(assignments=[FileAssignment(file="src/app.py", reviewers=[Category.logic])])
    node = build_planner(stub_model(plan, calls), settings())

    await node(state_with([changed_file("src/app.py", anchors=[4, 5, 6])]))

    assert "b in src/app.py" in calls[0]
    assert "4" in calls[0] and "6" in calls[0]
    assert "Add a cache" in calls[0]


def test_the_files_block_marks_a_file_with_no_anchorable_line():
    block = render_files_block([changed_file("ci/old.yaml", anchors=[])])

    assert "ci/old.yaml" in block
    assert "none" in block.lower()


@pytest.mark.parametrize("missing", ["diff", "metadata"])
async def test_a_missing_fetch_is_an_error_rather_than_an_empty_review(missing):
    state = state_with([changed_file("src/app.py")])
    del state[missing]
    node = build_planner(stub_model(ReviewPlan()), settings())

    with pytest.raises(KeyError):
        await node(state)


async def test_planner_token_usage_is_recorded_when_the_model_reports_it():
    from langchain_core.messages import AIMessage

    envelope = {
        "raw": AIMessage(
            content="",
            usage_metadata={"input_tokens": 90, "output_tokens": 20, "total_tokens": 110},
        ),
        "parsed": ReviewPlan(
            assignments=[FileAssignment(file="src/app.py", reviewers=[Category.logic])]
        ),
        "parsing_error": None,
    }
    node = build_planner(RunnableLambda(lambda prompt: envelope), settings())

    result = await node(state_with([changed_file("src/app.py")]))

    assert result["token_usage"][0]["node"] == "planner"
    assert result["token_usage"][0]["total_tokens"] == 110
