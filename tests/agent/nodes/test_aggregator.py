from langchain_core.runnables import RunnableLambda

from agent.models import Category, Finding, ReviewPlan, Severity, SkippedFile, Summary
from agent.nodes.aggregator import build_aggregator
from agent.state import new_state
from config import Settings


def finding(**overrides) -> Finding:
    values = {
        "file": "src/app.py",
        "line": 10,
        "severity": Severity.major,
        "category": Category.logic,
        "description": "Index can run past the end.",
        "suggested_fix": "Guard the bound.",
        "confidence": 0.9,
    }
    values.update(overrides)
    return Finding(**values)


def state_with(findings, existing=None, plan=None, errors=None) -> dict:
    state = new_state("run-1", "octocat", "hello-world", 7)
    state["findings"] = findings
    state["existing_comments"] = existing or []
    state["metadata"] = {"title": "Add a cache", "body": "Speeds things up."}
    state["plan"] = plan if plan is not None else ReviewPlan()
    state["reviewer_errors"] = errors or []
    state["diff"] = {"files": [], "total_changed_files": 1, "size_cap": 100}
    return state


def stub(paragraph: str = "This change looks mostly fine.", calls=None) -> RunnableLambda:
    def respond(prompt: str) -> Summary:
        if calls is not None:
            calls.append(prompt)
        return Summary(paragraph=paragraph)

    return RunnableLambda(respond)


def settings(**overrides) -> Settings:
    return Settings(_env_file=None, github_token="ghp_example", **overrides)


async def test_findings_below_the_confidence_threshold_are_dropped():
    node = build_aggregator(stub(), settings(min_confidence=0.6))

    draft = (await node(state_with([finding(confidence=0.3), finding(line=20, confidence=0.9)])))[
        "draft"
    ]

    assert [c.line for c in draft.comments] == [20]
    assert draft.dropped["low_confidence"] == 1


async def test_near_duplicate_findings_collapse_to_the_most_severe():
    node = build_aggregator(stub(), settings())

    draft = (
        await node(
            state_with(
                [
                    finding(line=10, severity=Severity.minor),
                    finding(line=11, severity=Severity.critical),
                ]
            )
        )
    )["draft"]

    assert len(draft.comments) == 1
    assert "critical" in draft.comments[0].body
    assert draft.dropped["duplicates"] == 1


async def test_findings_in_different_categories_on_one_line_both_survive():
    node = build_aggregator(stub(), settings())

    draft = (
        await node(
            state_with(
                [
                    finding(line=10, category=Category.logic),
                    finding(line=10, category=Category.security),
                ]
            )
        )
    )["draft"]

    assert len(draft.comments) == 2


async def test_a_finding_already_raised_on_github_is_dropped():
    existing = [{"path": "src/app.py", "line": 11, "body": "Already said this.", "author": "x"}]
    node = build_aggregator(stub(), settings())

    draft = (await node(state_with([finding(line=10)], existing=existing)))["draft"]

    assert draft.comments == []
    assert draft.dropped["already_raised"] == 1


async def test_the_comment_cap_keeps_the_most_severe():
    findings = [
        finding(line=10, severity=Severity.nit),
        finding(line=30, severity=Severity.critical),
        finding(line=50, severity=Severity.minor),
    ]
    node = build_aggregator(stub(), settings(max_comments_per_pr=1))

    draft = (await node(state_with(findings)))["draft"]

    assert [c.line for c in draft.comments] == [30]
    assert draft.dropped["over_comment_cap"] == 2


async def test_comments_are_ordered_by_severity_then_confidence():
    findings = [
        finding(line=10, severity=Severity.minor, confidence=0.9),
        finding(line=30, severity=Severity.critical, confidence=0.7),
        finding(line=50, severity=Severity.major, confidence=0.7),
        finding(line=70, severity=Severity.major, confidence=0.95),
    ]
    node = build_aggregator(stub(), settings())

    draft = (await node(state_with(findings)))["draft"]

    assert [c.line for c in draft.comments] == [30, 70, 50, 10]


async def test_the_severity_table_counts_match_the_attached_comments():
    findings = [
        finding(line=10, severity=Severity.critical),
        finding(line=30, severity=Severity.major),
        finding(line=50, severity=Severity.major),
    ]
    node = build_aggregator(stub(), settings())

    draft = (await node(state_with(findings)))["draft"]

    assert draft.severity_counts == {"critical": 1, "major": 2}
    assert sum(draft.severity_counts.values()) == len(draft.comments)
    assert "| critical | 1 |" in draft.body


