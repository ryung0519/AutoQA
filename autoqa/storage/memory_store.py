"""
URL 귀속형 휘발성 학습 메모리 저장소 (Context-Aware Reset)

기획서 5단계 핵심 규칙:
    Rule: if (current_test_url == learned_url) -> Keep_Memory() else -> Reset_Memory()

질문자가 가르쳐 준 클릭 경로 기억은 오직 "동일한 URL 환경"에서만 유지된다.
테스트 대상 URL이 바뀌면 과거 기억은 즉시 리셋되어, 변경된 사이트 구조에서
잘못된 경로로 헛삽질하는 것을 막는다.
"""

from __future__ import annotations

import json
from pathlib import Path

from autoqa.core.models import LearnedPath


class UrlBoundMemoryStore:
    """
    URL을 key로 하는 학습 경로 저장소.
    in-memory + 선택적 파일 영속화(JSON)를 모두 지원한다.
    """

    def __init__(self, persist_path: str | None = None) -> None:
        self._memory: dict[str, LearnedPath] = {}
        self._persist_path = Path(persist_path) if persist_path else None
        if self._persist_path and self._persist_path.exists():
            self._load_from_disk()

    # ── 핵심 규칙 구현 ──────────────────────────────────────────────

    def remember(self, url: str, click_path: list[str]) -> LearnedPath:
        """질문자가 직접 클릭해 알려준 경로를 해당 URL에 귀속시켜 기억한다"""
        learned = LearnedPath(url=url, click_path=click_path)
        self._memory[url] = learned
        self._save_to_disk()
        return learned

    def recall(self, current_test_url: str) -> list[str] | None:
        """
        Rule: if (current_test_url == learned_url) -> Keep_Memory() else -> Reset_Memory()

        동일 URL이면 기억된 클릭 경로를 반환하고,
        URL이 다르면(=환경이 바뀌었으면) 해당 기억을 리셋하고 None을 반환한다.
        """
        learned = self._memory.get(current_test_url)
        if learned is None:
            return None

        if learned.is_valid_for(current_test_url):
            return learned.click_path  # Keep_Memory()

        # 이론적으로 dict key가 url이라 항상 일치하지만,
        # 규칙을 명시적으로 드러내기 위해 reset 분기를 유지한다.
        self.reset(current_test_url)  # Reset_Memory()
        return None

    def reset(self, url: str) -> None:
        """특정 URL에 대한 기억을 즉시 리셋한다"""
        if url in self._memory:
            del self._memory[url]
            self._save_to_disk()

    def reset_all_except(self, current_url: str) -> int:
        """
        테스트 대상 URL이 변경되었을 때, 새 URL을 제외한 모든 과거 기억을 정리한다.
        반환값: 리셋된 항목 수
        """
        stale_urls = [u for u in self._memory if u != current_url]
        for u in stale_urls:
            del self._memory[u]
        if stale_urls:
            self._save_to_disk()
        return len(stale_urls)

    def has_memory_for(self, url: str) -> bool:
        return url in self._memory

    # ── 영속화 (선택적) ─────────────────────────────────────────────

    def _save_to_disk(self) -> None:
        if not self._persist_path:
            return
        data = {
            url: {"click_path": lp.click_path, "learned_at": lp.learned_at.isoformat()}
            for url, lp in self._memory.items()
        }
        self._persist_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _load_from_disk(self) -> None:
        try:
            raw = json.loads(self._persist_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        for url, payload in raw.items():
            self._memory[url] = LearnedPath(url=url, click_path=payload["click_path"])
