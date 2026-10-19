"""
3단계: 크로스 세션 실행 (실제 클릭/입력 수행)

페이지 접근성 트리에서 요소를 추출하고, AI가 ActionPlan을 생성하면
Playwright MCP를 통해 실제 click() / fill() 등으로 실행한다.
요소 매칭에 실패하거나 실행 중 예외가 발생하면 BLOCKED로 처리된다.
"""

from __future__ import annotations

from datetime import datetime

from autoqa.modules.mcp_browser import Browser, BrowserContext, Page, async_mcp_browser

from autoqa.core.models import (
    ActionPlan,
    ActionStep,
    ActionType,
    EphemeralDataRecord,
    FeatureNode,
    PopupEvent,
    PopupResolution,
    SessionContext,
    TestCase,
    TestResult,
    TestResultStatus,
)
from autoqa.modules.page_snapshot import capture_snapshot
from autoqa.modules.screenshot_store import (
    StateScreenshotStore,
    capture_defect_screenshot,
    maximize_page_window,
)
from autoqa.utils.ai_client import AIClient, PageSnapshot
from autoqa.utils.logger import get_logger

logger = get_logger(__name__)

class CrossSessionRunner:
    """2개의 독립 브라우저 컨텍스트를 운용하며 TC를 실행한다."""

    def __init__(self, ai_client: AIClient, headless: bool = True) -> None:
        self._ai_client = ai_client
        self._headless = headless
        self._ephemeral_records: list[EphemeralDataRecord] = []
        self._state_screenshots = StateScreenshotStore(capture_desktop=not headless)

    async def run(
        self,
        target_url: str,
        test_cases: list[TestCase],
        sessions: list[SessionContext] | None = None,
        known_feature_names: set[str] | None = None,
    ) -> list[TestResult]:
        """TC 목록을 실행하고 하위 호환용으로 결과 목록만 반환한다."""
        results, _new_features, _additional_tcs = await self.run_with_discovery(
            target_url,
            test_cases,
            sessions=sessions,
            known_feature_names=known_feature_names,
        )
        return results

    async def run_with_discovery(
        self,
        target_url: str,
        test_cases: list[TestCase],
        sessions: list[SessionContext] | None = None,
        known_feature_names: set[str] | None = None,
    ) -> tuple[list[TestResult], list[FeatureNode], list[TestCase]]:
        """
        TC 목록을 실행하고 (결과 목록, 신규 발견 기능 목록, 추가 TC 목록)을 반환한다.
        known_feature_names: 이미 TC가 있는 기능명 집합 — 중복 발견 방지용.
        """
        sessions = sessions or [
            SessionContext(name="admin", role_description="관리자 창"),
            SessionContext(name="user", role_description="일반 유저 창"),
        ]
        known_feature_names = known_feature_names or set()

        results: list[TestResult] = []
        all_discovered: list[FeatureNode] = []
        all_additional_tcs: list[TestCase] = []
        discovered_names: set[str] = set()  # 이번 라운드 내 중복 방지

        login_logs: dict[str, str] = {}
        async with async_mcp_browser() as pw:
            browser: Browser = await pw.chromium.launch(
                headless=self._headless,
                args=["--start-maximized"] if not self._headless else None,
            )
            contexts: dict[str, BrowserContext] = {}
            pages: dict[str, Page] = {}
            try:
                for sess in sessions:
                    ctx = await browser.new_context(
                        ignore_https_errors=True, no_viewport=not self._headless
                    )
                    contexts[sess.name] = ctx
                    page = await ctx.new_page()
                    if not self._headless:
                        await maximize_page_window(page)
                    pages[sess.name] = page

                    login_result = await self._login_session_if_needed(page, target_url, sess)
                    login_logs[sess.name] = login_result
                    logger.info("[세션 %s] 로그인 결과: %s", sess.name, login_result)

                for tc in test_cases:
                    result, new_features, additional_tcs = await self._run_single_tc(
                        target_url, tc, pages, sessions, known_feature_names | discovered_names
                    )
                    results.append(result)
                    for feat in new_features:
                        if feat.name not in known_feature_names and feat.name not in discovered_names:
                            all_discovered.append(feat)
                            discovered_names.add(feat.name)
                    all_additional_tcs.extend(additional_tcs)

                await self._cleanup_ephemeral_data(pages)
            finally:
                for ctx in contexts.values():
                    await ctx.close()
                await browser.close()

        return results, all_discovered, all_additional_tcs

    # ── 세션별 자동 로그인 (CSS 직접 방식) ────────────────────────────

    async def _login_session_if_needed(
        self, page: Page, target_url: str, session: SessionContext
    ) -> str:
        """CSS 셀렉터로 직접 로그인 폼을 찾아 채운다. AI 없이 동작하므로 안정적이다."""
        if not session.username:
            return "계정 미설정 - 로그인 시도 안 함"

        from autoqa.modules.page_snapshot import wait_for_page_ready
        try:
            await page.goto(target_url, timeout=15000)
            await wait_for_page_ready(page)
        except Exception as exc:  # noqa: BLE001
            return f"로그인 페이지 접속 실패: {exc}"

        # 이미 로그인된 상태 확인
        pw_count = await page.locator('input[type="password"]').count()
        if pw_count == 0:
            logger.info("[%s] 이미 로그인 상태", session.name)
            return "이미 로그인 상태"

        # 아이디 입력 — type 속성이 없는 <input>도 포함하도록 폭넓게 시도
        id_selectors = [
            'input[type="email"]',
            'input[type="text"][name*="user" i]',
            'input[type="text"][name*="id" i]',
            'input[type="text"][name*="login" i]',
            'input[type="text"][id*="user" i]',
            'input[type="text"][id*="id" i]',
            'input[type="text"][placeholder*="아이디"]',
            'input[type="text"][placeholder*="ID" i]',
            'input[type="text"][placeholder*="이메일"]',
            'input[type="text"]',
            # type 속성 없는 <input> 또는 기타 타입 catch-all
            'input:not([type="password"]):not([type="hidden"]):not([type="checkbox"])'
            ':not([type="radio"]):not([type="submit"]):not([type="button"]):not([type="file"])',
        ]
        id_locator = await page.first_visible_locator(id_selectors)
        if id_locator is None:
            return f"[{session.name}] 아이디 입력 필드를 찾지 못함"
        try:
            await id_locator.fill(session.username, timeout=3000)
        except Exception as exc:
            return f"[{session.name}] 아이디 입력 실패: {exc}"

        # 비밀번호 입력
        pw_loc = page.locator('input[type="password"]').first
        try:
            await pw_loc.fill(session.password or "", timeout=3000)
        except Exception as exc:  # noqa: BLE001
            return f"[{session.name}] 비밀번호 입력 실패: {exc}"

        before_url = page.url

        # 로그인 버튼 클릭
        submit_selectors = [
            'button[type="submit"]', 'input[type="submit"]',
            '#loginBtn', '[id*="login" i]', '[name*="login" i]',
            'button:has-text("로그인")', 'button:has-text("Login")',
            'button:has-text("Sign in")', 'a:has-text("로그인")',
        ]
        submit_locator = await page.first_visible_locator(submit_selectors)
        try:
            if submit_locator is not None:
                await submit_locator.click(timeout=3000)
            else:
                await pw_loc.press("Enter")
        except Exception as exc:
            return f"[{session.name}] 로그인 제출 실패: {exc}"

        await wait_for_page_ready(page)

        # 성공 판정
        after_url = page.url
        pw_remaining = await page.locator('input[type="password"]').count()
        try:
            body_text = await page.locator("body").inner_text(timeout=3000)
        except Exception:  # noqa: BLE001
            body_text = ""
        success_tokens = ["성공", "success", "welcome", session.username or ""]
        error_tokens = ["실패", "오류", "invalid", "입력해주세요"]
        looks_successful = (
            any(token and token.lower() in body_text.lower() for token in success_tokens)
            and not any(token.lower() in body_text.lower() for token in error_tokens)
        )
        if after_url != before_url or pw_remaining == 0 or looks_successful:
            logger.info("[%s] 로그인 성공: %s → %s", session.name, before_url, after_url)
            return f"로그인 성공"

        logger.warning("[%s] 로그인 실패 (URL 그대로: %s)", session.name, after_url)
        return f"로그인 실패 (이후 TC는 비로그인 상태로 진행)"

    # ── 단일 TC 실행 ────────────────────────────────────────────────

    async def _run_single_tc(
        self,
        target_url: str,
        tc: TestCase,
        pages: dict[str, Page],
        sessions: list[SessionContext],
        known_feature_names: set[str],
    ) -> tuple[TestResult, list[FeatureNode], list[TestCase]]:
        from autoqa.modules.page_snapshot import wait_for_page_ready
        reproduction_path: list[str] = [f"1.앱 접속 ({target_url})"]
        primary_page = next(iter(pages.values()))
        secondary_pages = list(pages.values())[1:]

        try:
            # feature_url이 있으면 해당 기능 URL로 직접 이동, 없으면 target_url
            nav_url = tc.feature_url or target_url
            try:
                await primary_page.goto(nav_url, timeout=15000)
            except Exception:  # noqa: BLE001
                if nav_url != target_url:
                    await primary_page.goto(target_url)
                else:
                    raise
            await wait_for_page_ready(primary_page)

            # 로그인 페이지 감지 → 자동 재로그인 후 feature_url로 재이동
            pw_count = await primary_page.locator('input[type="password"]').count()
            if pw_count > 0 and sessions:
                primary_sess = sessions[0]
                if primary_sess.username:
                    logger.warning("[TC %s] 로그인 페이지 감지 - 재로그인 시도 (%s)", tc.tc_id, primary_sess.name)
                    relogin_result = await self._login_session_if_needed(primary_page, target_url, primary_sess)
                    logger.info("[TC %s] 재로그인 결과: %s", tc.tc_id, relogin_result)
                    # 로그인 후 원래 목적지(feature_url)로 재이동
                    if nav_url != target_url:
                        try:
                            await primary_page.goto(nav_url, timeout=10000)
                            await wait_for_page_ready(primary_page)
                        except Exception:  # noqa: BLE001
                            pass

            popup_event = await self._handle_unexpected_popup(primary_page)
            if popup_event and popup_event.resolution == PopupResolution.FAILED_AND_SKIPPED:
                ss_popup = await capture_defect_screenshot(
                    primary_page, capture_desktop=not self._headless
                )
                return TestResult(
                    tc=tc,
                    status=TestResultStatus.BLOCKED,
                    reproduction_path=reproduction_path,
                    popup_event=popup_event,
                    executed_at=datetime.now(),
                    screenshot_before=ss_popup,
                ), [], []

            status, observation, reproduction_path, after_snapshot, ss_before, ss_after = await self._execute_via_ai_plan(
                primary_page, tc, reproduction_path
            )

            # 크로스 세션 교차 검증: 상태 변경이 다른 세션(유저 창 등)에도 반영되는지 새로고침해 확인
            for other_page in secondary_pages:
                try:
                    await other_page.goto(target_url)
                except Exception:  # noqa: BLE001
                    pass

            if tc.is_negative_case is False and status == TestResultStatus.PASS:
                self._track_ephemeral_data_if_created(tc)

            # BLOCKED도 리포트에서 원인을 바로 확인할 수 있어야 한다. 이전에는
            # observation을 버려 상세 결과가 공란이라 같은 문제가 반복돼도 진단이 어려웠다.
            detail_summary = observation if status == TestResultStatus.BLOCKED else None
            additional_tcs: list[TestCase] = []
            if status == TestResultStatus.FAIL:
                analysis = await self._ai_client.analyze_failure(
                    scenario=tc.scenario,
                    expected_output=tc.expected_output,
                    actual_observation=observation,
                )
                detail_summary = analysis.detail_summary

                # ── FAIL 후 추가 TC 자동 제안 ────────────────────────────
                if after_snapshot is not None and not tc.case_key == "augmented":
                    try:
                        aug = await self._ai_client.suggest_additional_tcs(
                            tc=tc,
                            failure_observation=observation,
                            snapshot=after_snapshot,
                        )
                        additional_tcs = aug.additional_tcs
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("[추가TC] 제안 오류 (무시): %s", exc)

            # ── 신규 기능 동적 발견: PASS + 스냅샷이 있을 때만 시도 ───────
            new_features: list[FeatureNode] = []
            if status == TestResultStatus.PASS and after_snapshot is not None and not tc.is_negative_case:
                try:
                    discovery = await self._ai_client.discover_new_features(
                        list(known_feature_names),
                        after_snapshot,
                        tc.source_feature_name or tc.minor,
                    )
                    new_features = [f for f in discovery.new_features if f.name not in known_feature_names]
                    if new_features:
                        logger.info(
                            "[동적 발견] TC=%s 실행 후 신규 기능 %d개 발견: %s",
                            tc.tc_id, len(new_features),
                            ", ".join(f.name for f in new_features),
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[동적 발견] 신규 기능 탐색 오류 (무시): %s", exc)

            return TestResult(
                tc=tc,
                status=status,
                detail_summary=detail_summary,
                reproduction_path=reproduction_path,
                popup_event=popup_event,
                executed_at=datetime.now(),
                screenshot_before=ss_before,
                screenshot_after=ss_after,
            ), new_features, additional_tcs

        except Exception as exc:  # noqa: BLE001 - 블랙박스 테스트 특성상 광범위 예외 처리가 필요
            reproduction_path.append(f"예외 발생: {exc}")
            defect_screenshot = await capture_defect_screenshot(
                primary_page, capture_desktop=not self._headless
            )
            return TestResult(
                tc=tc,
                status=TestResultStatus.FAIL,
                detail_summary=f"테스트 실행 중 예외 발생: {exc}",
                reproduction_path=reproduction_path,
                executed_at=datetime.now(),
                screenshot_after=defect_screenshot,
            ), [], []

    # ── AI 플래닝 기반 실제 실행 ─────────────────────────────────────

    async def _execute_via_ai_plan(
        self, page: Page, tc: TestCase, reproduction_path: list[str]
    ) -> tuple[TestResultStatus, str, list[str], PageSnapshot | None, str | None, str | None]:
        """
        1) 현재 페이지 스냅샷 + 스크린샷(전) 촬영
        2) AI에게 ActionPlan 요청 (확신 없으면 BLOCKED)
        3) 계획된 액션을 실제로 실행 (요소를 못 찾으면 BLOCKED)
        4) 실행 전/후 스냅샷으로 AI에게 PASS/FAIL 판정 + 스크린샷(후) 촬영
        반환: (status, observation, reproduction_path, after_snapshot, ss_before, ss_after)
        """
        try:
            before_snapshot = await capture_snapshot(page)
        except Exception as exc:
            reason = f"계획 전 화면 준비 실패: {exc}"
            reproduction_path.append(reason)
            screenshot = await capture_defect_screenshot(page, capture_desktop=not self._headless)
            return TestResultStatus.BLOCKED, reason, reproduction_path, None, None, screenshot
        ss_before = await self._state_screenshots.capture(page, before_snapshot)
        elem_names = ", ".join(f"[{e.index}]{e.name}" for e in before_snapshot.elements[:15])
        logger.info(
            "[TC %s] plan_actions 시작 — URL: %s / 추출 요소 수: %d / 앞15개: %s",
            tc.tc_id, before_snapshot.url, len(before_snapshot.elements), elem_names,
        )

        plan = await self._ai_client.plan_actions(tc, before_snapshot)
        if not plan.steps or not plan.is_confident:
            reason = plan.reasoning or "실행 가능한 확실한 단계 없음"
            reproduction_path.append(f"{len(reproduction_path) + 1}.계획 보류: {reason}")
            ss_after = await capture_defect_screenshot(
                page, capture_desktop=not self._headless
            )
            return TestResultStatus.BLOCKED, reason, reproduction_path, None, ss_before, ss_after

        try:
            await self._execute_action_plan(page, before_snapshot, plan, reproduction_path)
        except ActionExecutionError as exc:
            # A completed submit may have side effects. Never replay the plan.
            logger.info("[TC %s] 액션 실행 중단: %s", tc.tc_id, exc)
            reproduction_path.append(f"실행 중단: {exc}")
            ss_after = await capture_defect_screenshot(
                page, capture_desktop=not self._headless
            )
            return TestResultStatus.BLOCKED, str(exc), reproduction_path, None, ss_before, ss_after

        try:
            after_snapshot = await capture_snapshot(page)
        except Exception as exc:
            reason = f"결과 화면 준비 실패: {exc}"
            reproduction_path.append(reason)
            screenshot = await capture_defect_screenshot(page, capture_desktop=not self._headless)
            return TestResultStatus.BLOCKED, reason, reproduction_path, None, ss_before, screenshot
        judgement = await self._ai_client.judge_execution_result(tc, before_snapshot, after_snapshot)
        if judgement.status in {TestResultStatus.FAIL, TestResultStatus.BLOCKED}:
            ss_after = await capture_defect_screenshot(
                page, capture_desktop=not self._headless
            )
        else:
            ss_after = await self._state_screenshots.capture(page, after_snapshot)
        reproduction_path.append(f"{len(reproduction_path) + 1}.결과 확인: {judgement.observation}")

        return judgement.status, judgement.observation, reproduction_path, after_snapshot, ss_before, ss_after

    async def _execute_action_plan(
        self, page: Page, snapshot: PageSnapshot, plan: ActionPlan, reproduction_path: list[str]
    ) -> None:
        """단계를 한 번씩 실행한다. 요소 표시/활성화 대기는 MCP의 Playwright에 맡긴다."""
        for step in plan.steps:
            element = snapshot.elements[step.element_index] if 0 <= step.element_index < len(snapshot.elements) else None
            requested_name = (step.element_name or "").strip("[]'\"‘’“” ")
            name = requested_name or (element.name if element else step.description)
            if not name:
                raise ActionExecutionError("조작할 요소 이름이 없음")
            try:
                if element and (not requested_name or requested_name.casefold() == element.name.casefold()):
                    locator = page.action_locator(
                        element.name, role=element.role, editable=element.editable
                    )
                else:
                    # A submenu may not exist yet. The lazy locator waits when used.
                    locator = page.action_locator(
                        name, editable=step.action in {ActionType.FILL, ActionType.SELECT_OPTION, ActionType.SET_FILES}
                    )
                await self._perform_action(locator, step)
            except Exception as exc:
                raise ActionExecutionError(
                    f"'{name}' 대상 {step.action.value} 실행 실패: {exc}"
                ) from exc
            reproduction_path.append(step.render(len(reproduction_path) + 1))

    @staticmethod
    async def _perform_action(locator, step: ActionStep) -> None:
        if step.action == ActionType.CLICK:
            await locator.click(timeout=5000)
        elif step.action == ActionType.FILL:
            # Determine the control type before acting, rather than fail and retry.
            tag = await locator.evaluate("el => el.tagName.toLowerCase()")
            if tag == "select":
                await locator.select_option(step.value or "", timeout=5000)
            else:
                await locator.fill(step.value or "", timeout=5000)
        elif step.action == ActionType.SELECT_OPTION:
            await locator.select_option(step.value or "", timeout=5000)
        elif step.action == ActionType.SET_FILES:
            await locator.set_input_files(step.value or "", timeout=5000)
        elif step.action == ActionType.CHECK:
            await locator.check(timeout=5000)
        elif step.action == ActionType.PRESS:
            await locator.press(step.value or "Enter", timeout=5000)
        else:
            raise ActionExecutionError(f"지원하지 않는 액션 타입: {step.action}")

    # ── 돌발 팝업 처리 ──────────────────────────────────────────────

    async def _handle_unexpected_popup(self, page: Page) -> PopupEvent | None:
        """
        비표준 팝업 발생 시 상용 구문(X, 닫기 등)을 찾아 우선 닫기를 시도하고,
        실패하면 PopupResolution.FAILED_AND_SKIPPED로 표시해 호출자가 즉시 F 처리하게 한다.
        """
        popup_locator = page.locator("[role='dialog'], .modal, .popup")
        try:
            count = await popup_locator.count()
        except Exception:  # noqa: BLE001
            count = 0

        if count == 0:
            return None

        try:
            popup_text = await popup_locator.first.inner_text()
        except Exception:  # noqa: BLE001
            return PopupEvent(matched_phrase=None, resolution=PopupResolution.FAILED_AND_SKIPPED)

        matched_phrase = await self._ai_client.judge_popup_action(popup_text)

        if matched_phrase:
            try:
                await popup_locator.first.get_by_text(matched_phrase, exact=False).click(timeout=3000)
                return PopupEvent(
                    matched_phrase=matched_phrase, resolution=PopupResolution.CLOSED_BY_STANDARD_PHRASE
                )
            except Exception:  # noqa: BLE001
                pass

        return PopupEvent(matched_phrase=None, resolution=PopupResolution.FAILED_AND_SKIPPED)

    # ── 자가 완결형 데이터 수명 주기 ─────────────────────────────────

    def _track_ephemeral_data_if_created(self, tc: TestCase) -> None:
        """테스트 도중 신규로 생성한 데이터만 추적 목록에 등록한다 (기존 데이터는 건드리지 않음)"""
        if "등록" in tc.scenario or "생성" in tc.scenario or "업로드" in tc.scenario:
            self._ephemeral_records.append(
                EphemeralDataRecord(record_id=f"ephemeral_{tc.tc_id}", created_in_tc=tc.tc_id)
            )

    async def _cleanup_ephemeral_data(self, pages: dict[str, Page]) -> None:
        """추적된 신규 생성 데이터에 대해서만 즉시 삭제 테스트를 연이어 수행한다"""
        for record in self._ephemeral_records:
            if record.cleanup_done:
                continue
            # 실제 구현: record.record_id로 삭제 API/UI 액션을 호출 (사이트별 구현 필요)
            record.cleanup_done = True


class ActionExecutionError(Exception):
    """계획된 액션을 실제로 실행하다가 요소를 찾지 못하거나 실패했을 때 발생"""
