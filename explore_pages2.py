"""
각 메뉴 페이지 방문하여 기능 요소 수집 (링크 클릭 방식)
- 로그인 후 전체메뉴에서 각 메뉴 링크를 클릭하여 페이지 이동
"""
import asyncio
import json
from pathlib import Path

from autoqa.modules.mcp_browser import async_mcp_browser
from autoqa.modules.page_snapshot import wait_for_page_ready

TARGET_URL = "https://udb.unpl.co.kr/"
USERNAME = "test1234"
PASSWORD = "test1234"

LOG_FILE = Path("outputs/explore_pages2_log.txt")
RESULT_FILE = Path("outputs/site_explore_pages2.json")


def log(msg):
    print(msg, flush=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(msg + "\n")


# 방문할 메뉴 목록 (depth2 메뉴명, depth3 메뉴명)
MENUS = [
    ("데이터 베이스 관리", "데이터베이스 시스템 관리"),
    ("데이터 베이스 관리", "데이터베이스 관리"),
    ("데이터 표준화 관리", "표준 도메인사전"),
    ("데이터 표준화 관리", "표준 단어사전"),
    ("데이터 표준화 관리", "표준 용어사전"),
    ("데이터 표준화 관리", "표준 코드관리"),
    ("데이터 표준화 제안관리", "표준 도메인사전 제안"),
    ("데이터 표준화 제안관리", "표준 단어사전 제안"),
    ("데이터 표준화 제안관리", "표준 용어사전 제안"),
    ("데이터 표준화 실행 설정", "스키마 수집/ERD관리"),
    ("데이터 표준화 실행 설정", "테이블 표준 설정"),
    ("데이터 표준화 실행 설정", "표준기반 테이블 설계"),
    ("표준화 결과/통계", "표준화 자가점검 결과"),
    ("표준화 결과/통계", "표준화 자가점검 통계"),
    ("점검 상세 보고서", "데이터베이스 정의서"),
    ("점검 상세 보고서", "표준 사전 정의서"),
    ("점검 상세 보고서", "코드 정의서"),
    ("점검 상세 보고서", "테이블 정의서"),
    ("점검 상세 보고서", "컬럼 정의서"),
    ("점검 상세 보고서", "표준화 점검 상세 보고서"),
    ("커뮤니티", "공지사항"),
    ("커뮤니티", "표준화 관련 자료실"),
    ("관리자관리", "관리자 권한관리"),
    ("관리자관리", "관리자 계정관리"),
    ("표준 관리", "표준 사전 일괄 업로드"),
    ("표준 관리", "코드 관리"),
]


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

            # 2. 각 메뉴 방문
            all_pages = []
            for depth2_name, depth3_name in MENUS:
                log(f"\n[방문] {depth2_name} > {depth3_name}")
                try:
                    # 전체메뉴 열기
                    menu_btn = page.locator('.i-menu, a[aria-label="전체메뉴"], .ico-menu').first
                    if await menu_btn.count() > 0:
                        await menu_btn.click()
                        await wait_for_page_ready(page)

                    # depth2 메뉴 클릭
                    d2_link = page.locator(f'a.depth2:has-text("{depth2_name}")').first
                    if await d2_link.count() > 0:
                        await d2_link.click()
                        await wait_for_page_ready(page)

                    # depth3 메뉴 클릭
                    d3_link = page.locator(f'a.depth3:has-text("{depth3_name}")').first
                    if await d3_link.count() > 0:
                        await d3_link.click()
                        await wait_for_page_ready(page)
                        log(f"  메뉴 클릭 성공")
                    else:
                        log(f"  depth3 메뉴를 찾지 못함: {depth3_name}")
                        # 전체메뉴 닫기
                        close_btn = page.locator('.total-menu .i-close').first
                        if await close_btn.count() > 0:
                            await close_btn.click()
                            await wait_for_page_ready(page)
                        continue
                except Exception as e:
                    log(f"  메뉴 클릭 오류: {e}")
                    continue

                # 페이지 제목
                title = await page.title()
                log(f"  페이지 제목: {title}")

                # 로그인 페이지로 리다이렉트되었는지 확인
                if "로그인" in title:
                    log("  로그인 페이지로 리다이렉트됨 - 세션 만료")
                    # 다시 로그인
                    id_input = page.locator('input[type="text"]').first
                    pw_input = page.locator('input[type="password"]').first
                    if await id_input.count() > 0 and await pw_input.count() > 0:
                        await id_input.fill(USERNAME)
                        await pw_input.fill(PASSWORD)
                        await wait_for_page_ready(page)
                        login_btn = page.locator('button:has-text("로그인")').first
                        if await login_btn.count() > 0:
                            await login_btn.click()
                        await wait_for_page_ready(page)
                        log("  재로그인 완료")
                        continue

                # 기능 요소 수집
                elements = await page.evaluate("""
                    () => {
                        const results = [];
                        const mainContent = document.querySelector('#maincontent, main, .content, .container');
                        const scope = mainContent || document;
                        
                        // 버튼
                        scope.querySelectorAll('button, input[type="button"], input[type="submit"], a.btn, .btn').forEach(el => {
                            const text = el.textContent.trim().replace(/\\s+/g, ' ');
                            const href = el.href || '';
                            if (text && text.length < 50) {
                                results.push({ type: 'button', text: text, href: href });
                            }
                        });
                        
                        // 탭
                        scope.querySelectorAll('.tab, .nav-tabs a, .tab-list a, [role="tab"]').forEach(el => {
                            const text = el.textContent.trim().replace(/\\s+/g, ' ');
                            if (text && text.length < 50) {
                                results.push({ type: 'tab', text: text, href: el.href || '' });
                            }
                        });
                        
                        // 셀렉트
                        scope.querySelectorAll('select').forEach(el => {
                            const text = el.textContent.trim().replace(/\\s+/g, ' ');
                            const name = el.name || el.id || '';
                            if (text && text.length < 100) {
                                results.push({ type: 'select', text: text, name: name });
                            }
                        });
                        
                        // 입력 필드
                        scope.querySelectorAll('input[type="text"], input[type="search"], input:not([type])').forEach(el => {
                            const placeholder = el.placeholder || '';
                            const name = el.name || el.id || '';
                            if (placeholder || name) {
                                results.push({ type: 'input', text: placeholder, name: name });
                            }
                        });
                        
                        // 체크박스/라디오 라벨
                        scope.querySelectorAll('label').forEach(el => {
                            const text = el.textContent.trim().replace(/\\s+/g, ' ');
                            if (text && text.length < 50) {
                                results.push({ type: 'label', text: text });
                            }
                        });
                        
                        // 테이블 헤더
                        scope.querySelectorAll('th').forEach(el => {
                            const text = el.textContent.trim().replace(/\\s+/g, ' ');
                            if (text && text.length < 50) {
                                results.push({ type: 'th', text: text });
                            }
                        });
                        
                        // 링크
                        scope.querySelectorAll('a').forEach(el => {
                            const text = el.textContent.trim().replace(/\\s+/g, ' ');
                            const href = el.href || '';
                            if (text && text.length < 80 && href && !href.startsWith('javascript')) {
                                results.push({ type: 'link', text: text, href: href });
                            }
                        });
                        
                        return results;
                    }
                """)

                # 중복 제거
                seen = set()
                unique_elements = []
                for item in elements:
                    key = (item['type'], item['text'], item.get('href', ''), item.get('name', ''))
                    if key not in seen:
                        seen.add(key)
                        unique_elements.append(item)

                log(f"  기능 요소 {len(unique_elements)}개:")
                for item in unique_elements[:40]:
                    extra = f" -> {item['href']}" if item.get('href') else ""
                    extra += f" (name={item['name']})" if item.get('name') else ""
                    log(f"    [{item['type']}] {item['text']}{extra}")

                # 스크린샷
                shot_name = f"{depth2_name}_{depth3_name}".replace("/", "_").replace(" ", "_")
                await page.screenshot(path=f"outputs/screenshots/pages/{shot_name}.png", full_page=True)

                all_pages.append({
                    "depth2": depth2_name,
                    "depth3": depth3_name,
                    "url": page.url,
                    "title": title,
                    "elements": unique_elements,
                })

            # 3. 결과 저장
            RESULT_FILE.write_text(
                json.dumps(all_pages, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            log(f"\n[완료] 결과 저장: {RESULT_FILE}")

        except Exception as e:
            log(f"오류 발생: {e}")
            import traceback
            log(traceback.format_exc())

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())