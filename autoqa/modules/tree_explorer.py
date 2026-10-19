"""
1단계: 메뉴 트리 탐색 및 기능 리스트 추출
★ 인터셉트 게이트웨이: 기능 리스트 생성 후 일시정지, 인간이 수정/확인해야 다음 단계 진입

기획서 원문 규칙:
    - 시스템은 곧바로 테스트를 진행하지 않고 화면을 멈춘 뒤 기능 리스트를 먼저 보여준다.
    - 사용자가 불필요한 기능을 삭제하거나, 잘못 분류된 명칭을 수정하고
      [확인/다음]을 눌러야 다음 단계로 진입한다.
"""

from __future__ import annotations

import hashlib
import asyncio
import re
from typing import Callable, Optional
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from autoqa.modules.mcp_browser import Page, async_mcp_browser

from autoqa.core.models import FeatureNode, FeatureTree, SessionContext
from autoqa.config_loader import ExplorationStart
from autoqa.storage.exploration_start_store import save_first_action
from autoqa.modules.page_snapshot import capture_snapshot, wait_for_page_ready
from autoqa.modules.screenshot_store import StateScreenshotStore, maximize_page_window
from autoqa.utils.ai_client import AIClient, PageSnapshot
from autoqa.utils.logger import get_logger

logger = get_logger(__name__)

# 크롤링 시 방문할 최대 페이지 수 / 깊이 (프롬프트 길이와 실행 시간을 제어하기 위한 안전장치)
MAX_PAGES_TO_VISIT = 350
MAX_CRAWL_DEPTH = 6
# 로그인 후 SPA 네비게이션 탐색 시 클릭할 최대 메뉴 항목 수
MAX_SPA_NAV_CLICKS = 500

PAGE_TEMPLATE_CONFIRM_SAMPLES = 3

_PAGING_AND_TRACKING_PARAMS = {
    "page", "pageno", "pageindex", "pagesize", "offset", "limit",
    "start", "rows", "ref", "referer", "fbclid", "gclid",
}
_SEMANTIC_PARAM_HINTS = (
    "menu", "tab", "mode", "type", "view", "section", "action", "step",
    "category", "kind", "screen",
)


def normalize_crawl_url(url: str) -> str:
    """fragment와 범용 페이징/추적 파라미터를 제거한다."""
    parsed = urlparse(url)
    query: list[tuple[str, str]] = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        lowered = key.casefold()
        if lowered.startswith("utm_") or lowered in _PAGING_AND_TRACKING_PARAMS:
            continue
        query.append((key, value))
    query.sort(key=lambda item: (item[0].casefold(), item[1]))
    return urlunparse((
        parsed.scheme.casefold(), parsed.netloc.casefold(), parsed.path or "/",
        "", urlencode(query), "",
    ))


def url_template_key(url: str) -> str:
    """반복 레코드 URL을 묶되 화면 전환 가능성이 큰 파라미터 값은 보존한다."""
    parsed = urlparse(normalize_crawl_url(url))
    shaped: list[tuple[str, str]] = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        lowered = key.casefold()
        keep_value = any(hint in lowered for hint in _SEMANTIC_PARAM_HINTS)
        shaped.append((lowered, value if keep_value else "{value}"))
    shaped.sort()
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", urlencode(shaped), ""))


def page_structure_fingerprint(snapshot: PageSnapshot) -> str:
    """데이터 값보다 제목과 상호작용 요소 구조를 중심으로 페이지 지문을 만든다."""
    def stable_name(value: str) -> str:
        value = value.casefold().strip()
        value = re.sub(r"\b\d+\b", "{n}", value)
        value = re.sub(
            r"\b[0-9a-f]{8}-[0-9a-f-]{27,}\b", "{uuid}", value,
            flags=re.IGNORECASE,
        )
        return re.sub(r"\s+", " ", value)[:120]

    parts = [f"title:{stable_name(snapshot.title)}"]
    parts.extend(
        f"{element.role.casefold()}:{stable_name(element.name)}:{int(element.editable)}"
        for element in snapshot.elements
    )
    if not snapshot.elements:
        parts.append(f"text:{stable_name(snapshot.visible_text[:500])}")
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


