"""
사이트 전체 메뉴 탐색 스크립트 v2
- 전체메뉴 버튼 클릭 후 메뉴 구조 파악
- 여러 계정으로 시도
"""
import asyncio
import json
from pathlib import Path

from autoqa.modules.mcp_browser import async_mcp_browser
from autoqa.modules.page_snapshot import wait_for_page_ready

TARGET_URL = "https://udb.unpl.co.kr/"

ACCOUNTS = [
    {"username": "ttatest2", "password": "unpl7471!"},
    {"username": "Orgmngsuper", "password": "unpl7471!"},
]


async def try_login(page, username, password):
    """로그인 시도"""
    print(f"\n=== 로그인 시도: {username} ===")
    await page.goto(TARGET_URL, wait_until="networkidle", timeout=60000)
    await wait_for_page_ready(page)

    # 아이디/비밀번호 필드 찾기
    id_input = None
    for sel in [
        'input[type="text"]',
        'input[name*="id" i]',
        'input[name*="user" i]',
        'input[placeholder*="아이디" i]',
        'input[placeholder*="ID" i]',
    ]:
        loc = page.locator(sel).first
        if await loc.count() > 0:
            id_input = loc
            break

    pw_input = None
    for sel in [
        'input[type="password"]',
        'input[name*="pass" i]',
        'input[placeholder*="비밀번호" i]',
        'input[placeholder*="PW" i]',
    ]:
        loc = page.locator(sel).first
        if await loc.count() > 0:
            pw_input = loc
            break

    if not id_input or not pw_input:
        print("  로그인 폼을 찾지 못함")
        return False

    await id_input.fill(username)
    await pw_input.fill(password)
    await wait_for_page_ready(page)

    clicked = False
    for sel in [
        'button:has-text("로그인")',
        'button:has-text("Login")',
        'input[type="submit"]',
        'button[type="submit"]',
        'a:has-text("로그인")',
    ]:
        loc = page.locator(sel).first
        if await loc.count() > 0:
            await loc.click()
            clicked = True
            break
    if not clicked:
        await pw_input.press("Enter")

    await wait_for_page_ready(page)
    print("  로그인 후 URL:", page.url)
    return True


async def collect_menu(page):
    """전체메뉴 클릭 후 메뉴 구조 수집"""
    print("  [전체메뉴] 버튼 클릭 시도...")
    # 전체메뉴 버튼 찾기
    menu_btn = page.locator('.i-menu, a[aria-label="전체메뉴"], .ico-menu').first
    if await menu_btn.count() > 0:
        await menu_btn.click()
        await wait_for_page_ready(page)
        print("  전체메뉴 열림")

    # 메뉴 구조 수집
    menu_data = await page.evaluate("""
        () => {
            const results = [];
            // depth1, depth2, depth3 메뉴 수집
            document.querySelectorAll('.total-menu a.depth1, .total-menu a.depth2, .total-menu a.depth3, .fix-menu a, .scroll-menu a').forEach(el => {
                const text = el.textContent.trim().replace(/\\s+/g, ' ');
                const href = el.href || '';
                const cls = el.className || '';
                if (text) {
                    results.push({
                        depth: cls.includes('depth1') ? 1 : cls.includes('depth2') ? 2 : cls.includes('depth3') ? 3 : 0,
                        text: text,
                        href: href,
                        class: cls
                    });
                }
            });
            return results;
        }
    """)

    # 중복 제거
    seen = set()
    unique_menu = []
    for item in menu_data:
        key = (item['depth'], item['text'], item['href'])
        if key not in seen:
            seen.add(key)
            unique_menu.append(item)

    print(f"  메뉴 {len(unique_menu)}개 발견:")
    for item in unique_menu:
        indent = "  " * item['depth']
        print(f"    {indent}[d{item['depth']}] {item['text']} -> {item['href']}")

    return unique_menu


async def main():
    async with async_mcp_browser() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            viewport={"width": 1600, "height": 1000},
            locale="ko-KR",
        )
        page = await context.new_page()

        all_results = {}

        for account in ACCOUNTS:
            success = await try_login(page, account["username"], account["password"])
            if not success:
                continue

            # 페이지 상태 확인
            body_text = await page.evaluate("() => document.body.innerText.slice(0, 500)")
            print("  페이지 내용:", body_text[:200].replace("\\n", " | "))

            # 전체메뉴 클릭 및 수집
            menu = await collect_menu(page)

            # 사이드바 메뉴도 수집
            sidebar_menu = await page.evaluate("""
                () => {
                    const results = [];
                    document.querySelectorAll('.sidebar a, .lnb a, .snb a').forEach(el => {
                        const text = el.textContent.trim().replace(/\\s+/g, ' ');
                        const href = el.href || '';
                        if (text) results.push({ text: text, href: href });
                    });
                    return results;
                }
            """)
            print(f"  사이드바 메뉴 {len(sidebar_menu)}개:")
            for item in sidebar_menu:
                print(f"    {item['text']} -> {item['href']}")

            # 스크린샷
            await page.screenshot(path=f"outputs/screenshots/menu_{account['username']}.png", full_page=True)

            all_results[account["username"]] = {
                "url": page.url,
                "menu": menu,
                "sidebar_menu": sidebar_menu,
            }

            # 로그아웃
            try:
                logout_btn = page.locator('a:has-text("로그아웃")').first
                if await logout_btn.count() > 0:
                    await page.accept_next_dialog()
                    await logout_btn.click()
                    await wait_for_page_ready(page)
            except Exception:
                pass

        # 결과 저장
        Path("outputs/site_explore2.json").write_text(
            json.dumps(all_results, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("\n[완료] 탐색 결과 저장: outputs/site_explore2.json")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())