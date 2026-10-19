import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from autoqa.modules.mcp_browser import BrowserContext, MCPBrowserError, Page, _result, async_mcp_browser


def response(value=None, *, text=None, error=False):
    return SimpleNamespace(isError=error, content=[SimpleNamespace(
        type="text", text=text if text is not None else "### Result\n" + json.dumps(value)
    )])


def test_result_preserves_headings_inside_json():
    value = {"value": "text\n### Ran Playwright code\nmore", "url": "about:blank"}
    assert _result(response(value)) == value


@pytest.mark.parametrize("text", ["### Page\nno result", "### Result\ninvalid"])
def test_invalid_result_is_not_silently_accepted(text):
    with pytest.raises(MCPBrowserError):
        _result(response(text=text))


def test_server_error_does_not_include_echoed_code():
    with pytest.raises(MCPBrowserError, match="Timeout") as error:
        _result(response(text="### Error\nTimeout\n### Ran Playwright code\npassword", error=True))
    assert "password" not in str(error.value)


@pytest.mark.asyncio
async def test_locator_routes_through_mcp_and_quotes_untrusted_text():
    session = SimpleNamespace(call_tool=AsyncMock(return_value=response(
        {"value": None, "url": "https://example.test/after"})))
    page = Page(BrowserContext(session))
    value = '\"); throw new Error("injected"); //\n한글'
    await page.get_by_role("textbox", name=value, exact=True).first.fill(value, timeout=1234)
    name, arguments = session.call_tool.call_args.args
    assert name == "browser_run_code"
    assert json.dumps(value, ensure_ascii=True) in arguments["code"]
    assert '.getByRole(' in arguments["code"]
    assert '.first().fill(' in arguments["code"]
    assert '"timeout": 1234' in arguments["code"]
    assert page.url == "https://example.test/after"


@pytest.mark.asyncio
async def test_snapshot_uses_native_mcp_tool():
    session = SimpleNamespace(call_tool=AsyncMock(return_value=response(text=
        '### Snapshot\n```yaml\n- button "Save" [ref=e1]\n  - textbox "User" [ref=e2]\n```')))
    tree = await Page(BrowserContext(session)).accessibility_snapshot()
    assert tree["children"] == [{"role": "button", "name": "Save"}, {"role": "textbox", "name": "User"}]
    session.call_tool.assert_awaited_once_with("browser_snapshot", {})


@pytest.mark.asyncio
async def test_screenshot_bytes_and_output(tmp_path):
    session = SimpleNamespace(call_tool=AsyncMock(return_value=response({"value": "UE5H", "url": "about:blank"})))
    target = tmp_path / "nested" / "screen.png"
    assert await Page(BrowserContext(session)).screenshot(path=target) == b"PNG"
    assert target.read_bytes() == b"PNG"


@pytest.mark.asyncio
async def test_close_is_idempotent():
    session = SimpleNamespace(call_tool=AsyncMock(return_value=response()))
    context = BrowserContext(session)
    await context.close()
    await context.close()
    session.call_tool.assert_awaited_once_with("browser_close", {})


@pytest.mark.asyncio
async def test_operation_failure_propagates_and_updates_url():
    session = SimpleNamespace(call_tool=AsyncMock(return_value=response(
        {"error": "Timeout waiting for element", "url": "https://example.test/next"})))
    page = Page(BrowserContext(session))
    with pytest.raises(MCPBrowserError, match="Timeout"):
        await page.locator("#missing").click(timeout=100)
    assert page.url == "https://example.test/next"


@pytest.mark.asyncio
async def test_evaluate_passes_functions_and_selector_evaluation_uses_js_api():
    session = SimpleNamespace(call_tool=AsyncMock(return_value=response({"value": [], "url": "about:blank"})))
    page = Page(BrowserContext(session))
    await page.evaluate("() => document.title")
    assert "page.evaluate((() => document.title))" in session.call_tool.call_args.args[1]["code"]
    await page.locator("label").evaluate("el => el.tagName")
    assert ".evaluate((el => el.tagName))" in session.call_tool.call_args.args[1]["code"]
    await page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
    assert ".evaluateAll((els => els.map(e => e.href)))" in session.call_tool.call_args.args[1]["code"]


@pytest.mark.asyncio
async def test_navigation_awaits_completion_before_reading_url():
    session = SimpleNamespace(call_tool=AsyncMock(return_value=response({"value": None, "url": "https://example.test"})))
    page = Page(BrowserContext(session))
    await page.goto("https://example.test", timeout=100)
    code = session.call_tool.call_args.args[1]["code"]
    assert "const value = await (" in code
    assert "await page.goto(" in code
    assert page.url == "https://example.test"


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_tool", [False, True])
async def test_runtime_initialization_isolation_and_lifo_cleanup(monkeypatch, missing_tool):
    events = []
    configs = []
    sessions = []

    @asynccontextmanager
    async def transport(params):
        index = len(configs)
        config_path = Path(params.args[-1])
        configs.append((config_path, json.loads(config_path.read_text(encoding="utf-8"))))
        events.append(f"transport{index}:open")
        try:
            yield index, index
        finally:
            events.append(f"transport{index}:close")

    class Session:
        def __init__(self, read, write, **options):
            self.index = read
            sessions.append(self)
            self.initialize = AsyncMock()
            names = ["browser_close"] if missing_tool else ["browser_close", "browser_run_code", "browser_snapshot"]
            self.list_tools = AsyncMock(return_value=SimpleNamespace(tools=[SimpleNamespace(name=name) for name in names]))
            self.call_tool = AsyncMock(return_value=response())

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            events.append(f"session{self.index}:close")

    monkeypatch.setenv("AUTOQA_MCP_COMMAND", "test-npx")
    monkeypatch.setitem(sys.modules, "mcp", SimpleNamespace(ClientSession=Session, StdioServerParameters=SimpleNamespace))
    monkeypatch.setitem(sys.modules, "mcp.client", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "mcp.client.stdio", SimpleNamespace(stdio_client=transport))

    async def run():
        async with async_mcp_browser() as runtime:
            browser = await runtime.chromium.launch(headless=False, args=["--start-maximized"])
            await browser.new_context(ignore_https_errors=True, no_viewport=True)
            await browser.new_context(locale="ko-KR")

    if missing_tool:
        with pytest.raises(MCPBrowserError, match="Required MCP tools missing"):
            await run()
    else:
        await run()
        assert sessions[0] is not sessions[1]
        assert configs[0][1]["browser"]["contextOptions"]["viewport"] is None
        assert configs[1][1]["browser"]["contextOptions"]["locale"] == "ko-KR"
        assert events[-4:] == ["session1:close", "transport1:close", "session0:close", "transport0:close"]
        for session in sessions:
            session.initialize.assert_awaited_once()
            session.call_tool.assert_awaited_once_with("browser_close", {})
    assert all(config["browser"]["isolated"] for _, config in configs)
    assert all(not path.exists() for path, _ in configs)
