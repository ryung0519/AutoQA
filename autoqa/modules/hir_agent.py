"""
5단계: ★ 최종 단계 배치형 원격 제어 및 URL 귀속형 학습 (HIR)

기획서 규칙:
    - 모든 테스트가 끝난 후, 길을 잃었거나 팝업으로 보류된 과제들을 한 번에 모아서 해결
    - 원격 제어 팝업: 막힌 화면을 차례대로 질문자에게 띄워줌
    - 질문자가 직접 클릭한 경로를 시스템이 기억
    - URL 귀속형 휘발성 학습:
        Rule: if (current_test_url == learned_url) -> Keep_Memory() else -> Reset_Memory()
"""

from __future__ import annotations

from typing import Awaitable, Callable

from autoqa.core.models import BlockedTask, LearnedPath, TestResult, TestResultStatus
from autoqa.storage.memory_store import UrlBoundMemoryStore

# UI 레이어가 막힌 화면을 질문자에게 보여주고, 질문자가 클릭한 경로를 돌려줄 때 쓰는 콜백 시그니처
RemoteControlPrompt = Callable[[BlockedTask], Awaitable[list[str]]]


class HIRAgent:
    """5단계 모듈: 보류 과제를 모아 배치로 원격 제어하고, URL 귀속 규칙에 따라 학습한다"""

    def __init__(self, memory_store: UrlBoundMemoryStore) -> None:
        self._memory_store = memory_store

    def collect_blocked_tasks(self, target_url: str, results: list[TestResult]) -> list[BlockedTask]:
        """
        모든 테스트가 끝난 뒤, BLOCKED(팝업 등으로 보류) 상태인 결과를 한 번에 모은다.
        길을 잃은 경우도 같은 BLOCKED 상태로 취급되어 여기서 함께 수집된다.
        """
        blocked: list[BlockedTask] = []
        for result in results:
            if result.status == TestResultStatus.BLOCKED:
                reason = (
                    "돌발 팝업 처리 실패"
                    if result.popup_event is not None
                    else "탐색 경로를 찾지 못해 보류됨"
                )
                blocked.append(
                    BlockedTask(test_result=result, learned_url=target_url, blocked_reason=reason)
                )
        return blocked

    async def resolve_batch(
        self, blocked_tasks: list[BlockedTask], on_remote_control_needed: RemoteControlPrompt
    ) -> list[LearnedPath]:
        """
        보류 과제들을 차례대로 질문자에게 띄워 해결한다.
        on_remote_control_needed 콜백이 실제 UI(원격 제어 팝업)와의 연동 지점이며,
        질문자가 클릭한 경로 리스트를 반환해야 한다.
        """
        learned_paths: list[LearnedPath] = []
        for task in blocked_tasks:
            # ★ URL 귀속형 학습 규칙 적용: 같은 URL에 이미 학습된 경로가 있으면 재사용 시도
            existing = self._memory_store.recall(task.learned_url)
            if existing is not None:
                learned_paths.append(LearnedPath(url=task.learned_url, click_path=existing))
                continue

            click_path = await on_remote_control_needed(task)
            learned = self._memory_store.remember(task.learned_url, click_path)
            learned_paths.append(learned)

        return learned_paths

    def on_target_url_changed(self, new_url: str) -> int:
        """
        테스트 대상 URL이 변경되었을 때 호출.
        Rule: if (current_test_url == learned_url) -> Keep_Memory() else -> Reset_Memory()
        새 URL을 제외한 모든 과거 기억을 리셋하여, 변경된 환경에서 잘못된 경로로
        헛삽질하는 것을 원천 차단한다.
        반환값: 리셋된 항목 수
        """
        return self._memory_store.reset_all_except(new_url)

    def get_learned_path_for(self, current_test_url: str) -> list[str] | None:
        """현재 테스트 URL에 대해 유효한(=동일 URL에서 학습된) 경로 기억을 조회한다"""
        return self._memory_store.recall(current_test_url)
