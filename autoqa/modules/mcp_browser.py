"""Browser operations transported over stdio to Microsoft Playwright MCP.

Only the subset used by AutoQA is exposed. Python never connects to Playwright
directly; locator expressions execute inside the MCP server's browser_run_code.
The server version is pinned because this tool is not present in every release.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
from contextlib import AsyncExitStack
from datetime import timedelta
from pathlib import Path

SERVER_PACKAGE = "@playwright/mcp@0.0.68"


class MCPBrowserError(RuntimeError):
    pass


def _json(value):
    return json.dumps(value, ensure_ascii=True)


def _camel(value):
    return re.sub(r"_([a-z])", lambda m: m[1].upper(), value)


def _arguments(args, options):
    values = [_json(value) for value in args]
    if options:
        values.append(_json({_camel(k): v for k, v in options.items()}))
    return ", ".join(values)


def _result(response):
    text = "\n".join(block.text for block in response.content if block.type == "text")
    if response.isError:
        # Server errors can contain generated code, including login passwords.
        # Expose the error section only, never the echoed code section.
        detail = text.split("### Ran Playwright code", 1)[0]
        raise MCPBrowserError(detail[:1000])
    match = re.search(r"(?:^|\n)### Result\s*\n", text)
    if not match:
        raise MCPBrowserError("MCP response has no result; check server version and browser state")
    try:
        return json.JSONDecoder().raw_decode(text[match.end():].lstrip())[0]
    except ValueError as exc:
        raise MCPBrowserError("Invalid JSON result from Playwright MCP") from exc


class Locator:
    def __init__(self, page, expression):
        self._page = page
        self._expression = expression

    @property
    def first(self):
        return Locator(self._page, self._expression + ".first()")

    def nth(self, index):
        return Locator(self._page, self._expression + f".nth({_json(index)})")

    def locator(self, selector):
        return Locator(self._page, self._expression + f".locator({_json(selector)})")

    def get_by_text(self, text, **options):
        return Locator(self._page, self._expression + f".getByText({_arguments((text,), options)})")

    def __getattr__(self, name):
        if name not in {
            "count", "is_visible", "is_disabled", "click", "fill", "press",
            "select_option", "check", "uncheck", "inner_text", "get_attribute",
            "scroll_into_view_if_needed", "evaluate", "set_input_files",
        }:
            raise AttributeError(name)

        async def invoke(*args, **options):
            if name == "evaluate":
                function, *rest = args
                tail = ", " + _arguments(rest, options) if rest or options else ""
                return await self._page._run(f"await {self._expression}.evaluate(({function}){tail})")
            if name == "set_input_files" and args:
                files = args[0]
                files = [str(Path(p).resolve()) for p in files] if isinstance(files, list) else str(Path(files).resolve())
                args = (files, *args[1:])
            return await self._page._run(f"await {self._expression}.{_camel(name)}({_arguments(args, options)})")
        return invoke


class Page:
    def __init__(self, context):
        self.context = context
        self.url = "about:blank"

    async def accessibility_snapshot(self):
        response = await self.context._session.call_tool("browser_snapshot", {})
        if response.isError:
            raise MCPBrowserError("MCP accessibility snapshot failed")
        text = "\n".join(b.text for b in response.content if b.type == "text")
        nodes = []
        for match in re.finditer(r'^\s*- (\w+) ("(?:[^"\\]|\\.)*")', text, re.MULTILINE):
            try:
                name = json.loads(match[2])
            except ValueError:
                continue
            nodes.append({"role": match[1], "name": name})
        return {"children": nodes}

    async def accept_next_dialog(self):
        await self._run("page.once('dialog', dialog => dialog.accept()) && null")

    async def start_first_click_recording(self):
        """Capture one real click in the current main tab, across navigation."""
        await self._run(r"""(async () => {
            page.__autoqaFirstClick = null;
            page.__autoqaRecording = true;
            if (!page.__autoqaClickBinding) {
                await page.exposeBinding('__autoqaRecordClick', ({frame}, action) => {
                    if (frame === page.mainFrame() && page.__autoqaRecording && !page.__autoqaFirstClick)
                        page.__autoqaFirstClick = action;
                });
                page.__autoqaClickBinding = true;
            }
            await page.evaluate(() => {
                if (window.__autoqaClickListener)
                    document.removeEventListener('click', window.__autoqaClickListener, true);
                window.__autoqaClickListener = event => {
                    if (!event.isTrusted) return;
                    const node = event.composedPath().find(n => n instanceof Element);
                    const el = node && (node.closest('button,a,[role="button"],[role="tab"],[role="menuitem"],[role="link"],[onclick],select,summary,input:not([type="password"])') || node);
                    if (!el || ['HTML', 'BODY'].includes(el.tagName) || el.matches('input[type="password"]')) return;
                    const editable = el.matches('input,textarea,select') || el.isContentEditable;
                    const name = (el.getAttribute('aria-label') || (!editable && el.innerText) || el.title || el.tagName).trim();
                    const parts = [];
                    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
                        if (n.id && document.querySelectorAll('#' + CSS.escape(n.id)).length === 1) {
                            parts.unshift('#' + CSS.escape(n.id)); break;
                        }
                        const siblings = n.parentElement ? [...n.parentElement.children].filter(s => s.tagName === n.tagName) : [n];
                        parts.unshift(n.tagName.toLowerCase() + ':nth-of-type(' + (siblings.indexOf(n) + 1) + ')');
                    }
                    document.removeEventListener('click', window.__autoqaClickListener, true);
                    void window.__autoqaRecordClick({target: name, selector: parts.join(' > ')});
                };
                document.addEventListener('click', window.__autoqaClickListener, true);
            });
            return null;
        })()""")

    async def finish_first_click_recording(self):
        return await self._run("(async () => { page.__autoqaRecording = false; "
            "await page.evaluate(() => { if (window.__autoqaClickListener) "
            "document.removeEventListener('click', window.__autoqaClickListener, true); }); "
            "return page.__autoqaFirstClick; })()")

    async def _run(self, expression):
        # Catch operation errors in the VM: this server release can otherwise
        # terminate on an unhandled rejection before serializing its response.
        code = "async (page) => { try { const value = await (" + expression + "); return {value: value === undefined ? null : value, url: page.url()}; } catch (error) { return {error: String(error), url: page.url()}; } }"
        result = _result(await self.context._session.call_tool("browser_run_code", {"code": code}))
        if isinstance(result, dict) and "error" in result:
            self.url = result.get("url", self.url)
            raise MCPBrowserError(result["error"])
        if not isinstance(result, dict) or "url" not in result or "value" not in result:
            raise MCPBrowserError("Unexpected Playwright MCP result envelope")
        self.url = result["url"]
        return result["value"]

    def locator(self, selector):
        return Locator(self, f"page.locator({_json(selector)})")

    def get_by_text(self, text, **options):
        return Locator(self, f"page.getByText({_arguments((text,), options)})")

    def get_by_role(self, role, **options):
        return Locator(self, f"page.getByRole({_arguments((role,), options)})")

    def action_locator(self, name, *, role=None, editable=False):
        """Build a lazy exact-name locator; Playwright waits for it on action.

        No count/probe RPCs, fuzzy text guesses, or arbitrary first-input fallback.
        Password fields need labels/placeholders because ARIA excludes them from
        the textbox role. Custom controls can still be addressed by exact text.
        """
        options = _json({"name": name, "exact": True})
        roles = {"button", "link", "textbox", "checkbox", "radio", "combobox",
                 "menuitem", "tab", "switch", "searchbox", "option"}
        candidates = []
        if editable or role == "input":
            candidates.extend([
                f"page.getByLabel({_json(name)}, {{exact: true}})",
                f"page.getByPlaceholder({_json(name)}, {{exact: true}})",
            ])
        if role in roles:
            candidates.append(f"page.getByRole({_json(role)}, {options})")
        elif not editable:
            candidates.extend(
                f"page.getByRole({_json(candidate)}, {options})"
                for candidate in ("button", "link", "menuitem", "tab", "option")
            )
            candidates.append(f"page.getByText({_json(name)}, {{exact: true}})")
        expression = candidates[0]
        for candidate in candidates[1:]:
            expression += f".or({candidate})"
        return Locator(self, expression + ".filter({visible: true}).first()")

    async def first_visible_locator(self, selectors):
        """Read candidate selectors in one MCP call, without trying any action."""
        selector = await self._run(
            "(async () => { for (const selector of " + _json(selectors) + ") {"
            " if (await page.locator(selector).filter({visible:true}).first().isVisible()) return selector;"
            " } return null; })()"
        )
        if selector is None:
            return None
        return Locator(self, f"page.locator({_json(selector)}).filter({{visible:true}}).first()")

    async def wait_for_function(self, expression, *, timeout=8000):
        await self._run(
            "(async () => { const handle = await page.waitForFunction("
            f"({expression}), null, {{timeout: {_json(timeout)}}});"
            " await handle.dispose(); return null; })()"
        )

    async def goto(self, url, **options):
        # Response objects are not JSON serializable.
        options.setdefault("wait_until", "domcontentloaded")
        await self._run(f"(async () => {{ await page.goto({_arguments((url,), options)}); return null; }})()")

    async def screenshot(self, *, path=None, full_page=False):
        encoded = await self._run(f"(await page.screenshot({{fullPage: {_json(full_page)}}})).toString('base64')")
        data = base64.b64decode(encoded, validate=True)
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(data)
        return data

    async def maximize_window(self):
        await self._run("(async () => { const s = await page.context().newCDPSession(page); try { const w = await s.send('Browser.getWindowForTarget'); await s.send('Browser.setWindowBounds', {windowId:w.windowId, bounds:{windowState:'maximized'}}); } finally { await s.detach(); } })()")

    async def evaluate(self, expression, *args):
        # JS Playwright treats a quoted arrow-function as a string expression,
        # whereas Python Playwright invokes it. Pass the function as JS code.
        tail = ", " + _arguments(args, {}) if args else ""
        return await self._run(f"await page.evaluate(({expression}){tail})")

    async def eval_on_selector_all(self, selector, expression):
        return await self._run(f"await page.locator({_json(selector)}).evaluateAll(({expression}))")

    def __getattr__(self, name):
        if name not in {"title", "content", "inner_text",
                        "wait_for_load_state", "wait_for_timeout", "bring_to_front", "set_content"}:
            raise AttributeError(name)
        async def invoke(*args, **options):
            return await self._run(f"await page.{_camel(name)}({_arguments(args, options)})")
        return invoke


class BrowserContext:
    def __init__(self, session):
        self._session = session
        self._page = None
        self._closed = False

    async def new_page(self):
        if self._page is not None:
            raise MCPBrowserError("AutoQA supports one page per isolated MCP session")
        self._page = Page(self)
        await self._page._run("null")
        return self._page

    async def close(self):
        if not self._closed:
            try:
                response = await self._session.call_tool("browser_close", {})
                if response.isError:
                    raise MCPBrowserError("MCP browser_close failed")
            finally:
                self._closed = True


class Browser:
    def __init__(self, stack, headless, args):
        self._stack = stack
        self._headless = headless
        self._args = args or []

    async def new_context(self, *, ignore_https_errors=False, no_viewport=False, viewport=None, locale=None):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        command = os.environ.get("AUTOQA_MCP_COMMAND") or shutil.which("npx.cmd" if os.name == "nt" else "npx")
        if not command:
            raise MCPBrowserError("Node.js/npx is required for Playwright MCP. Install Node.js 18+ and reopen the terminal.")
        # Keep config files alive until their servers stop, including failed startup.
        import tempfile
        directory = self._stack.enter_context(tempfile.TemporaryDirectory(prefix="autoqa-mcp-"))
        config = Path(directory) / "config.json"
        context_options = {"ignoreHTTPSErrors": ignore_https_errors, "viewport": {"width": 1280, "height": 720}}
        if locale:
            context_options["locale"] = locale
        if no_viewport:
            context_options["viewport"] = None
        elif viewport:
            context_options["viewport"] = viewport
        config.write_text(_json({"codegen": "none", "browser": {"browserName": "chromium", "isolated": True,
            "launchOptions": {"channel": "chromium", "headless": self._headless, "args": self._args},
            "contextOptions": context_options}}), encoding="utf-8")
        params = StdioServerParameters(command=command, args=["-y", SERVER_PACKAGE, "--config", str(config)])
        read, write = await self._stack.enter_async_context(stdio_client(params))
        session = await self._stack.enter_async_context(ClientSession(read, write, read_timeout_seconds=timedelta(seconds=120)))
        await session.initialize()
        available = {tool.name for tool in (await session.list_tools()).tools}
        if not {"browser_run_code", "browser_close", "browser_snapshot"} <= available:
            raise MCPBrowserError(f"Required MCP tools missing; use {SERVER_PACKAGE}")
        context = BrowserContext(session)
        self._stack.push_async_callback(context.close)
        return context

    async def new_page(self, **options):
        return await (await self.new_context(**options)).new_page()

    async def close(self):
        # The owner closes all servers in LIFO order (required by AnyIO scopes).
        await self._stack.aclose()


class MCPBrowserRuntime:
    def __init__(self):
        self._stack = AsyncExitStack()
        self.chromium = self

    async def __aenter__(self):
        await self._stack.__aenter__()
        return self

    async def __aexit__(self, *exc):
        # Do not inject the caller's exception into each nested SDK task group.
        # Close transports normally, then let Python re-raise the original error.
        await self._stack.aclose()
        return False

    async def launch(self, *, headless=True, args=None):
        return Browser(self._stack, headless, args)


def async_mcp_browser():
    return MCPBrowserRuntime()
