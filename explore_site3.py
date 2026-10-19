"""
사이트 전체 메뉴 탐색 스크립트 v3
- 로그를 파일에 직접 기록
- 각 계정별 try/except 처리
"""
import asyncio
import json
import sys
from pathlib import Path

from autoqa.modules.mcp_browser import async_mcp_browser
from autoqa.modules.page_snapshot import wait_for_page_ready

TARGET_URL = "https://udb.unpl.co.kr/"

ACCOUNTS = [
    {"username": "ttatest2", "password": "unpl7471!"},
    {"username": "Orgmngsuper", "password": "unpl7471!"},
]

LOG_FILE = Path("outputs/explore3_log.txt")
RESULT_FILE = Path("outputs/site_explore3.json")


def log(msg):
    print(msg, flush=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(msg + "\n")


async def try_login(page, username, password):
    """로그인 시도"""
    log(f"\n=== 로그인 시도: {username} ===")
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
            log(f"  아이디 필드: {sel}")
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
            log(f"  비밀번호 필드: {sel}")
            break

    if not id_input or not pw_input:
        log("  로그인 폼을 찾지 못함")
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
            log(f"  로그인 버튼: {sel}")
            await loc.click()
            clicked = True
            break
    if not clicked:
        log("  로그인 버튼 없음 - Enter 키로 시도")
        await pw_input.press("Enter")

    await wait_for_page_ready(page)
    log(f"  로그인 후 URL: {page.url}")
    return True


async def collect_menu(page):
    """전체메뉴 클릭 후 메뉴 구조 수집"""
    log("  [전체메뉴] 버튼 클릭 시도...")
    menu_btn = page.locator('.i-menu, a[aria-label="전체메뉴"], .ico-menu').first
    if await menu_btn.count() > 0:
        await menu_btn.click()
        await wait_for_page_ready(page)
        log("  전체메뉴 열림")
    else:
        log("  전체메뉴 버튼 없음")

    # 메뉴 구조 수집
    menu_data = await page.evaluate("""
        () => {
            const results = [];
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

    log(f"  메뉴 {len(unique_menu)}개 발견:")
    for item in unique_menu:
        indent = "  " * item['depth']
        log(f"    {indent}[d{item['depth']}] {item['text']} -> {item['href']}")

    return unique_menu


async def main():
    # 로그 파일 초기화
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOG_FILE.write_text("", encoding="utf-8")

    async with async_mcp_browser() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            viewport={"width": 1600, "height": 1000},
            locale="ko-KR",
        )
        page = await context.new_page()

        all_results = {}

        for account in ACCOUNTS:
            try:
                success = await try_login(page, account["username"], account["password"])
                if not success:
                    continue

                # 페이지 상태 확인
                body_text = await page.evaluate("() => document.body.innerText.slice(0, 500)")
                log(f"  페이지 내용: {body_text[:200].replace(chr(10), ' | ')}")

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
                log(f"  사이드바 메뉴 {len(sidebar_menu)}개:")
                for item in sidebar_menu:
                    log(f"    {item['text']} -> {item['href']}")

                # 스크린샷
                shot_path = f"outputs/screenshots/menu_{account['username']}.png"
                await page.screenshot(path=shot_path, full_page=True)
                log(f"  스크린샷 저장: {shot_path}")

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
                        log("  로그아웃 완료")
                except Exception as e:
                    log(f"  로그아웃 실패: {e}")

            except Exception as e:
                log(f"  오류 발생: {e}")
                import traceback
                log(traceback.format_exc())

        # 결과 저장
        RESULT_FILE.write_text(
            json.dumps(all_results, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        log(f"\n[완료] 탐색 결과 저장: {RESULT_FILE}")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())