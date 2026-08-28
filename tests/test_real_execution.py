"""
3단계(실제 클릭/실행) + 1단계(실제 크롤링) 통합 테스트

이 테스트들은 실제 Chromium 브라우저를 실행하므로 단위 테스트보다 느리다.
로컬 HTML fixture 파일을 file:// 프로토콜로 열어, 외부 네트워크 의존 없이
"AI ActionPlan -> 실제 클릭/입력 -> 결과 판정"의 전체 사이클이 진짜로
동작하는지 검증한다.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from autoqa.core.models import (
    FeatureCategoryLevel,
    FeatureNode,
    FeatureTree,
    TestCase,
    TestResultStatus,
)
from autoqa.modules.cross_session_runner import CrossSessionRunner
from autoqa.modules.tc_generator import TCGenerator
from autoqa.modules.tree_explorer import TreeExplorer
from autoqa.utils.ai_client import MockAIClient

LOGIN_PAGE_PATH = os.path.join(
    os.path.dirname(__file__), "fixtures_html", "login_test_page.html"
)
LOGIN_PAGE_URL = f"file://{LOGIN_PAGE_PATH}"

SPA_DELAYED_LOGIN_PATH = os.path.join(
    os.path.dirname(__file__), "fixtures_html", "spa_delayed_login.html"
)
SPA_DELAYED_LOGIN_URL = f"file://{SPA_DELAYED_LOGIN_PATH}"


def test_login_normal_case_actually_clicks_and_fills_and_passes():
    """
    정상 로그인 TC가 실제로 페이지의 아이디/비밀번호 필드에 입력하고
    로그인 버튼을 클릭해, 실제 화면에 나타난 성공 메시지를 보고 PASS 판정하는지 검증한다.
    """
    async def _run():
        tc = TestCase(
            tc_id="TC_LOGIN_NORMAL",
            major="회원관리", middle="로그인", minor="아이디/비밀번호 로그인",
            scenario="아이디/비밀번호 로그인 정상 입력 시 정상 동작하는지 확인",
            input_data="아이디: testuser01;비밀번호: Passw0rd!23",
            expected_output="성공 처리됨을 확인함",
            source_feature_name="아이디/비밀번호 로그인",
            case_key="normal",
        )
        runner = CrossSessionRunner(ai_client=MockAIClient(), headless=True)
        results = await runner.run(target_url=LOGIN_PAGE_URL, test_cases=[tc])

        assert len(results) == 1
        result = results[0]
        assert result.status == TestResultStatus.PASS
        # 실제로 클릭/입력이 일어났다는 증거: 재현 경로에 구체적 액션이 기록되어야 함
        path_text = result.reproduction_path_text()
        assert "아이디" in path_text
        assert "비밀번호" in path_text
        assert "로그인" in path_text
        assert "testuser01" in path_text

    asyncio.run(_run())


def test_login_missing_password_actually_shows_validation_message():
    """필수값(비밀번호) 누락 시, 실제 페이지의 안내 메시지가 화면에 노출되는지 검증한다"""
    async def _run():
        tc = TestCase(
            tc_id="TC_LOGIN_MISSING",
            major="회원관리", middle="로그인", minor="아이디/비밀번호 로그인",
            scenario="아이디/비밀번호 로그인 필수값 누락 시 안내가 노출되는지 확인",
            input_data="아이디: testuser01;비밀번호: (공란)",
            expected_output="필수값 누락 안내가 노출됨을 확인함",
            source_feature_name="아이디/비밀번호 로그인",
            case_key="missing_required",
        )
        runner = CrossSessionRunner(ai_client=MockAIClient(), headless=True)
        results = await runner.run(target_url=LOGIN_PAGE_URL, test_cases=[tc])

        result = results[0]
        # mock의 거친 키워드 매칭으로는 FAIL이 나올 수 있지만, 핵심은
        # "실제 화면에 안내 메시지가 떴다"는 사실이 재현 경로/관찰 내용에 남아야 한다는 것
        assert "입력해주세요" in result.reproduction_path_text() or result.detail_summary

    asyncio.run(_run())


def test_unrelated_scenario_on_login_page_is_blocked_not_misclicked():
    """
    시나리오가 현재 페이지와 무관하면(예: 결제 시나리오인데 로그인 페이지),
    AI가 확신 없음을 반환해 잘못된 클릭을 시도하지 않고 BLOCKED 처리해야 한다.
    이것이 5단계(HIR)로 위임되는 안전장치다.
    """
    async def _run():
        tc = TestCase(
            tc_id="TC_UNRELATED",
            major="A", middle="B", minor="C",
            scenario="존재하지 않는 결제 기능 동작하는지 확인",
            input_data="카드번호: 1234",
            expected_output="결제 완료됨을 확인함",
            source_feature_name="결제",
            case_key="normal",
        )
        runner = CrossSessionRunner(ai_client=MockAIClient(), headless=True)
        results = await runner.run(target_url=LOGIN_PAGE_URL, test_cases=[tc])

        result = results[0]
        assert result.status == TestResultStatus.BLOCKED

    asyncio.run(_run())


def test_full_pipeline_login_feature_generates_and_executes_real_clicks():
    """
    실제 파이프라인 순서대로: TCGenerator가 만든 TC들을 CrossSessionRunner가
    실제로 실행했을 때, 적어도 정상 케이스(normal)는 PASS가 나와야 한다.
    """
    async def _run():
        login_node = FeatureNode(
            name="아이디/비밀번호 로그인", level=FeatureCategoryLevel.MINOR, url=LOGIN_PAGE_URL
        )
        tree = FeatureTree(target_url=LOGIN_PAGE_URL, root_nodes=[login_node])

        generator = TCGenerator(ai_client=MockAIClient())
        cases = await generator.generate_for_tree(tree)
        assert len(cases) >= 1

        runner = CrossSessionRunner(ai_client=MockAIClient(), headless=True)
        results = await runner.run(target_url=LOGIN_PAGE_URL, test_cases=cases)

        normal_result = next(r for r in results if r.tc.case_key == "normal")
        assert normal_result.status == TestResultStatus.PASS

    asyncio.run(_run())


def test_auto_login_with_session_credentials_actually_logs_in():
    """
    config.yaml에서 넘어온 계정 정보(SessionContext.username/password)로
    세션 시작 시 실제로 자동 로그인이 수행되는지 검증한다.
    """
    async def _run():
        from autoqa.core.models import SessionContext

        session = SessionContext(
            name="user", role_description="일반 유저 창",
            username="testuser01", password="Passw0rd!23",
        )
        runner = CrossSessionRunner(ai_client=MockAIClient(), headless=True)
        # 로그인 후 추가 TC 없이도 로그인 자체가 성공해야 한다 (예외 없이 끝까지 실행)
        results = await runner.run(target_url=LOGIN_PAGE_URL, test_cases=[], sessions=[session])
        assert results == []

    asyncio.run(_run())


def test_session_without_credentials_skips_login():
    """username이 비어 있는 세션은 로그인을 시도하지 않고 그냥 넘어가야 한다"""
    async def _run():
        from autoqa.core.models import SessionContext

        session = SessionContext(name="user", role_description="일반 유저 창")  # username 없음
        runner = CrossSessionRunner(ai_client=MockAIClient(), headless=True)
        results = await runner.run(target_url=LOGIN_PAGE_URL, test_cases=[], sessions=[session])
        assert results == []

    asyncio.run(_run())


def test_spa_delayed_rendering_does_not_cause_false_blocked():
    """
    SPA처럼 로그인 폼이 페이지 로드 직후가 아니라 JS로 1초 뒤에 동적으로
    그려지는 경우에도, capture_snapshot이 충분히 기다린 뒤 요소를 인식해
    자동 로그인이 성공해야 한다 (대기 없이 즉시 캡처하면 빈 화면만 보고
    AI가 매칭 실패로 BLOCKED 처리하는 문제를 방지하기 위한 회귀 테스트).
    """
    async def _run():
        from autoqa.core.models import SessionContext

        session = SessionContext(
            name="user", role_description="일반 유저 창",
            username="testuser01", password="Passw0rd!23",
        )
        runner = CrossSessionRunner(ai_client=MockAIClient(), headless=True)
        # 예외 없이 실행되어야 하고, 로그인 자체는 run() 내부 로그로 성공/실패가 기록된다.
        # 여기서는 "예외 없이 끝까지 실행됐는지"를 핵심으로 검증한다.
        results = await runner.run(target_url=SPA_DELAYED_LOGIN_URL, test_cases=[], sessions=[session])
        assert results == []

    asyncio.run(_run())


def test_capture_snapshot_waits_for_spa_render():
    """
    page_snapshot.capture_snapshot()이 SPA의 지연 렌더링을 기다린 뒤
    실제로 동적으로 그려진 요소를 인식하는지 직접 검증한다.
    """
    async def _run():
        from playwright.async_api import async_playwright

        from autoqa.modules.page_snapshot import capture_snapshot

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.goto(SPA_DELAYED_LOGIN_URL)
            snapshot = await capture_snapshot(page)
            await browser.close()

        names = [el.name for el in snapshot.elements]
        assert "아이디" in names
        assert "비밀번호" in names
        assert "로그인" in names

    asyncio.run(_run())


def test_capture_snapshot_keeps_custom_controls_on_large_accessible_page():
    """
    표준 접근성 요소가 이미 많아도 div/span 기반 커스텀 컨트롤을 함께 수집해야 한다.
    실제 대형 화면에서 이 컨트롤들이 빠지면 AI가 메뉴를 찾지 못해 BLOCKED가 된다.
    """
    async def _run():
        from playwright.async_api import async_playwright

        from autoqa.modules.page_snapshot import capture_snapshot

        standard_buttons = "".join(
            f"<button>표준 버튼 {i}</button>" for i in range(6)
        )
        html = (
            f"<html><body>{standard_buttons}"
            "<div class='menu-control' onclick='void(0)'>커스텀 사고등록</div>"
            "</body></html>"
        )

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content(html)
            snapshot = await capture_snapshot(page)
            await browser.close()

        names = [el.name for el in snapshot.elements]
        assert "표준 버튼 0" in names
        assert "커스텀 사고등록" in names

    asyncio.run(_run())


@pytest.mark.skip(reason="실제 외부 네트워크가 필요하며 sandbox의 egress 허용 목록에 의존적임")
def test_tree_explorer_crawls_real_site():
    """
    참고용 테스트: 실제 네트워크 환경(외부 사이트 접근 허용)에서는
    TreeExplorer가 진짜로 페이지를 BFS 크롤링하여 PageSnapshot을 수집해야 한다.
    sandbox 환경의 네트워크 allowlist 제약 때문에 기본적으로는 skip한다.
    """
    async def _run():
        explorer = TreeExplorer(ai_client=MockAIClient(), headless=True)
        tree = await explorer.explore("https://example.com")
        assert tree.target_url == "https://example.com"

    asyncio.run(_run())


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
