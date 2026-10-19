from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from autoqa.config_loader import ConfigParseError, ExplorationStart, load_config
from autoqa.modules import tree_explorer


@pytest.mark.parametrize("settings", ["", "exploration_start: {mode: none}"])
def test_first_action_is_optional(tmp_path, settings):
    path = tmp_path / "config.yaml"
    path.write_text(settings, encoding="utf-8")
    assert load_config(path).exploration_start == ExplorationStart()


def test_load_first_click(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text('exploration_start: {mode: click, target: "Menu"}', encoding="utf-8")
    assert load_config(path).exploration_start == ExplorationStart("click", "Menu")


@pytest.mark.parametrize("settings", [
    "exploration_start: wrong", "exploration_start: {mode: click}",
    "exploration_start: {mode: unknown}", "exploration_start: {mode: []}",
])
def test_invalid_first_action_is_rejected(tmp_path, settings):
    path = tmp_path / "config.yaml"
    path.write_text(settings, encoding="utf-8")
    with pytest.raises(ConfigParseError):
        load_config(path)


@pytest.mark.asyncio
async def test_no_option_performs_no_first_action():
    page = SimpleNamespace(action_locator=Mock(), bring_to_front=AsyncMock())
    await tree_explorer.TreeExplorer(object())._apply_exploration_start(page)
    page.action_locator.assert_not_called()
    page.bring_to_front.assert_not_called()


@pytest.mark.asyncio
async def test_first_click_is_once_then_waits_for_readiness(monkeypatch):
    ready = AsyncMock()
    monkeypatch.setattr(tree_explorer, "wait_for_page_ready", ready)
    click = AsyncMock()
    page = SimpleNamespace(action_locator=Mock(return_value=SimpleNamespace(click=click)))
    explorer = tree_explorer.TreeExplorer(object(), exploration_start=ExplorationStart("click", "Menu"))
    await explorer._apply_exploration_start(page)
    page.action_locator.assert_called_once_with("Menu")
    click.assert_awaited_once_with(timeout=10000)
    ready.assert_awaited_once_with(page)


@pytest.mark.asyncio
async def test_first_click_failure_stops_without_retry(monkeypatch):
    ready = AsyncMock()
    monkeypatch.setattr(tree_explorer, "wait_for_page_ready", ready)
    click = AsyncMock(side_effect=TimeoutError())
    page = SimpleNamespace(action_locator=Mock(return_value=SimpleNamespace(click=click)))
    explorer = tree_explorer.TreeExplorer(object(), exploration_start=ExplorationStart("click", "Menu"))
    with pytest.raises(RuntimeError, match="첫 동작 실패"):
        await explorer._apply_exploration_start(page)
    click.assert_awaited_once()
    ready.assert_not_called()


@pytest.mark.asyncio
async def test_manual_mode_shows_browser_and_waits_for_user(monkeypatch):
    events = []
    async def front():
        events.append("front")
    def confirm(prompt):
        events.append("input")
        return ""
    async def ready(page):
        events.append("ready")
    monkeypatch.setattr("builtins.input", confirm)
    monkeypatch.setattr(tree_explorer, "wait_for_page_ready", ready)
    page = SimpleNamespace(bring_to_front=front, start_first_click_recording=AsyncMock(),
                           finish_first_click_recording=AsyncMock(return_value={"target": "Menu", "selector": "#menu"}))
    explorer = tree_explorer.TreeExplorer(object(), headless=True, exploration_start=ExplorationStart("manual"))
    assert explorer._headless is False
    await explorer._apply_exploration_start(page)
    assert events == ["front", "input", "ready"]
    assert explorer._exploration_start == ExplorationStart("click", "Menu", "#menu")


def test_first_action_store_is_scoped_to_url(tmp_path):
    from autoqa.storage.exploration_start_store import save_first_action, load_first_action, clear_first_action
    path = tmp_path / "starts.json"
    action = ExplorationStart("click", "Menu", "#menu")
    save_first_action("https://a.test/", action, path)
    assert load_first_action("https://a.test/", path) == action
    assert load_first_action("https://b.test/", path) is None
    clear_first_action("https://a.test/", path)
    assert load_first_action("https://a.test/", path) is None


@pytest.mark.asyncio
async def test_saved_value_overrides_manual_capture(monkeypatch):
    from autoqa.utils import exploration_start as selection
    saved = ExplorationStart("click", "Menu", "#menu")
    monkeypatch.setattr(selection, "load_first_action", lambda url: saved)
    assert await selection.choose_exploration_start("https://a.test/", ExplorationStart(), manual=True) == saved


@pytest.mark.asyncio
@pytest.mark.parametrize("answers,expected", [(["1", "Menu"], ExplorationStart("click", "Menu")),
                                            (["2"], ExplorationStart("manual")), ([""], ExplorationStart())])
async def test_start_menu_choices(monkeypatch, answers, expected):
    from autoqa.utils import exploration_start as selection
    monkeypatch.setattr(selection, "load_first_action", lambda url: None)
    monkeypatch.setattr(selection.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    iterator = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt: next(iterator))
    assert await selection.choose_exploration_start("https://a.test/", ExplorationStart()) == expected


@pytest.mark.asyncio
async def test_skip_bypasses_saved_value(monkeypatch):
    from autoqa.utils import exploration_start as selection
    load = Mock()
    monkeypatch.setattr(selection, "load_first_action", load)
    assert await selection.choose_exploration_start("https://a.test/", ExplorationStart(), skip=True) == ExplorationStart()
    load.assert_not_called()


@pytest.mark.asyncio
async def test_reset_allows_recording_instead_of_reusing_value(monkeypatch):
    from autoqa.utils import exploration_start as selection
    clear = Mock()
    monkeypatch.setattr(selection, "clear_first_action", clear)
    monkeypatch.setattr(selection, "load_first_action", lambda url: None)
    result = await selection.choose_exploration_start(
        "https://a.test/", ExplorationStart("click", "Old"), manual=True, reset=True)
    assert result == ExplorationStart("manual")
    clear.assert_called_once_with("https://a.test/")


@pytest.mark.asyncio
async def test_manual_mode_does_not_continue_without_a_click(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    page = SimpleNamespace(start_first_click_recording=AsyncMock(), bring_to_front=AsyncMock(),
                           finish_first_click_recording=AsyncMock(return_value=None))
    explorer = tree_explorer.TreeExplorer(object(), exploration_start=ExplorationStart("manual"))
    with pytest.raises(RuntimeError, match="기록된 클릭이 없어"):
        await explorer._apply_exploration_start(page)
