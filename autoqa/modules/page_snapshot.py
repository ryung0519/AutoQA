"""
Playwright 페이지 -> PageSnapshot 추출 헬퍼

Claude/GPT/Gemini 등 어떤 AI를 쓰든 "현재 페이지에 뭐가 있는지"를 동일한 형태로
전달해야 하므로, 이 변환 로직을 한 곳에 모아둔다.

핵심 아이디어: 사이트마다 CSS 셀렉터/DOM 구조는 다 다르지만, 접근성 트리
(accessibility tree)의 role/name은 "버튼처럼 보이는 것", "입력창처럼 보이는 것"을
비교적 일관되게 표현하므로, 이를 기준으로 AI가 요소를 식별하게 한다.
"""

from __future__ import annotations

import asyncio

from playwright.async_api import Page

from autoqa.core.models import PageElement
from autoqa.utils.ai_client import PageSnapshot

# 상호작용 가능하다고 간주할 role 목록
INTERACTIVE_ROLES = {
    "button",
    "link",
    "textbox",
    "checkbox",
    "radio",
    "combobox",
    "menuitem",
    "tab",
    "switch",
    "searchbox",
}

EDITABLE_ROLES = {"textbox", "searchbox", "combobox"}

MAX_ELEMENTS = 100         # 프롬프트 길이를 위해 상한을 둔다
MAX_VISIBLE_TEXT_CHARS = 5000

# SPA(React/Vue 등)는 page.goto()의 'load' 이벤트가 끝난 뒤에도 자바스크립트가
# 화면을 추가로 그리는 시간이 필요하다. 이 시간을 기다리지 않으면 로그인 폼 등이
# 아직 그려지기 전의 빈 화면을 스냅샷으로 캡처해버려, AI가 요소를 전혀 인식하지
# 못하고 모든 TC가 BLOCKED 처리되는 문제가 생긴다.
SPA_RENDER_WAIT_SECONDS = 1.5


async def wait_for_page_ready(page: Page) -> None:
    """
    네트워크 요청이 잠잠해질 때까지 기다린 뒤, SPA 렌더링 시간을 추가로 확보한다.
    page.goto() 직후 또는 클릭/입력 등 화면 전환이 일어난 직후에 호출한다.
    """
    try:
        await page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:  # noqa: BLE001
        # 사이트가 계속 백그라운드 요청을 보내는 등 networkidle에 끝내 도달하지 못해도
        # 치명적 오류로 보지 않고, 고정 대기만으로 최대한 화면이 그려지길 기다린다.
        pass
    await asyncio.sleep(SPA_RENDER_WAIT_SECONDS)


async def capture_snapshot(page: Page) -> PageSnapshot:
    """현재 page 상태를 PageSnapshot으로 변환한다 (접근성 트리 기반)"""
    await wait_for_page_ready(page)

    url = page.url
    try:
        title = await page.title()
    except Exception:  # noqa: BLE001
        title = ""

    elements = await _extract_interactive_elements(page)

    try:
        visible_text = await page.inner_text("body")
    except Exception:  # noqa: BLE001
        visible_text = ""

    # 네비게이션 구조를 본문 앞에 붙여 GPT가 메뉴 구조를 우선 파악하도록 함
    nav_text = await _extract_nav_structure(page)
    if nav_text:
        visible_text = f"[네비게이션 메뉴]\n{nav_text}\n\n[페이지 본문]\n{visible_text}"

    visible_text = visible_text[:MAX_VISIBLE_TEXT_CHARS]

    links = await _extract_internal_links(page)

    return PageSnapshot(url=url, title=title, visible_text=visible_text, elements=elements, links=links)


async def _extract_interactive_elements(page: Page) -> list[PageElement]:
    """
    Playwright의 accessibility.snapshot()을 순회하며 상호작용 가능한 요소만 모은다.
    접근성 트리 결과가 빈약하면 JS 직접 추출로 폴백한다.
    """
    try:
        tree = await page.accessibility.snapshot(interesting_only=True)
    except Exception:  # noqa: BLE001
        tree = None

    elements: list[PageElement] = []

    if tree is not None:
        def visit(node: dict) -> None:
            if len(elements) >= MAX_ELEMENTS:
                return
            role = (node.get("role") or "").lower()
            name = node.get("name") or ""
            if role in INTERACTIVE_ROLES and name.strip():
                elements.append(
                    PageElement(
                        index=len(elements),
                        role=role,
                        name=name.strip(),
                        editable=role in EDITABLE_ROLES,
                    )
                )
            for child in node.get("children", []) or []:
                visit(child)

        visit(tree)

    # 접근성 트리에 표준 요소가 충분히 잡혀도, div/span 기반 커스텀 버튼은 누락될 수 있다.
    # 예전에는 요소가 5개 미만일 때만 JS 폴백을 실행해서 규모가 큰 실제 화면일수록
    # 오히려 커스텀 메뉴가 스냅샷에서 빠지고 BLOCKED가 대량 발생했다.
    js_elements = await _extract_elements_via_js(page)
    existing = {(el.role, el.name.casefold()) for el in elements}
    existing_names = {el.name.casefold() for el in elements}
    for el in js_elements:
        key = (el.role, el.name.casefold())
        # 접근성 트리의 role(button 등)와 DOM tag(div 등)가 달라도 같은 이름이면
        # 동일 요소로 본다. 단, 같은 이름의 입력 필드와 버튼은 둘 다 보존한다.
        duplicate_name = el.name.casefold() in existing_names
        if key in existing or (duplicate_name and not el.editable):
            continue
        if len(elements) >= MAX_ELEMENTS:
            break
        el.index = len(elements)
        elements.append(el)
        existing.add(key)
        existing_names.add(el.name.casefold())

    return elements