class HumanReviewRequiredError(Exception):
    """기능 리스트가 아직 인간 검수를 통과하지 못한 상태에서 다음 단계 진입을 시도할 때 발생"""


class TreeExplorer:
    """
    1단계 모듈: 실제 사이트를 BFS로 크롤링해 페이지 스냅샷을 모으고,
    AI(classify_site_structure)에게 분류를 요청해 기능 트리를 만든다.
    이후 인간 검수 게이트를 통과시키는 책임도 함께 진다.
    """

    def __init__(
        self,
        ai_client: AIClient,
        headless: bool = True,
        session: Optional[SessionContext] = None,
        exploration_start: ExplorationStart | None = None,
    ) -> None:
        self._ai_client = ai_client
        self._exploration_start = exploration_start or ExplorationStart()
        self._headless = headless and self._exploration_start.mode != "manual"
        self._session = session  # 크롤링 전 자동 로그인에 사용할 계정
        self._state_screenshots = StateScreenshotStore(capture_desktop=not self._headless)

    async def explore(self, target_url: str) -> FeatureTree:
        """
        타겟 URL을 실제로 크롤링하여 페이지 스냅샷들을 수집한 뒤,
        AI에게 분류를 요청해 1차 기능 리스트 초안을 만든다 (아직 미검수 상태).
        """
        snapshots = await self._crawl_site(target_url)
        result = await self._ai_client.classify_site_structure(target_url, snapshots)
        return FeatureTree(target_url=target_url, root_nodes=result.nodes, is_reviewed_by_human=False)

    async def _crawl_site(self, target_url: str) -> list[PageSnapshot]:
        """
        target_url에서 시작해 같은 origin의 링크를 BFS로 따라가며
        최대 MAX_PAGES_TO_VISIT개 페이지의 스냅샷을 수집한다.
        계정 정보가 있으면 크롤링 전에 CSS 셀렉터로 직접 로그인한다.
        """
        origin = urlparse(target_url).netloc
        visited: set[str] = set()
        snapshots: list[PageSnapshot] = []
        template_fingerprints: dict[str, set[str]] = {}
        template_samples: dict[str, int] = {}
        collapsed_templates: set[str] = set()
        visited_pages = 0

        async with async_mcp_browser() as pw:
            browser = await pw.chromium.launch(
                headless=self._headless,
                args=["--start-maximized"] if not self._headless else None,
            )
            page = await browser.new_page(
                ignore_https_errors=True, no_viewport=not self._headless
            )
            if not self._headless:
                await maximize_page_window(page)
            try:
                has_credentials = bool(self._session and self._session.username)
                if has_credentials or self._exploration_start.mode != "none":
                    # 로그인 시도: 로그인 페이지 URL(target_url)은 방문 완료로 표시
                    visited.add(normalize_crawl_url(target_url))
                    if has_credentials:
                        logged_in = await self._login_direct(page, target_url)
                    else:
                        await page.goto(target_url, timeout=15000)
                        logged_in = True
                    if logged_in:
                        await self._apply_exploration_start(page, target_url)
                        logger.info("[탐색] 시작 화면: %s", page.url)
                        visited.add(normalize_crawl_url(page.url))
                        snapshot = await capture_snapshot(page)
                        snapshots.append(snapshot)
                        await self._state_screenshots.capture(page, snapshot)
                        template = url_template_key(page.url)
                        template_fingerprints[template] = {page_structure_fingerprint(snapshot)}
                        template_samples[template] = 1

                        # SPA 네비게이션 탐색: href 없이 JS로 화면 전환하는 메뉴 항목 클릭
                        spa_snapshots = await self._explore_spa_nav(page, origin, visited)
                        snapshots.extend(spa_snapshots)

                        # 대시보드 href 링크를 BFS 큐 초기값으로 사용
                        queue: list[tuple[str, int]] = []
                        for link in snapshot.links:
                            absolute = urljoin(page.url, link)
                            normalized = normalize_crawl_url(absolute)
                            if urlparse(normalized).netloc == origin and normalized not in visited:
                                queue.append((normalized, 1))
                    else:
                        if self._exploration_start.mode != "none":
                            raise RuntimeError("로그인 실패로 지정한 첫 동작을 실행하지 않았습니다.")
                        logger.warning("[탐색] 로그인 실패 → 비로그인 상태로 크롤링")
                        queue = [(target_url, 0)]
                        visited.discard(normalize_crawl_url(target_url))
                else:
                    queue = [(target_url, 0)]

                while queue and visited_pages < MAX_PAGES_TO_VISIT:
                    url, depth = queue.pop(0)
                    normalized_url = normalize_crawl_url(url)
                    template = url_template_key(normalized_url)
                    if normalized_url in visited or template in collapsed_templates:
                        continue
                    visited.add(normalized_url)
                    visited_pages += 1

                    try:
                        await page.goto(normalized_url, timeout=10000)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("페이지 방문 실패: %s (%s)", url, exc)
                        continue

                    snapshot = await capture_snapshot(page)
                    fingerprint = page_structure_fingerprint(snapshot)
                    fingerprints = template_fingerprints.setdefault(template, set())
                    is_new_structure = fingerprint not in fingerprints
                    fingerprints.add(fingerprint)
                    template_samples[template] = template_samples.get(template, 0) + 1

                    if is_new_structure:
                        snapshots.append(snapshot)
                        await self._state_screenshots.capture(page, snapshot)
                        logger.info(
                            "[탐색] 대표 페이지 수집 %d개 (방문 %d/%d): %s",
                            len(snapshots), visited_pages, MAX_PAGES_TO_VISIT, normalized_url,
                        )
                    else:
                        logger.info("[탐색] 동일 구조 페이지 제외: %s", normalized_url)

                    if (
                        template_samples[template] >= PAGE_TEMPLATE_CONFIRM_SAMPLES
                        and len(fingerprints) == 1
                    ):
                        collapsed_templates.add(template)
                        logger.info(
                            "[탐색] 반복 페이지 템플릿 확정 (%d개 확인): %s",
                            template_samples[template], template,
                        )

                    # 같은 구조의 레코드 페이지에서 다시 발견되는 상세 링크는 확장하지 않는다.
                    if is_new_structure and depth < MAX_CRAWL_DEPTH:
                        for link in snapshot.links:
                            normalized = normalize_crawl_url(urljoin(normalized_url, link))
                            if urlparse(normalized).netloc == origin and normalized not in visited:
                                queue.append((normalized, depth + 1))
            finally:
                await browser.close()

        return snapshots

    async def _apply_exploration_start(self, page: Page, target_url: str | None = None) -> None:
        """Run once after login and before the first classification snapshot."""
        start = self._exploration_start
        if start.mode == "none":
            return
        if start.mode == "manual":
            await page.start_first_click_recording()
            await page.bring_to_front()
            try:
                await asyncio.to_thread(
                    input,
                    "\n[첫 클릭 기록] 브라우저에서 원하는 메뉴/버튼을 한 번 클릭하세요.\n"
                    "이후 터미널에서 Enter를 누르면 클릭을 저장하고 탐색을 시작합니다: ",
                )
            finally:
                recorded = await page.finish_first_click_recording()
            if not recorded:
                raise RuntimeError("기록된 클릭이 없어 탐색을 중단했습니다. 메뉴/버튼을 클릭한 후 Enter를 누르세요.")
            start = ExplorationStart("click", recorded["target"], recorded["selector"])
            self._exploration_start = start
        else:
            logger.info("[첫 동작] '%s' 클릭", start.target)
            try:
                locator = page.locator(start.selector) if start.selector else page.action_locator(start.target)
                await locator.click(timeout=10000)
            except Exception as exc:
                raise RuntimeError(
                    f"첫 동작 실패: '{start.target}'을 클릭하지 못해 탐색을 중단했습니다. "
                    "이름을 확인하거나 --reset-first-action --manual-start로 다시 기록하세요."
                ) from exc
        await wait_for_page_ready(page)
        if target_url:
            save_first_action(target_url, start)
            logger.info("[첫 동작 저장] 다음 실행부터 '%s' 자동 클릭", start.target)

    async def _explore_spa_nav(
        self, page: Page, origin: str, visited: set[str]
    ) -> list[PageSnapshot]:
        """
        로그인 후 메인 페이지의 링크·메뉴·탭을 순회하며
        내용이 바뀌는 경우 스냅샷을 수집한다.

        일반 본문 버튼은 스냅샷으로 분류하며, 화면 발견을 위해 임의로 누르지 않는다.
        """
        home_url = page.url
        snapshots: list[PageSnapshot] = []

        # ── 1. 내비게이션 후보 수집 (일반 저장·제출 버튼 제외) ─────────
        try:
            raw_items: list[dict] = await page.evaluate("""(firstSelector) => {
                const tags = 'a[href], nav button:not([type="submit"]), [role="navigation"] button:not([type="submit"]), [role="menuitem"], [role="tab"], [role="link"]';
                return Array.from(document.querySelectorAll(tags))
                    .filter(e => {
                        const r = e.getBoundingClientRect();
                        return r.width > 0 && r.height > 0;
                    })
                    .map(e => ({
                        text: (e.innerText || e.textContent || e.getAttribute('aria-label') || e.title || '').trim(),
                        href: e.href || '',
                        tag: e.tagName,
                        isFirstAction: !!firstSelector && e.matches(firstSelector),
                        x: Math.round(e.getBoundingClientRect().x),
                        y: Math.round(e.getBoundingClientRect().y),
                    }))
                    .filter(e => e.text.length > 0 && e.text.length <= 30);
            }""", self._exploration_start.selector)
        except Exception:  # noqa: BLE001
            return []

        # 중복 텍스트 제거, 최대 MAX_SPA_NAV_CLICKS개
        seen_texts: set[str] = set()
        candidates: list[dict] = []
        for item in raw_items:
            text = item.get("text", "").strip()
            if item.get("isFirstAction"):
                continue
            if self._exploration_start.mode == "click" and text == self._exploration_start.target:
                continue
            if text.casefold() in {"로그아웃", "logout", "log out", "sign out"}:
                continue
            if text and text not in seen_texts:
                seen_texts.add(text)
                candidates.append(item)
            if len(candidates) >= MAX_SPA_NAV_CLICKS:
                break

        logger.info("[SPA탐색] 내비게이션 후보 %d개 발견", len(candidates))

        initial_snapshot = await capture_snapshot(page)
        visited_signatures: set[str] = {page_structure_fingerprint(initial_snapshot)}

        # ── 2. 각 항목 클릭 → 내용 변화 감지 → 스냅샷 수집 ────────────────
        for item in candidates:
            text = item["text"]
            href = item.get("href") or ""

            try:
                normalized_href = normalize_crawl_url(href) if href else ""
                if normalized_href and urlparse(normalized_href).netloc == origin and normalized_href not in visited:
                    # href가 있는 경우 goto로 이동
                    await page.goto(normalized_href, timeout=8000)
                    visited.add(normalized_href)
                else:
                    # SPA: 텍스트로 요소를 찾아 클릭
                    loc = page.action_locator(text)
                    await loc.click(timeout=3000)

                snapshot = await capture_snapshot(page)
                signature = page_structure_fingerprint(snapshot)
                if signature not in visited_signatures:
                    visited_signatures.add(signature)
                    snapshots.append(snapshot)
                    await self._state_screenshots.capture(page, snapshot)
                    logger.info(
                        "[SPA탐색] '%s' (x=%d,y=%d) 클릭 → 새 화면 수집 (%s)",
                        text, item.get("x", 0), item.get("y", 0), page.url,
                    )

            except Exception:  # noqa: BLE001
                pass

            # 홈으로 복귀
            try:
                if page.url != home_url:
                    await page.goto(home_url, timeout=8000)
                    await wait_for_page_ready(page)
            except Exception:  # noqa: BLE001
                pass

            if len(snapshots) >= MAX_SPA_NAV_CLICKS:
                break

        logger.info("[SPA탐색] 완료 — 추가 수집 스냅샷 %d개", len(snapshots))
        return snapshots

    async def _login_direct(self, page: Page, target_url: str) -> bool:
        """
        CSS 셀렉터로 직접 로그인 폼을 찾아 채운다. AI 없이 동작하므로 안정적이다.
        - 아이디 필드: type=email/text, name/id에 user·id·email 포함, placeholder 키워드
        - 비밀번호 필드: type=password (항상 명확)
        - 제출: type=submit 버튼, 텍스트에 로그인/Login 포함 버튼, Enter 키 폴백
        """
        username = self._session.username  # type: ignore[union-attr]
        password = self._session.password or ""

        try:
            await page.goto(target_url, timeout=15000)
            await wait_for_page_ready(page)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[탐색 로그인] 페이지 접속 실패: %s", exc)
            return False

        # 비밀번호 필드가 없으면 이미 인증된 상태
        pw_count = await page.locator('input[type="password"]').count()
        if pw_count == 0:
            logger.info("[탐색 로그인] 비밀번호 필드 없음 → 이미 로그인 상태")
            return True

        # ── 아이디/이메일 입력 ────────────────────────────────────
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
            'input[type="text"]',   # 최후 수단: 첫 번째 텍스트 필드
        ]
        id_locator = await page.first_visible_locator(id_selectors)
        if id_locator is None:
            logger.warning("[탐색 로그인] 아이디 필드를 찾지 못함")
            return False
        try:
            await id_locator.fill(username, timeout=3000)
        except Exception as exc:
            logger.warning("[탐색 로그인] 아이디 입력 실패: %s", exc)
            return False

        # ── 비밀번호 입력 ─────────────────────────────────────────
        pw_loc = page.locator('input[type="password"]').first
        try:
            await pw_loc.fill(password, timeout=3000)
            logger.info("[탐색 로그인] 비밀번호 입력 완료")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[탐색 로그인] 비밀번호 입력 실패: %s", exc)
            return False

        before_url = page.url

        # ── 로그인 버튼 클릭 ──────────────────────────────────────
        submit_selectors = [
            'button[type="submit"]',
            'input[type="submit"]',
            'button:has-text("로그인")',
            'button:has-text("Login")',
            'button:has-text("Sign in")',
            'a:has-text("로그인")',
        ]
        submit_locator = await page.first_visible_locator(submit_selectors)
        try:
            if submit_locator is not None:
                await submit_locator.click(timeout=3000)
            else:
                await pw_loc.press("Enter")
        except Exception as exc:
            logger.warning("[탐색 로그인] 로그인 제출 실패: %s", exc)
            return False

        await wait_for_page_ready(page)

        # ── 성공 판정 ─────────────────────────────────────────────
        after_url = page.url
        pw_remaining = await page.locator('input[type="password"]').count()

        if after_url != before_url:
            logger.info("[탐색 로그인] URL 변경으로 로그인 성공 판정: %s → %s", before_url, after_url)
            return True
        if pw_remaining == 0:
            logger.info("[탐색 로그인] 비밀번호 필드 사라짐으로 로그인 성공 판정")
            return True

        logger.warning("[탐색 로그인] 로그인 실패 (URL 그대로: %s, 비밀번호 필드 유지)", after_url)
        return False

    # ── ★ 인간 개입 포인트 ──────────────────────────────────────────

    def apply_human_edits(
        self,
        tree: FeatureTree,
        deletions: list[str] | None = None,
        renames: dict[str, str] | None = None,
    ) -> FeatureTree:
        """
        질문자의 수정 사항을 트리에 반영한다.
        deletions: 삭제할 FeatureNode.id 목록
        renames:   {FeatureNode.id: 새 이름} 매핑
        """
        deletions = deletions or []
        renames = renames or {}

        def visit(node: FeatureNode) -> None:
            if node.id in deletions:
                node.mark_deleted()
            if node.id in renames:
                node.rename(renames[node.id])
            for child in node.children:
                visit(child)

        for root in tree.root_nodes:
            visit(root)
        return tree

    def confirm_and_proceed(self, tree: FeatureTree) -> FeatureTree:
        """질문자가 [확인/다음] 버튼을 누른 시점에 호출 -> 검수 완료 플래그를 세운다"""
        tree.is_reviewed_by_human = True
        return tree

    def ensure_reviewed(self, tree: FeatureTree) -> None:
        """다음 단계(TC 생성) 진입 전 가드. 검수가 안 됐으면 진입을 막는다."""
        if not tree.is_reviewed_by_human:
            raise HumanReviewRequiredError(
                "기능 리스트가 인간 검수를 거치지 않았습니다. "
                "apply_human_edits() 후 confirm_and_proceed()를 호출해야 합니다."
            )


