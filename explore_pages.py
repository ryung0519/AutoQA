"""
각 메뉴 페이지 방문하여 기능 요소 수집
"""
import asyncio
import json
from pathlib import Path

from autoqa.modules.mcp_browser import async_mcp_browser
from autoqa.modules.page_snapshot import wait_for_page_ready

TARGET_URL = "https://udb.unpl.co.kr/"
USERNAME = "Orgmngsuper"
PASSWORD = "unpl7471!"

LOG_FILE = Path("outputs/explore_pages_log.txt")
RESULT_FILE = Path("outputs/site_explore_pages.json")


def log(msg):
    print(msg, flush=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(msg + "\n")


# 방문할 페이지 목록 (메뉴명, URL)
PAGES = [
    ("메인 대시보드", "https://udb.unpl.co.kr/bos/main/main.do?menuSn=100371"),
    ("데이터베이스 시스템 관리", "https://udb.unpl.co.kr/bos/db/dbSysInfo/list.do?menuSn=100358"),
    ("데이터베이스 관리", "https://udb.unpl.co.kr/bos/db/dbSysLnkgInfo/list.do?menuSn=100359"),
    ("표준 도메인사전", "https://udb.unpl.co.kr/bos/stdiz/stdDmn/list.do?menuSn=100246"),
    ("표준 단어사전", "https://udb.unpl.co.kr/bos/stdiz/stdWord/list.do?menuSn=100247"),
    ("표준 용어사전", "https://udb.unpl.co.kr/bos/stdiz/stdTrm/list.do?menuSn=100248"),
    ("표준 코드관리", "https://udb.unpl.co.kr/bos/stdiz/cdCrt/list.do?menuSn=100374"),
    ("표준 도메인사전 제안", "https://udb.unpl.co.kr/bos/stdiz/stdDmnHstry/list.do?menuSn=100251"),
    ("표준 단어사전 제안", "https://udb.unpl.co.kr/bos/stdiz/stdWordHstry/list.do?menuSn=100252"),
    ("표준 용어사전 제안", "https://udb.unpl.co.kr/bos/stdiz/stdTrmHstry/list.do?menuSn=100253"),
    ("스키마 수집/ERD관리", "https://udb.unpl.co.kr/bos/db/dbClctInfo/list.do?menuSn=100363"),
    ("테이블 표준 설정", "https://udb.unpl.co.kr/bos/stdiz/stdStng/list.do?menuSn=100282"),
    ("표준기반 테이블 설계", "https://udb.unpl.co.kr/bos/stdiz/autoSchm/list.do?menuSn=100372"),
    ("표준화 자가점검 결과", "https://udb.unpl.co.kr/bos/stdiz/dbStdChck/list.do?menuSn=100249"),
    ("표준화 자가점검 통계", "https://udb.unpl.co.kr/bos/stdiz/dbStdChckStats/list.do?menuSn=100283"),
    ("데이터베이스 정의서", "https://udb.unpl.co.kr/bos/output/dbDefDoc/list.do?menuSn=100375"),
    ("표준 사전 정의서", "https://udb.unpl.co.kr/bos/output/stdDictDoc/list.do?menuSn=100377"),
    ("코드 정의서", "https://udb.unpl.co.kr/bos/output/codeDefDoc/list.do?menuSn=100378"),
    ("테이블 정의서", "https://udb.unpl.co.kr/bos/output/tblDefDoc/list.do?menuSn=100367"),
    ("컬럼 정의서", "https://udb.unpl.co.kr/bos/output/colDefDoc/list.do?menuSn=100376"),
    ("표준화 점검 상세 보고서", "https://udb.unpl.co.kr/bos/stdiz/dbStdChckPptp/list.do?menuSn=100369"),
    ("공지사항", "https://udb.unpl.co.kr/bos/bbs/B0000006/list.do?menuSn=100382"),
    ("표준화 관련 자료실", "https://udb.unpl.co.kr/bos/bbs/B0000029/list.do?menuSn=100383"),
    ("관리자 권한관리", "https://udb.unpl.co.kr/bos/auth/auth/list.do?menuSn=100005"),
    ("관리자 계정관리", "https://udb.unpl.co.kr/bos/singl/mngr/list.do?menuSn=100064"),
    ("표준 사전 일괄 업로드", "https://udb.unpl.co.kr/bos/stdiz/stdEblcUld/list.do?menuSn=100380"),
    ("코드 관리", "https://udb.unpl.co.kr/bos/cmmnCd/udbCdCtgry/list.do?menuSn=100385"),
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

            # 2. 각 페이지 방문하여 기능 수집
            all_pages = []
            for menu_name, url in PAGES:
                log(f"\n[방문] {menu_name} - {url}")
                try:
                    await page.goto(url, wait_until="networkidle", timeout=60000)
                    await wait_for_page_ready(page)

                    # 페이지 제목
                    title = await page.title()
                    log(f"  페이지 제목: {title}")

                    # 페이지 본문 텍스트 (일부)
                    body_text = await page.evaluate("() => document.body.innerText.slice(0, 500)")
                    log(f"  본문: {body_text[:200].replace(chr(10), ' | ')}")

                    # 기능 요소 수집 (버튼, 링크, 탭, 셀렉트, 입력 필드 등)
                    elements = await page.evaluate("""
                        () => {
                            const results = [];
                            // 메인 콘텐츠 영역의 기능 요소 수집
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
                            
                            // 링크 (게시판 등)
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
                    for item in unique_elements[:50]:
                        extra = f" -> {item['href']}" if item.get('href') else ""
                        extra += f" (name={item['name']})" if item.get('name') else ""
                        log(f"    [{item['type']}] {item['text']}{extra}")

                    # 스크린샷
                    shot_name = menu_name.replace("/", "_").replace(" ", "_")
                    await page.screenshot(path=f"outputs/screenshots/pages/{shot_name}.png", full_page=True)

                    all_pages.append({
                        "menu_name": menu_name,
                        "url": url,
                        "title": title,
                        "elements": unique_elements,
                    })

                except Exception as e:
                    log(f"  오류: {e}")
                    all_pages.append({
                        "menu_name": menu_name,
                        "url": url,
                        "error": str(e),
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