"""
사이트 전체 메뉴 깊이 탐색
- 전체메뉴에서 각 depth1 메뉴를 클릭하여 하위 메뉴 펼치기
- 각 메뉴의 기능 수집
"""
import asyncio
import json
from pathlib import Path

from autoqa.modules.mcp_browser import async_mcp_browser
from autoqa.modules.page_snapshot import wait_for_page_ready

TARGET_URL = "https://udb.unpl.co.kr/"
USERNAME = "Orgmngsuper"
PASSWORD = "unpl7471!"

LOG_FILE = Path("outputs/explore_deep_log.txt")
RESULT_FILE = Path("outputs/site_explore_deep.json")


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
            # 1. 사이트 접속 및 로그인
            log("[1] 사이트 접속 및 로그인...")
            await page.goto(TARGET_URL, wait_until="networkidle", timeout=60000)
            await wait_for_page_ready(page)

            id_input = page.locator('input[type="text"]').first
            pw_input = page.locator('input[type="password"]').first
            if await id_input.count() > 0 and await pw_input.count() > 0:
                await id_input.fill(USERNAME)
                await pw_input.fill(PASSWORD)
                await wait_for_page_ready(page)
                login_btn = page.locator('button:has-text("로그인")').first
                if await login_btn.count() > 0:
                    await login_btn.click()
                else:
                    await pw_input.press("Enter")
                await wait_for_page_ready(page)
            log(f"  로그인 후 URL: {page.url}")

            # 2. 전체메뉴 열기
            log("[2] 전체메뉴 열기...")
            menu_btn = page.locator('.i-menu, a[aria-label="전체메뉴"], .ico-menu').first
            if await menu_btn.count() > 0:
                await menu_btn.click()
                await wait_for_page_ready(page)
                log("  전체메뉴 열림")

            # 3. depth1 메뉴 목록 가져오기
            log("[3] depth1 메뉴 목록...")
            depth1_menus = await page.evaluate("""
                () => {
                    const results = [];
                    document.querySelectorAll('.fix-menu a.depth1').forEach(el => {
                        results.push({
                            text: el.textContent.trim().replace(/\\s+/g, ' '),
                            href: el.href || '',
                            id: el.getAttribute('href') || ''
                        });
                    });
                    return results;
                }
            """)
            log(f"  depth1 메뉴 {len(depth1_menus)}개: {[m['text'] for m in depth1_menus]}")

            # 4. 각 depth1 메뉴 클릭하여 하위 메뉴 확인
            all_menu = []
            for d1 in depth1_menus:
                log(f"\n  [depth1] {d1['text']} 클릭...")
                try:
                    # 해당 depth1 메뉴 클릭
                    d1_el = page.locator(f'a.depth1[href="{d1["id"]}"]').first
                    if await d1_el.count() > 0:
                        await d1_el.click()
                        await wait_for_page_ready(page)

                    # 현재 표시된 메뉴 구조 수집
                    menu_items = await page.evaluate("""
                        () => {
                            const results = [];
                            // 현재 활성화된 메뉴 영역의 모든 링크 수집
                            document.querySelectorAll('.total-menu a.depth1, .total-menu a.depth2, .total-menu a.depth3, .total-menu a.depth4').forEach(el => {
                                const text = el.textContent.trim().replace(/\\s+/g, ' ');
                                const href = el.href || '';
                                const cls = el.className || '';
                                const isVisible = el.offsetParent !== null;
                                if (text && isVisible) {
                                    let depth = 0;
                                    if (cls.includes('depth1')) depth = 1;
                                    else if (cls.includes('depth2')) depth = 2;
                                    else if (cls.includes('depth3')) depth = 3;
                                    else if (cls.includes('depth4')) depth = 4;
                                    results.push({
                                        depth: depth,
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
                    for item in menu_items:
                        key = (item['depth'], item['text'], item['href'])
                        if key not in seen:
                            seen.add(key)
                            all_menu.append(item)
                            indent = "  " * item['depth']
                            log(f"    {indent}[d{item['depth']}] {item['text']} -> {item['href']}")

                except Exception as e:
                    log(f"  오류: {e}")

            # 5. 대시보드의 기능 요소 수집
            log("\n[5] 대시보드 기능 요소 수집...")
            # 전체메뉴 닫기
            try:
                close_btn = page.locator('.total-menu .i-close').first
                if await close_btn.count() > 0:
                    await close_btn.click()
                    await wait_for_page_ready(page)
            except Exception:
                pass

            # 대시보드의 버튼, 링크, 탭 등 수집
            dashboard_elements = await page.evaluate("""
                () => {
                    const results = [];
                    // 버튼, 링크, 탭, 셀렉트 등 수집
                    document.querySelectorAll('button, a, .tab, .btn, select, input[type="button"]').forEach(el => {
                        const text = el.textContent.trim().replace(/\\s+/g, ' ');
                        const href = el.href || '';
                        const tag = el.tagName;
                        if (text && text.length < 100) {
                            results.push({
                                tag: tag,
                                text: text,
                                href: href,
                                type: el.type || ''
                            });
                        }
                    });
                    return results;
                }
            """)

            # 중복 제거
            seen = set()
            unique_elements = []
            for item in dashboard_elements:
                key = (item['tag'], item['text'], item['href'])
                if key not in seen:
                    seen.add(key)
                    unique_elements.append(item)

            log(f"  대시보드 요소 {len(unique_elements)}개:")
            for item in unique_elements:
                log(f"    [{item['tag']}] {item['text']} -> {item['href']}")

            # 6. 스크린샷
            await page.screenshot(path="outputs/screenshots/dashboard_admin.png", full_page=True)
            log("  스크린샷 저장: outputs/screenshots/dashboard_admin.png")

            # 7. 결과 저장
            result = {
                "url": page.url,
                "menu": all_menu,
                "dashboard_elements": unique_elements,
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