def render_feature_list_for_review(tree: FeatureTree) -> str:
    """
    질문자에게 보여줄 기능 리스트를 텍스트 트리 형태로 렌더링한다.
    실제 UI에서는 이 데이터를 받아 체크박스/인라인 편집 UI로 그릴 수 있다.
    """
    lines: list[str] = [f"[기능 리스트 초안] target_url={tree.target_url}"]

    def render(node: FeatureNode, indent: int) -> None:
        prefix = "  " * indent
        status = " (삭제됨)" if node.is_deleted else ""
        edited = f" [원래 이름: {node.original_name}]" if node.is_human_edited else ""
        lines.append(f"{prefix}- [{node.level.value}] {node.name} (id={node.id}){status}{edited}")
        for child in node.children:
            render(child, indent + 1)

    for root in tree.root_nodes:
        render(root, 1)
    return "\n".join(lines)


def render_feature_list_with_numbers(tree: FeatureTree) -> tuple[str, dict[int, FeatureNode]]:
    """
    질문자가 콘솔에서 숫자만 입력해 삭제/수정 대상을 고를 수 있도록,
    각 노드에 번호를 매겨 렌더링한다.
    반환값: (출력용 텍스트, {번호: FeatureNode}) - 번호->노드 매핑은 입력 처리에 사용한다.
    """
    lines: list[str] = [f"[기능 리스트 초안] target_url={tree.target_url}"]
    number_map: dict[int, FeatureNode] = {}
    counter = [0]

    def render(node: FeatureNode, indent: int) -> None:
        counter[0] += 1
        number = counter[0]
        number_map[number] = node

        prefix = "  " * indent
        status = " (삭제됨)" if node.is_deleted else ""
        edited = f" [원래 이름: {node.original_name}]" if node.is_human_edited else ""
        lines.append(f"{prefix}[{number}] ({node.level.value}) {node.name}{status}{edited}")
        for child in node.children:
            render(child, indent + 1)

    for root in tree.root_nodes:
        render(root, 1)
    return "\n".join(lines), number_map


# 콜백 타입: UI 레이어가 검수 결과를 비동기적으로 돌려줄 때 사용할 수 있는 시그니처
HumanReviewCallback = Callable[[FeatureTree], FeatureTree]
