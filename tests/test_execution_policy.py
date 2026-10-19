"""Prevent repeated submissions and AI retries on unchanged/incomplete pages."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from autoqa.core.models import ActionPlan, ActionStep, ActionType, PageElement, TestCase as Case, TestResultStatus as Status
from autoqa.modules import cross_session_runner as execution
from autoqa.modules.page_snapshot import wait_for_page_ready
from autoqa.utils.ai_client import PageSnapshot


@pytest.fixture
def setup_runner(monkeypatch):
    ai = SimpleNamespace(plan_actions=AsyncMock(), judge_execution_result=AsyncMock())
    runner = execution.CrossSessionRunner(ai)
    runner._state_screenshots.capture = AsyncMock(return_value=None)
    snapshot = PageSnapshot(url="https://example.test", elements=[PageElement(0, "button", "Save")])
    capture = AsyncMock(return_value=snapshot)
    monkeypatch.setattr(execution, "capture_snapshot", capture)
    monkeypatch.setattr(execution, "capture_defect_screenshot", AsyncMock(return_value=None))
    tc = Case("TC1", "a", "b", "c", "Save", "", "Saved")
    return runner, ai, capture, tc


@pytest.mark.asyncio
@pytest.mark.parametrize("plan", [ActionPlan(), ActionPlan([ActionStep(0, ActionType.CLICK)], is_confident=False)])
async def test_empty_or_uncertain_plan_is_not_requested_again(setup_runner, plan):
    runner, ai, capture, tc = setup_runner
    ai.plan_actions.return_value = plan
    page = SimpleNamespace(action_locator=Mock())
    result = await runner._execute_via_ai_plan(page, tc, [])
    assert result[0] == Status.BLOCKED
    ai.plan_actions.assert_awaited_once()
    capture.assert_awaited_once()
    page.action_locator.assert_not_called()
    ai.judge_execution_result.assert_not_called()


@pytest.mark.asyncio
async def test_partial_plan_is_never_replayed(setup_runner):
    runner, ai, capture, tc = setup_runner
    ai.plan_actions.return_value = ActionPlan([
        ActionStep(0, ActionType.CLICK, description="Save"),
        ActionStep(-1, ActionType.CLICK, element_name="Next"),
    ])
    saved = SimpleNamespace(click=AsyncMock())
    failed = SimpleNamespace(click=AsyncMock(side_effect=RuntimeError("intercepts pointer events")))
    page = SimpleNamespace(action_locator=Mock(side_effect=[saved, failed]))
    path = []
    result = await runner._execute_via_ai_plan(page, tc, path)
    assert result[0] == Status.BLOCKED
    saved.click.assert_awaited_once_with(timeout=5000)
    failed.click.assert_awaited_once_with(timeout=5000)
    ai.plan_actions.assert_awaited_once()
    ai.judge_execution_result.assert_not_called()
    assert path[0] == "1.Save"


@pytest.mark.asyncio
async def test_loading_timeout_does_not_send_incomplete_page_to_ai(setup_runner):
    runner, ai, capture, tc = setup_runner
    capture.side_effect = TimeoutError("page still loading")
    result = await runner._execute_via_ai_plan(object(), tc, [])
    assert result[0] == Status.BLOCKED
    ai.plan_actions.assert_not_called()


@pytest.mark.asyncio
async def test_select_is_detected_before_fill():
    locator = SimpleNamespace(evaluate=AsyncMock(return_value="select"), select_option=AsyncMock(), fill=AsyncMock())
    await execution.CrossSessionRunner._perform_action(locator, ActionStep(0, ActionType.FILL, "b"))
    locator.select_option.assert_awaited_once_with("b", timeout=5000)
    locator.fill.assert_not_called()


@pytest.mark.asyncio
async def test_readiness_checks_dom_conditions_not_network_idle():
    page = SimpleNamespace(wait_for_load_state=AsyncMock(), wait_for_function=AsyncMock())
    await wait_for_page_ready(page)
    page.wait_for_load_state.assert_awaited_once_with("domcontentloaded", timeout=8000)
    page.wait_for_function.assert_awaited_once()


@pytest.mark.asyncio
async def test_login_submission_failure_does_not_try_other_buttons(monkeypatch):
    from autoqa.core.models import SessionContext
    from autoqa.modules import page_snapshot

    monkeypatch.setattr(page_snapshot, "wait_for_page_ready", AsyncMock())
    runner = execution.CrossSessionRunner(object())
    username = SimpleNamespace(fill=AsyncMock())
    submit = SimpleNamespace(click=AsyncMock(side_effect=RuntimeError("submission timed out")))
    password = SimpleNamespace(fill=AsyncMock(), press=AsyncMock())
    page = SimpleNamespace(
        goto=AsyncMock(), url="https://example.test",
        locator=Mock(return_value=SimpleNamespace(count=AsyncMock(return_value=1), first=password)),
        first_visible_locator=AsyncMock(side_effect=[username, submit]),
    )
    result = await runner._login_session_if_needed(page, page.url, SessionContext("user", "user", username="u", password="p"))
    assert "실패" in result
    submit.click.assert_awaited_once_with(timeout=3000)
    password.press.assert_not_called()
    assert page.first_visible_locator.await_count == 2