async def test_a_severe_finding_asks_for_changes():
    node = build_aggregator(stub(), settings())

    draft = (await node(state_with([finding(severity=Severity.critical)])))["draft"]

    assert draft.event == "REQUEST_CHANGES"


async def test_a_review_of_only_nits_is_a_comment():
    node = build_aggregator(stub(), settings())

    draft = (await node(state_with([finding(severity=Severity.nit)])))["draft"]

    assert draft.event == "COMMENT"


async def test_a_review_with_nothing_to_say_still_produces_a_body():
    node = build_aggregator(stub("Nothing worth flagging."), settings())

    draft = (await node(state_with([])))["draft"]

    assert draft.comments == []
    assert draft.event == "COMMENT"
    assert "Nothing worth flagging." in draft.body


async def test_a_declined_plan_does_not_call_the_model():
    calls: list[str] = []
    plan = ReviewPlan(declined=True, notes="Too many files to review.")
    node = build_aggregator(stub(calls=calls), settings())

    draft = (await node(state_with([], plan=plan)))["draft"]

    assert calls == []
    assert "Too many files to review." in draft.body
    assert draft.comments == []


async def test_a_reviewer_failure_is_admitted_in_the_body():
    node = build_aggregator(stub(), settings())

    draft = (await node(state_with([finding()], errors=["reviewer_security failed: timeout"])))[
        "draft"
    ]

    assert "security" in draft.body


async def test_the_comment_body_carries_the_severity_and_the_fix():
    node = build_aggregator(stub(), settings())

    draft = (await node(state_with([finding()])))["draft"]

    assert "major" in draft.comments[0].body
    assert "Guard the bound." in draft.comments[0].body


async def test_the_summary_prompt_sees_the_surviving_findings_only():
    calls: list[str] = []
    node = build_aggregator(stub(calls=calls), settings(min_confidence=0.6))

    await node(
        state_with(
            [
                finding(line=10, description="Kept finding.", confidence=0.9),
                finding(line=40, description="Dropped finding.", confidence=0.1),
            ]
        )
    )

    assert "Kept finding." in calls[0]
    assert "Dropped finding." not in calls[0]


async def test_model_punctuation_is_folded_before_it_becomes_a_review():
    em_dash, nb_hyphen, right_quote = chr(0x2014), chr(0x2011), chr(0x2019)
    node = build_aggregator(stub(f"The change is fine {em_dash} mostly."), settings())

    draft = (
        await node(
            state_with(
                [
                    finding(
                        description=f"Index {nb_hyphen} can overflow",
                        suggested_fix=f"Don{right_quote}t",
                    )
                ]
            )
        )
    )["draft"]

    assert em_dash not in draft.body
    assert "The change is fine - mostly." in draft.body
    assert nb_hyphen not in draft.comments[0].body
    assert "Don't" in draft.comments[0].body


async def test_model_punctuation_in_skip_reasons_is_folded_too():
    en_dash = chr(0x2013)
    plan = ReviewPlan(skipped=[SkippedFile(file="a.py", reason=f"formatting {en_dash} only")])
    node = build_aggregator(stub(), settings())

    draft = (await node(state_with([finding()], plan=plan)))["draft"]

    assert en_dash not in draft.body
    assert "formatting - only" in draft.body


async def test_a_declined_body_is_folded_as_well():
    em_dash = chr(0x2014)
    plan = ReviewPlan(declined=True, notes=f"Too large {em_dash} skipped.")
    node = build_aggregator(stub(), settings())

    draft = (await node(state_with([], plan=plan)))["draft"]

    assert em_dash not in draft.body


async def test_attached_findings_are_counted_by_severity(metric):
    before = metric("findings_total", severity="critical")
    node = build_aggregator(stub(), settings())

    await node(state_with([finding(severity=Severity.critical)]))

    assert metric("findings_total", severity="critical") == before + 1


async def test_dropped_findings_are_not_counted(metric):
    before = metric("findings_total", severity="major")
    node = build_aggregator(stub(), settings(min_confidence=0.9))

    await node(state_with([finding(confidence=0.1)]))

    assert metric("findings_total", severity="major") == before