async def _extract_elements_via_js(page: Page) -> list[PageElement]:
    """ARIA 레이블이 없는 커스텀 컴포넌트도 포착하는 JS 기반 요소 추출."""
    try:
        raw: list[dict] = await page.evaluate("""() => {
            const results = [];
            const seen = new Set();
            // 우선순위 순으로 셀렉터를 시도
            const selectors = [
                'button', 'a[href]',
                '[role="button"]', '[role="link"]', '[role="menuitem"]', '[role="tab"]',
                'input', 'select', 'textarea',
                '[onclick]',
                'li[class*="menu"]', 'li[class*="nav"]', 'li[class*="item"]',
                'span[class*="btn"]', 'div[class*="btn"]',
                'span[class*="menu"]', 'div[class*="menu"]',
                'td[class*="menu"]', 'td[class*="item"]',
            ];
            for (const sel of selectors) {
                if (results.length >= 80) break;
                for (const el of document.querySelectorAll(sel)) {
                    if (results.length >= 80) break;
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0) continue;
                    const text = (
                        el.getAttribute('aria-label') ||
                        el.textContent ||
                        el.value ||
                        el.placeholder ||
                        el.title || ''
                    ).trim().replace(/\\s+/g, ' ').slice(0, 80);
                    if (!text || seen.has(text)) continue;
                    seen.add(text);
                    const tag = el.tagName.toLowerCase();
                    const type = (el.getAttribute('type') || '').toLowerCase();
                    const editable = (tag === 'input' && !['button','submit','reset','checkbox','radio','file'].includes(type))
                                  || tag === 'textarea' || tag === 'select';
                    results.push({role: tag, name: text, editable: editable});
                }
            }
            return results;
        }""")
    except Exception:  # noqa: BLE001
        return []

    elements: list[PageElement] = []
    for i, item in enumerate(raw or []):
        elements.append(PageElement(
            index=i,
            role=item.get("role", "button"),
            name=item["name"],
            editable=bool(item.get("editable", False)),
        ))
    return elements


async def _extract_nav_structure(page: Page) -> str:
    """
    페이지의 모든 인터랙티브 요소 텍스트 + 섹션 제목을 추출한다.
    특정 CSS 클래스에 의존하지 않으므로 좌/우 어느 위치의 메뉴도 캡처한다.
    """
    try:
        items: list[dict] = await page.evaluate("""() => {
            const interactiveTags = 'a, button, [role="menuitem"], [role="tab"], [role="link"]';
            const headingTags = 'h1, h2, h3, [class*="title"], [class*="header"], [class*="section"]';
            const interactives = Array.from(document.querySelectorAll(interactiveTags))
                .filter(e => {
                    const r = e.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                })
                .map(e => ({
                    text: (e.innerText || e.textContent || e.getAttribute('aria-label') || '').trim(),
                    x: Math.round(e.getBoundingClientRect().x),
                    y: Math.round(e.getBoundingClientRect().y),
                    kind: 'nav',
                }))
                .filter(e => e.text.length > 0 && e.text.length <= 40);
            const headings = Array.from(document.querySelectorAll(headingTags))
                .filter(e => {
                    const r = e.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                })
                .map(e => ({
                    text: (e.innerText || e.textContent || '').trim().split('\\n')[0],
                    x: Math.round(e.getBoundingClientRect().x),
                    y: Math.round(e.getBoundingClientRect().y),
                    kind: 'heading',
                }))
                .filter(e => e.text.length > 0 && e.text.length <= 50);
            return [...interactives, ...headings];
        }""")
    except Exception:  # noqa: BLE001
        return ""

    if not items:
        return ""

    lines: list[str] = []
    seen: set[str] = set()
    for item in sorted(items, key=lambda e: (e.get("y", 0), e.get("x", 0))):
        text = item.get("text", "").strip()
        if not text or text in seen:
            continue
        # 섹션 제목(heading)은 클릭 불가 요소이므로 제외 — AI가 잘못 클릭 시도하는 것을 방지
        if item.get("kind") == "heading":
            continue
        seen.add(text)
        x = item.get("x", 0)
        position = "우측" if x > 800 else ("좌측" if x < 300 else "중앙")
        lines.append(f"[{position} x={x}] {text}")

    return "\n".join(lines[:100])  # 최대 100개 항목


async def _extract_internal_links(page: Page) -> list[str]:
    """같은 origin으로 보이는 링크 href 목록을 수집한다 (1단계 크롤링에 사용)"""
    try:
        hrefs = await page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
    except Exception:  # noqa: BLE001
        hrefs = []

    seen: set[str] = set()
    result: list[str] = []
    for href in hrefs:
        if href and href not in seen:
            seen.add(href)
            result.append(href)
    return result
