"""
3단계: 크로스 세션 실행 (실제 클릭/입력 수행)

페이지 접근성 트리에서 요소를 추출하고, AI가 ActionPlan을 생성하면
실제 page.click() / fill() 등으로 실행한다.
요소 매칭에 실패하거나 실행 중 예외가 발생하면 BLOCKED로 처리된다.
"""

from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime
from pathlib import Path

from playwright.async_api import Browser, BrowserContext, Page, async_playwright

from autoqa.core.models import (
    ActionPlan,
    PageElement,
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
from autoqa.utils.ai_client import AIClient, PageSnapshot
from autoqa.utils.logger import get_logger

logger = get_logger(__name__)

MAX_PLANNING_ATTEMPTS = 3


async def _resolve_if_label(page: Page, loc):
    """locator가 <label> 태그이면 for 속성의 input으로 대체 반환. 아니면 그대로 반환. 사용 불가면 None."""
    try:
        tag = await loc.evaluate("el => el.tagName.toLowerCase()")
        if tag == "label":
            for_id = await loc.get_attribute("for")
            if for_id:
                target = page.locator(f"#{for_id}").first
                if await target.count() > 0:
                    return target
            return None
    except Exception:  # noqa: BLE001
        pass
    return loc
SCREENSHOT_ROOT = Path("outputs/screenshots")
STATE_SCREENSHOT_DIR = SCREENSHOT_ROOT / "states"
DEFECT_SCREENSHOT_DIR = SCREENSHOT_ROOT / "defects"


class CrossSessionRunner:
    """2개의 독립 브라우저 컨텍스트를 운용하며 TC를 실행한다."""

    def __init__(self, ai_client: AIClient, headless: bool = True) -> None:
        self._ai_client = ai_client
        self._headless = headless
        self._ephemeral_records: list[EphemeralDataRecord] = []
        self._screenshot_hashes: set[str] = set()  # 중복 이미지 방지용 MD5 해시 집합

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
        async with async_playwright() as pw:
            browser: Browser = await pw.chromium.launch(headless=self._headless)
            contexts: dict[str, BrowserContext] = {}
            pages: dict[str, Page] = {}
            try:
                for sess in sessions:
                    ctx = await browser.new_context(ignore_https_errors=True)
                    contexts[sess.name] = ctx
                    page = await ctx.new_page()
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
        id_filled = False
        for sel in id_selectors:
            try:
                loc = page.locator(sel).first
                if await loc.count() and await loc.is_visible(timeout=1500):
                    await loc.fill(session.username, timeout=3000)
                    id_filled = True
                    break
            except Exception:  # noqa: BLE001
                continue
        if not id_filled:
            logger.warning("[%s] 아이디 입력 필드를 찾지 못했습니다 (로그인 실패 가능성 높음)", session.name)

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
            'button[type="button"]', 'input[type="button"]',
            '#loginBtn', '[id*="login" i]', '[name*="login" i]',
            'button:has-text("로그인")', 'button:has-text("Login")',
            'button:has-text("Sign in")', 'a:has-text("로그인")',
        ]
        submitted = False
        for sel in submit_selectors:
            try:
                loc = page.locator(sel).first
                if await loc.count() and await loc.is_visible(timeout=1500):
                    await loc.click(timeout=3000)
                    submitted = True
                    break
            except Exception:  # noqa: BLE001
                continue
        if not submitted:
            try:
                await pw_loc.press("Enter")
            except Exception as exc:  # noqa: BLE001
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
                await wait_for_page_ready(primary_page)
            except Exception:  # noqa: BLE001
                if nav_url != target_url:
                    await primary_page.goto(target_url)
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
                ss_popup = await self._take_unique_screenshot(primary_page, is_defect=True)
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
            return TestResult(
                tc=tc,
                status=TestResultStatus.FAIL,
                detail_summary=f"테스트 실행 중 예외 발생: {exc}",
                reproduction_path=reproduction_path,
                executed_at=datetime.now(),
            ), [], []

    # ── 스크린샷 촬영 ────────────────────────────────────────────────

    async def _take_unique_screenshot(self, page: Page, is_defect: bool = False) -> str | None:
        """현재 화면을 PNG로 저장한다. 이전에 찍은 것과 동일한 화면이면 저장하지 않고 None 반환."""
        try:
            png_bytes = await page.screenshot(full_page=False)
        except Exception:
            return None

        hash_scope = "defect" if is_defect else "state"
        img_hash = f"{hash_scope}:{hashlib.md5(png_bytes).hexdigest()}"
        if img_hash in self._screenshot_hashes:
            return None
        self._screenshot_hashes.add(img_hash)

        screenshots_dir = DEFECT_SCREENSHOT_DIR if is_defect else STATE_SCREENSHOT_DIR
        screenshots_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d %H %M %S")
        path = screenshots_dir / f"{ts}.png"
        suffix = 1
        while path.exists():
            path = screenshots_dir / f"{ts}_{suffix:03d}.png"
            suffix += 1
        path.write_bytes(png_bytes)
        return str(path)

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
        before_snapshot = await capture_snapshot(page)
        ss_before = await self._take_unique_screenshot(page)
        elem_names = ", ".join(f"[{e.index}]{e.name}" for e in before_snapshot.elements[:15])
        logger.info(
            "[TC %s] plan_actions 시작 — URL: %s / 추출 요소 수: %d / 앞15개: %s",
            tc.tc_id, before_snapshot.url, len(before_snapshot.elements), elem_names,
        )

        plan: ActionPlan | None = None
        failure_context = ""
        reasons: list[str] = []
        for attempt in range(1, MAX_PLANNING_ATTEMPTS + 1):
            if attempt > 1:
                before_snapshot = await capture_snapshot(page)
            plan = await self._ai_client.plan_actions(
                tc, before_snapshot, failure_context=failure_context
            )
            if plan.steps:
                break
            reason = plan.reasoning or "실행 가능한 단계 없음"
            reasons.append(reason)
            logger.info(
                "[TC %s] 플래닝 %d/%d 실패 (%s)",
                tc.tc_id, attempt, MAX_PLANNING_ATTEMPTS, reason,
            )
            failure_context = (
                f"{attempt}차 계획의 steps가 비어 있었음. 사유: {reason}. "
                "가시 텍스트와 실제 요소 이름을 다시 대조해 실행 가능한 대체 경로를 찾으세요."
            )

        if plan is None or not plan.steps:
            final_reason = reasons[-1] if reasons else "실행 가능한 단계 없음"
            logger.warning(
                "[TC %s] BLOCKED — %d회 계획 후에도 steps 없음: %s",
                tc.tc_id, MAX_PLANNING_ATTEMPTS, final_reason,
            )
            reproduction_path.append(
                f"2.AI가 {MAX_PLANNING_ATTEMPTS}회 계획했으나 실행 단계 없음 "
                f"(사유: {final_reason})"
            )
            ss_after = await self._take_unique_screenshot(page, is_defect=True)
            return (
                TestResultStatus.BLOCKED,
                f"AI가 {MAX_PLANNING_ATTEMPTS}회 계획했으나 실행 단계를 생성하지 못함: {final_reason}",
                reproduction_path, None, ss_before, ss_after,
            )

        if not plan.is_confident:
            logger.info("[TC %s] AI 확신 부족이나 단계(%d개) 존재 → 실행 시도", tc.tc_id, len(plan.steps))

        try:
            await self._execute_action_plan(page, before_snapshot, plan, reproduction_path)
        except ActionExecutionError as exc:
            # 실행 실패 → reflection: 현재 페이지 상태로 재계획
            logger.info("[TC %s] 액션 실행 실패: %s → reflection 재시도", tc.tc_id, exc)
            fresh_snapshot = await capture_snapshot(page)
            retry_plan = await self._ai_client.plan_actions(
                tc, fresh_snapshot,
                failure_context=f"'{exc}' 오류 발생. 현재 페이지 상태를 보고 다른 방법으로 시도하세요.",
            )
            if not retry_plan.steps:
                reproduction_path.append(f"실행 재시도 실패: {exc}")
                ss_after = await self._take_unique_screenshot(page, is_defect=True)
                return TestResultStatus.BLOCKED, f"재시도 후에도 액션 실행 실패: {exc}", reproduction_path, None, ss_before, ss_after
            try:
                await self._execute_action_plan(page, fresh_snapshot, retry_plan, reproduction_path)
            except ActionExecutionError as exc2:
                logger.warning("[TC %s] 재시도도 실패: %s", tc.tc_id, exc2)
                reproduction_path.append(f"실행 재시도 실패: {exc2}")
                ss_after = await self._take_unique_screenshot(page, is_defect=True)
                return TestResultStatus.BLOCKED, f"재시도 후에도 액션 실행 실패: {exc2}", reproduction_path, None, ss_before, ss_after

        after_snapshot = await capture_snapshot(page)
        judgement = await self._ai_client.judge_execution_result(tc, before_snapshot, after_snapshot)
        ss_after = await self._take_unique_screenshot(
            page,
            is_defect=judgement.status in {TestResultStatus.FAIL, TestResultStatus.BLOCKED},
        )
        reproduction_path.append(f"{len(reproduction_path) + 1}.결과 확인: {judgement.observation}")

        return judgement.status, judgement.observation, reproduction_path, after_snapshot, ss_before, ss_after

    async def _execute_action_plan(
        self, page: Page, snapshot: PageSnapshot, plan: ActionPlan, reproduction_path: list[str]
    ) -> None:
        """ActionPlan의 각 스텝을 실제 Playwright 동작으로 실행한다.

        요소를 찾는 우선순위:
          1) element_index가 유효하면 snapshot 기반 → ARIA role+name → get_by_text → CSS
          2) element_index==-1 또는 범위 초과면 element_name/description 텍스트로 동적 검색
          3) CLICK 후 서브메뉴 전개 대기
        """
        for step in plan.steps:
            step_no = len(reproduction_path) + 1
            if step.element_index == -1 or step.element_index >= len(snapshot.elements):
                raw_name = step.element_name or step.description or ""
                # AI가 '[메뉴명]' 형식의 따옴표·대괄호를 그대로 쓰는 경우 제거
                clean_name = raw_name.strip("[]'\"‘’“” ")
                search_name = clean_name or raw_name
                if not search_name:
                    raise ActionExecutionError(
                        f"element_index={step.element_index}이고 element_name도 없음"
                    )

                try:
                    locator = await self._find_dynamic_element(page, search_name)
                except ActionExecutionError:
                    # 폴백: AI가 스냅샷 내 요소를 잘못 -1로 지정한 경우 이름 매칭
                    matched = next(
                        (
                            el for el in snapshot.elements
                            if el.name.strip() == search_name
                            or search_name in el.name
                            or el.name in search_name
                        ),
                        None,
                    )
                    if matched:
                        logger.info(
                            "[스냅샷폴백] '%s' → 요소[%d]('%s')로 대체",
                            search_name, matched.index, matched.name,
                        )
                        locator = await self._resolve_locator(page, matched)
                    else:
                        raise ActionExecutionError(f"동적 요소를 찾을 수 없음: '{raw_name}'")
                label = search_name
            else:
                element = snapshot.elements[step.element_index]
                requested_name = (step.element_name or "").strip("[]'\"‘’“” ")
                indexed_name = element.name.strip()

                # LLM이 클릭 뒤 새 화면의 index를 예상해서 반환하면 그 번호가 이전
                # 스냅샷의 전혀 다른 요소를 가리킬 수 있다. 이름이 다를 때는 현재 DOM의
                # element_name을 우선 사용하고, 찾지 못한 경우에만 index로 폴백한다.
                names_match = (
                    not requested_name
                    or requested_name.casefold() == indexed_name.casefold()
                    or requested_name.casefold() in indexed_name.casefold()
                    or indexed_name.casefold() in requested_name.casefold()
                )
                if names_match:
                    locator = await self._resolve_locator(page, element)
                    label = indexed_name
                else:
                    try:
                        locator = await self._find_dynamic_element(page, requested_name)
                        label = requested_name
                        logger.info(
                            "[이름우선] 계획 index=%d('%s') 대신 현재 DOM의 '%s' 사용",
                            step.element_index, indexed_name, requested_name,
                        )
                    except ActionExecutionError:
                        locator = await self._resolve_locator(page, element)
                        label = indexed_name

            try:
                await self._perform_action(locator, step)
            except Exception as exc:  # noqa: BLE001
                err = str(exc)
                if step.action == ActionType.FILL and (
                    "not an <input>" in err or "not a " in err
                ):
                    # <select> 요소 → select_option으로 자동 전환
                    try:
                        tag = await locator.evaluate("el => el.tagName.toLowerCase()")
                        if tag == "select":
                            await locator.select_option(step.value or "", timeout=5000)
                            reproduction_path.append(f"{step_no}.{step.description or step.action.value}")
                            continue
                    except Exception:  # noqa: BLE001
                        pass
                    # label 요소를 fill 하려다 실패 → label의 for 속성으로 input 찾아 재시도
                    try:
                        for_attr = await locator.get_attribute("for")
                        if for_attr:
                            input_loc = page.locator(f"#{for_attr}").first
                            if await input_loc.count() > 0:
                                await input_loc.fill(step.value or "", timeout=5000)
                                reproduction_path.append(f"{step_no}.{step.description or step.action.value}")
                                continue
                    except Exception:  # noqa: BLE001
                        pass
                raise ActionExecutionError(
                    f"'{label}' 대상 {step.action.value} 실행 실패: {exc}"
                ) from exc

            reproduction_path.append(f"{step_no}.{step.description or step.action.value}")

            # CLICK 후 서브메뉴·페이지 전환 대기 (패널 애니메이션 포함)
            if step.action == ActionType.CLICK:
                await asyncio.sleep(1.0)

    @staticmethod
    async def _find_dynamic_element(page: Page, search_text: str):
        """동적으로 나타난 요소(서브메뉴, 팝업 버튼 등)를 텍스트로 찾는다."""
        # 1) 정확한 innerText
        loc = page.get_by_text(search_text, exact=True).first
        if await loc.count() > 0:
            resolved = await _resolve_if_label(page, loc)
            if resolved:
                return resolved
        # 2) 부분 innerText
        loc = page.get_by_text(search_text, exact=False).first
        if await loc.count() > 0:
            resolved = await _resolve_if_label(page, loc)
            if resolved:
                return resolved
        # 3) ARIA role + name (aria-label 속성만 있고 innerText 없는 버튼/링크 대응)
        for role in (
            "button", "link", "menuitem", "tab", "option",
            "combobox", "listitem", "navigation", "checkbox", "switch",
        ):
            try:
                loc = page.get_by_role(role, name=search_text, exact=False).first  # type: ignore[arg-type]
                if await loc.count() > 0:
                    return loc
            except Exception:  # noqa: BLE001
                pass
        # 4) 인터랙티브 요소에서 부분 텍스트 (has_text 필터)
        short = search_text[:20].strip()
        loc = page.locator(
            'button:visible, a:visible, [role="menuitem"]:visible, [role="button"]:visible, li:visible'
        ).filter(has_text=short).first
        if await loc.count() > 0:
            return loc
        # 5) 특수문자(괄호 등) 없는 핵심 단어로 재시도
        import re as _re  # noqa: PLC0415
        core = _re.sub(r"[()（）\[\]『』【】]", "", search_text).strip()
        if core and core != search_text:
            loc = page.get_by_text(core, exact=False).first
            if await loc.count() > 0:
                return loc
            for role in ("button", "link", "menuitem", "tab"):
                try:
                    loc = page.get_by_role(role, name=core, exact=False).first  # type: ignore[arg-type]
                    if await loc.count() > 0:
                        return loc
                except Exception:  # noqa: BLE001
                    pass
        raise ActionExecutionError(f"동적 요소를 찾을 수 없음: '{search_text}'")

    @staticmethod
    async def _resolve_locator(page: Page, element: "PageElement"):
        """여러 전략으로 요소 locator를 반환한다. 모두 실패하면 ActionExecutionError."""
        _ARIA_ROLES = {
            "button", "link", "textbox", "checkbox", "radio",
            "combobox", "menuitem", "tab", "switch", "searchbox",
            "option", "listitem", "menu", "navigation",
        }
        name = element.name
        role = element.role

        # 1) 표준 ARIA role + name
        if role in _ARIA_ROLES:
            try:
                loc = page.get_by_role(role, name=name, exact=False).first
                if await loc.count() > 0:
                    return loc
            except Exception:  # noqa: BLE001
                pass

        # 2) 텍스트 일치 (커스텀 컴포넌트 대응, label 태그 제외)
        try:
            loc = page.get_by_text(name, exact=False).first
            if await loc.count() > 0:
                # label 태그가 선택되면 건너뜀 (fill 시도 시 실패하므로)
                tag = await loc.evaluate("el => el.tagName.toLowerCase()")
                if tag != "label":
                    return loc
        except Exception:  # noqa: BLE001
            pass

        # 3) editable 요소 — placeholder / 첫 번째 텍스트 입력창
        if element.editable:
            short = name[:20].strip()
            selectors = []
            name_lower = name.lower()
            if "비밀번호" in name or "password" in name_lower:
                selectors.extend([
                    'input[type="password"]:visible',
                    'input[name*="password" i]:visible',
                    'input[id*="password" i]:visible',
                ])
            else:
                selectors.extend([
                    f'input[placeholder*="{short}"]',
                    'input[type="text"]:visible',
                    'input[name*="user" i]:visible',
                    'input[id*="user" i]:visible',
                    'input[name*="id" i]:visible',
                    'input[id*="id" i]:visible',
                ])
            selectors.append(
                'input:not([type="hidden"]):not([type="submit"]):not([type="button"]):visible'
            )
            for sel in selectors:
                try:
                    loc = page.locator(sel).first
                    if await loc.count() > 0:
                        return loc
                except Exception:  # noqa: BLE001
                    pass

        raise ActionExecutionError(f"요소를 찾을 수 없음: '{name}' (role={role})")

    @staticmethod
    async def _perform_action(locator, step: ActionStep) -> None:
        if step.action == ActionType.CLICK:
            # 비활성화 여부 사전 확인 (타임아웃 5초 낭비 방지)
            try:
                if await locator.is_disabled(timeout=1000):
                    # force 클릭 시도 (일부 SPA는 aria-disabled도 동작)
                    await locator.click(timeout=3000, force=True)
                    return
            except Exception:  # noqa: BLE001
                pass
            try:
                await locator.click(timeout=5000)
            except Exception as exc:
                err = str(exc)
                if "outside of the viewport" in err:
                    await locator.scroll_into_view_if_needed(timeout=3000)
                    try:
                        await locator.click(timeout=5000)
                    except Exception:  # noqa: BLE001
                        await locator.click(timeout=5000, force=True)
                elif "intercepts pointer events" in err:
                    await locator.click(timeout=5000, force=True)
                else:
                    raise
        elif step.action == ActionType.FILL:
            await locator.fill(step.value or "", timeout=5000)
        elif step.action == ActionType.SELECT_OPTION:
            await locator.select_option(step.value or "", timeout=5000)
        elif step.action == ActionType.SET_FILES:
            await locator.set_input_files(step.value or "", timeout=5000)
        elif step.action == ActionType.CHECK:
            try:
                await locator.check(timeout=5000)
            except Exception as exc:
                if "Not a checkbox" in str(exc):
                    # checkbox가 아닌 커스텀 토글 버튼 → click으로 대체
                    await locator.click(timeout=5000)
                else:
                    raise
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
