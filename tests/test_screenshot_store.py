from __future__ import annotations

import asyncio

from autoqa.modules.screenshot_store import (
    StateScreenshotStore,
    capture_defect_screenshot,
    semantic_screen_fingerprint,
)
from autoqa.utils.ai_client import PageSnapshot


class FakePage:
    def __init__(self, image: bytes) -> None:
        self.image = image

    async def screenshot(self, **_kwargs) -> bytes:
        return self.image


def test_state_screenshots_are_deduplicated_including_existing_files(tmp_path):
    async def run() -> None:
        store = StateScreenshotStore(tmp_path)
        snapshot = PageSnapshot(url="https://example.test/form", title="Form")
        first = await store.capture(FakePage(b"pixels-with-value-a"), snapshot)
        duplicate = await store.capture(FakePage(b"pixels-with-value-b"), snapshot)
        assert first is not None
        assert duplicate is None

        restarted_store = StateScreenshotStore(tmp_path)
        after_restart = await restarted_store.capture(FakePage(b"other-pixels"), snapshot)
        assert after_restart is None
        assert len(list(tmp_path.glob("*.png"))) == 1

    asyncio.run(run())


def test_semantic_fingerprint_distinguishes_guide_messages():
    normal = PageSnapshot(url="https://example.test", title="Form", visible_text="저장")
    guided = PageSnapshot(
        url="https://example.test", title="Form", visible_text="저장 필수값을 입력하세요"
    )
    assert semantic_screen_fingerprint(normal, "") != semantic_screen_fingerprint(
        guided, "필수값을 입력하세요"
    )


def test_defect_screenshots_keep_duplicates(tmp_path):
    async def run() -> None:
        first = await capture_defect_screenshot(FakePage(b"same-defect"), tmp_path)
        second = await capture_defect_screenshot(FakePage(b"same-defect"), tmp_path)
        assert first is not None
        assert second is not None
        assert first != second
        assert len(list(tmp_path.glob("*.png"))) == 2

    asyncio.run(run())
