"""
관리자 계정(Orgmngsuper)으로 사이트 전체 메뉴 탐색
"""
import asyncio
import json
from pathlib import Path

from autoqa.modules.mcp_browser import async_mcp_browser
from autoqa.modules.page_snapshot import wait_for_page_ready

TARGET_URL = "https://udb.unpl.co.kr/"
USERNAME = "Orgmngsuper"
PASSWORD = "unpl7471!"

LOG_FILE = Path("outputs/explore_admin_log.txt")
RESULT_FILE = Path("outputs/site_explore_admin.json")


def log(msg):
    print(msg, flush=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(msg + "\n")


async def main():
    LOG_FILE.write_text("", encoding="utf-8")

    async with async_mcp_browser() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            viewport={"width": 1600, "height": 1000},
            locale="ko-KR",
        )
        page = await context.new_page()

        try:
            # 1. 사이트 접속
            log("[1] 사이트 접속...")
            await page.goto(TARGET_URL, wait_until="networkidle", timeout=60000)
            await wait_for_page_ready(page)
            log(f"  현재 URL: {page.url}")

            # 2. 로그인
            log("[2] 로그인 시도...")
            id_input = page.locator('input[type="text"]').first
            pw_input = page.locator('input[type="password"]').first

            if await id_input.count() > 0 and await pw_input.count() > 0:
                await id_input.fill(USERNAME)
                await pw_input.fill(PASSWORD)
                await wait_for_page_ready(page)

                # 로그인 버튼 클릭
                login_btn = page.locator('button:has-text("로그인")').first
                if await login_btn.count() > 0:
                    await login_btn.click()
                else:
                    await pw_input.press("Enter")

                await wait_for_page_ready(page)
                log(f"  로그인 후 URL: {page.url}")

                # 로그인 실패 확인
                body = await page.evaluate("() => document.body.innerText.slice(0, 300)")
                if "아이디" in body and "비밀번호" in body and "로그인" in body:
                    log("  로그인 실패 - 로그인 화면에 머물러 있음")
                    log(f"  페이지 내용: {body[:200]}")
                else:
                    log("  로그인 성공")
            else:
                log("  로그인 폼을 찾지 못함")
                # 이미 로그인되어 있는지 확인
                body = await page.evaluate("() => document.body.innerText.slice(0, 300)")
                log(f"  페이지 내용: {body[:200]}")

            # 3. 전체메뉴 열기
            log("[3] 전체메뉴 열기...")
            menu_btn = page.locator('.i-menu, a[aria-label="전체메뉴"], .ico-menu').first
            if await menu_btn.count() > 0:
                await menu_btn.click()
                await wait_for_page_ready(page)
                log("  전체메뉴 열림")

            # 4. 메뉴 구조 수집
            log("[4] 메뉴 구조 수집...")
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

            # 5. 사이드바 메뉴 수집
            log("[5] 사이드바 메뉴 수집...")
            sidebar_menu = await page.evaluate("""
                () => {
                    const results = [];
                    document.querySelectorAll('.sidebar a, .lnb a, .snb a, .sub-menu a').forEach(el => {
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

            # 6. 모든 링크 수집
            log("[6] 모든 링크 수집...")
            links = await page.evaluate("""
                () => {
                    const results = [];
                    document.querySelectorAll('a').forEach(a => {
                        const text = a.textContent.trim().replace(/\\s+/g, ' ');
                        const href = a.href || '';
                        if (text && href && !href.startsWith('javascript')) {
                            results.push({ text: text.slice(0, 100), href: href });
                        }
                    });
                    return results;
                }
            """)
            log(f"  링크 {len(links)}개 발견")

            # 7. 스크린샷
            await page.screenshot(path="outputs/screenshots/menu_admin.png", full_page=True)
            log("  스크린샷 저장: outputs/screenshots/menu_admin.png")

            # 8. 결과 저장
            result = {
                "url": page.url,
                "menu": unique_menu,
                "sidebar_menu": sidebar_menu,
                "links": links,
            }
            RESULT_FILE.write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            log(f"[완료] 결과 저장: {RESULT_FILE}")

        except Exception as e:
            log(f"오류 발생: {e}")
            import traceback
            log(traceback.format_exc())

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())