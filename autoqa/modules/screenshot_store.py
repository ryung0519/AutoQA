"""Workflow-specific screenshot persistence policies."""

from __future__ import annotations

import hashlib
import re
import asyncio
from io import BytesIO
from datetime import datetime
from pathlib import Path

from autoqa.modules.mcp_browser import Page

from autoqa.utils.ai_client import PageSnapshot


from autoqa.paths import WORKSPACE

SCREENSHOT_ROOT = WORKSPACE / "outputs/screenshots"
STATE_SCREENSHOT_DIR = SCREENSHOT_ROOT / "states"
DEFECT_SCREENSHOT_DIR = SCREENSHOT_ROOT / "defects"


def _next_path(directory: Path, suffix: str = "") -> Path:
    """Return a collision-safe, chronologically sortable PNG path."""
    directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d %H %M %S %f")
    path = directory / f"{timestamp}{suffix}.png"
    counter = 1
    while path.exists():
        path = directory / f"{timestamp}{suffix}_{counter:03d}.png"
        counter += 1
    return path


def semantic_screen_fingerprint(snapshot: PageSnapshot, messages: str = "") -> str:
    """Identify UI shape while ignoring records and user-editable field values."""
    elements = "\n".join(
        f"{element.role.casefold()}|{element.name.strip()}|{int(element.editable)}"
        for element in snapshot.elements
    )
    # Query values commonly contain record IDs or entered search/filter values.
    url_shape = snapshot.url.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    stable_messages = re.sub(r"\s+", " ", messages).strip()
    payload = f"{url_shape}\n{snapshot.title.strip()}\n{elements}\n{stable_messages}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def _screen_messages(page: Page) -> str:
    """Read only headings/labels and user-facing notices, excluding page data."""
    try:
        return await page.evaluate("""() => {
            const selector = [
                'h1', 'h2', 'h3', 'legend',
                '[role="alert"]', '[role="status"]',
                '.alert', '.error', '.warning', '.message', '.notice', '.toast',
                '[class*="error"]', '[class*="warning"]', '[class*="message"]',
                '[class*="notice"]', '[class*="toast"]'
            ].join(',');
            return Array.from(document.querySelectorAll(selector))
                .filter(el => {
                    const style = getComputedStyle(el);
                    const rect = el.getBoundingClientRect();
                    return style.visibility !== 'hidden' && style.display !== 'none'
                        && rect.width > 0 && rect.height > 0;
                })
                .map(el => (el.innerText || el.textContent || '').trim())
                .filter(Boolean).join('\n');
        }""")
    except Exception:  # noqa: BLE001
        return ""


async def _capture_png(page: Page, desktop: bool) -> bytes:
    if not desktop:
        return await page.screenshot(full_page=False)

    await page.bring_to_front()
    await asyncio.sleep(0.2)

    def grab_desktop() -> bytes:
        from PIL import ImageGrab

        image = ImageGrab.grab(all_screens=False)
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    return await asyncio.to_thread(grab_desktop)


async def maximize_page_window(page: Page) -> None:
    """Maximize the native Chromium window while leaving the taskbar visible."""
    try:
        if isinstance(page, Page):
            await page.maximize_window()
            return
        session = await page.context.new_cdp_session(page)
        window = await session.send("Browser.getWindowForTarget")
        await session.send(
            "Browser.setWindowBounds",
            {"windowId": window["windowId"], "bounds": {"windowState": "maximized"}},
        )
        await session.detach()
    except Exception:  # noqa: BLE001 - unsupported in headless/non-Chromium modes
        return


class StateScreenshotStore:
    """Save each distinct feature-list screen at most once.

    The semantic fingerprint is embedded in the filename, so deduplication also
    works across separate ``1_main.py`` and ``2_main.py`` processes.
    """

    def __init__(
        self, directory: Path = STATE_SCREENSHOT_DIR, capture_desktop: bool = False
    ) -> None:
        self.directory = directory
        self.capture_desktop = capture_desktop
        self._hashes: set[str] | None = None

    def _load_hashes(self) -> set[str]:
        if self._hashes is None:
            self._hashes = set()
            if self.directory.exists():
                for path in self.directory.glob("*.png"):
                    match = re.search(r"__([0-9a-f]{64})(?:_\d+)?$", path.stem)
                    if match:
                        self._hashes.add(match.group(1))
        return self._hashes

    async def capture(self, page: Page, snapshot: PageSnapshot) -> str | None:
        """Capture ``page`` unless the same semantic screen was already saved."""
        messages = await _screen_messages(page)
        screen_fingerprint = semantic_screen_fingerprint(snapshot, messages)
        hashes = self._load_hashes()
        if screen_fingerprint in hashes:
            return None
        try:
            png_bytes = await _capture_png(page, self.capture_desktop)
        except Exception:  # noqa: BLE001 - capture failure must not stop exploration
            return None

        path = _next_path(self.directory, f"__{screen_fingerprint}")
        path.write_bytes(png_bytes)
        hashes.add(screen_fingerprint)
        return str(path)


async def capture_defect_screenshot(
    page: Page,
    directory: Path = DEFECT_SCREENSHOT_DIR,
    capture_desktop: bool = False,
) -> str | None:
    """Save every defect occurrence; duplicate images are intentionally retained."""
    try:
        png_bytes = await _capture_png(page, capture_desktop)
    except Exception:  # noqa: BLE001 - capture failure must not mask test result
        return None

    path = _next_path(directory)
    path.write_bytes(png_bytes)
    return str(path)
