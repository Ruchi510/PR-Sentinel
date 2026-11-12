import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from agent.models import Category, Finding, FindingList, Severity
from agent.nodes.reviewer_logic import build_logic_reviewer
from agent.nodes.reviewer_security import build_security_reviewer
from agent.nodes.reviewer_tests import build_tests_reviewer

BUILDERS = {
    Category.security: build_security_reviewer,
    Category.logic: build_logic_reviewer,
    Category.tests: build_tests_reviewer,
}


def assigned(name: str = "src/app.py", anchors: list[int] | None = None) -> dict:
    return {
        "filename": name,
        "status": "modified",
        "additions": 2,
        "deletions": 0,
        "patch": f"@@ -1,2 +1,3 @@\n a\n+b in {name}\n c\n",
        "truncated": False,
        "addressable_lines": anchors if anchors is not None else [1, 2, 3],
    }


def payload(files: list[dict] | None = None, existing: list[dict] | None = None) -> dict:
    return {
        "metadata": {"title": "Add a cache", "body": "Speeds things up."},
        "existing_comments": existing if existing is not None else [],
        "assigned_files": files if files is not None else [assigned()],
    }


def finding(**overrides) -> Finding:
    values = {
        "file": "src/app.py",
        "line": 2,
        "severity": Severity.major,
        "category": Category.logic,
        "description": "Something is wrong here.",
        "suggested_fix": "Fix it.",
        "confidence": 0.9,
    }
    values.update(overrides)
    return Finding(**values)


def stub(findings: list[Finding], recorder: list[str] | None = None) -> RunnableLambda:
    def respond(prompt: str) -> FindingList:
        if recorder is not None:
            recorder.append(prompt)
        return FindingList(findings=findings)

    return RunnableLambda(respond)


@pytest.mark.parametrize("category", list(Category))
async def test_a_finding_on_an_anchorable_line_survives(category):
    node = BUILDERS[category](stub([finding(line=2)]))

    result = await node(payload())

    assert len(result["findings"]) == 1
    assert result["findings"][0].line == 2


@pytest.mark.parametrize("category", list(Category))
async def test_each_reviewer_stamps_its_own_category(category):
    node = BUILDERS[category](stub([finding(category=Category.security)]))

    result = await node(payload())

    assert result["findings"][0].category is category


async def test_a_finding_outside_the_anchor_lines_is_dropped():
    node = build_logic_reviewer(stub([finding(line=99)]))

    result = await node(payload([assigned(anchors=[1, 2, 3])]))

    assert result["findings"] == []


async def test_a_finding_on_a_file_that_was_not_assigned_is_dropped():
    node = build_logic_reviewer(stub([finding(file="other.py", line=2)]))

    result = await node(payload([assigned("src/app.py")]))

    assert result["findings"] == []


async def test_a_reviewer_keeps_the_good_findings_when_one_is_unanchored():
    node = build_logic_reviewer(stub([finding(line=2), finding(line=500)]))

    result = await node(payload())

    assert [f.line for f in result["findings"]] == [2]


async def test_a_reviewer_that_raises_records_an_error_rather_than_failing_the_run():
    def explode(prompt: str) -> FindingList:
        raise RuntimeError("model unavailable")

    node = build_security_reviewer(RunnableLambda(explode))

    result = await node(payload())

    assert result["findings"] == []
    assert len(result["reviewer_errors"]) == 1
    assert "security" in result["reviewer_errors"][0]


async def test_a_reviewer_with_nothing_assigned_does_not_call_the_model():
    calls: list[str] = []
    node = build_tests_reviewer(stub([], calls))

    result = await node(payload(files=[]))

    assert result["findings"] == []
    assert calls == []


async def test_the_prompt_carries_the_patch_and_the_existing_comments():
    calls: list[str] = []
    node = build_logic_reviewer(stub([], calls))

    await node(
        payload(
            existing=[
                {"path": "src/app.py", "line": 2, "body": "Already noted this.", "author": "x"}
            ]
        )
    )

    assert "b in src/app.py" in calls[0]
    assert "Already noted this." in calls[0]
    assert "Add a cache" in calls[0]


async def test_the_prompt_says_when_there_are_no_existing_comments():
    calls: list[str] = []
    node = build_logic_reviewer(stub([], calls))

    await node(payload(existing=[]))

    assert "none" in calls[0].lower()


async def test_token_usage_is_recorded_when_the_model_reports_it():
    envelope = {
        "raw": AIMessage(
            content="",
            usage_metadata={"input_tokens": 120, "output_tokens": 34, "total_tokens": 154},
        ),
        "parsed": FindingList(findings=[finding(line=2)]),
        "parsing_error": None,
    }
    node = build_logic_reviewer(RunnableLambda(lambda prompt: envelope))

    result = await node(payload())

    assert result["token_usage"][0]["output_tokens"] == 34
    assert result["token_usage"][0]["node"] == "reviewer_logic"


async def test_an_unparsable_model_reply_is_recorded_as_a_reviewer_error():
    envelope = {"raw": AIMessage(content=""), "parsed": None, "parsing_error": "bad json"}
    node = build_logic_reviewer(RunnableLambda(lambda prompt: envelope))

    result = await node(payload())

    assert result["findings"] == []
    assert len(result["reviewer_errors"]) == 1
