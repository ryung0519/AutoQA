"""
사이트 기능 탐색 스크립트
- https://udb.unpl.co.kr/ 에 로그인 후 메뉴/기능 구조를 파악한다.
"""
import asyncio
import json
from pathlib import Path

from autoqa.modules.mcp_browser import async_mcp_browser
from autoqa.modules.page_snapshot import wait_for_page_ready

TARGET_URL = "https://udb.unpl.co.kr/"
USERNAME = "ttatest2"
PASSWORD = "unpl7471!"


async def main():
    async with async_mcp_browser() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            viewport={"width": 1600, "height": 1000},
            locale="ko-KR",
        )
        page = await context.new_page()

        # 1. 사이트 접속
        print("[1] 사이트 접속:", TARGET_URL)
        await page.goto(TARGET_URL, wait_until="networkidle", timeout=60000)
        await wait_for_page_ready(page)

        # 현재 URL 및 페이지 제목 확인
        print("  현재 URL:", page.url)
        print("  페이지 제목:", await page.title())

        # 2. 로그인 폼 찾기
        print("[2] 로그인 시도...")
        # 아이디/비밀번호 필드 찾기
        selectors = [
            'input[type="text"]',
            'input[name*="id" i]',
            'input[name*="user" i]',
            'input[name*="login" i]',
            'input[placeholder*="아이디" i]',
            'input[placeholder*="ID" i]',
        ]
        id_input = None
        for sel in selectors:
            loc = page.locator(sel).first
            if await loc.count() > 0:
                id_input = loc
                print(f"  아이디 필드 발견: {sel}")
                break

        pw_selectors = [
            'input[type="password"]',
            'input[name*="pass" i]',
            'input[placeholder*="비밀번호" i]',
            'input[placeholder*="PW" i]',
        ]
        pw_input = None
        for sel in pw_selectors:
            loc = page.locator(sel).first
            if await loc.count() > 0:
                pw_input = loc
                print(f"  비밀번호 필드 발견: {sel}")
                break

        if id_input and pw_input:
            await id_input.fill(USERNAME)
            await pw_input.fill(PASSWORD)
            await wait_for_page_ready(page)

            # 로그인 버튼 찾기
            login_btn_selectors = [
                'button:has-text("로그인")',
                'button:has-text("Login")',
                'input[type="submit"]',
                'button[type="submit"]',
                'a:has-text("로그인")',
            ]
            clicked = False
            for sel in login_btn_selectors:
                loc = page.locator(sel).first
                if await loc.count() > 0:
                    print(f"  로그인 버튼 발견: {sel}")
                    await loc.click()
                    clicked = True
                    break
            if not clicked:
                # Enter 키로 로그인 시도
                print("  로그인 버튼을 찾지 못해 Enter 키로 시도")
                await pw_input.press("Enter")

            await wait_for_page_ready(page)
            print("  로그인 후 URL:", page.url)
        else:
            print("  로그인 폼을 찾지 못했습니다. 현재 페이지 상태 확인 필요")

        # 3. 페이지 스크린샷 및 HTML 저장
        await page.screenshot(path="outputs/screenshots/site_home.png", full_page=True)
        html = await page.content()
        Path("outputs/site_home.html").write_text(html, encoding="utf-8")
        print("[3] 홈페이지 스크린샷/HTML 저장 완료")

        # 4. 메뉴 구조 파악
        print("[4] 메뉴 구조 파악 중...")
        menu_items = await page.evaluate("""
            () => {
                const results = [];
                // nav, aside, header, ul, li 등에서 메뉴 후보 수집
                const selectors = [
                    'nav a', 'nav li', 'aside a', 'aside li',
                    'header a', 'header li',
                    '.menu a', '.menu li', '.gnb a', '.gnb li',
                    '.lnb a', '.lnb li', '.sidebar a', '.sidebar li',
                    '.nav a', '.nav li', '.depth1 a', '.depth2 a',
                    'ul.menu li', 'ul.gnb li', 'ul.lnb li',
                    '#menu a', '#menu li', '#gnb a', '#gnb li',
                    '.top-menu a', '.main-menu a', '.sub-menu a',
                ];
                const seen = new Set();
                for (const sel of selectors) {
                    document.querySelectorAll(sel).forEach(el => {
                        const text = el.textContent.trim().replace(/\\s+/g, ' ');
                        if (text && text.length < 50 && !seen.has(text)) {
                            seen.add(text);
                            results.push({
                                tag: el.tagName,
                                text: text,
                                href: el.href || '',
                                selector: sel
                            });
                        }
                    });
                }
                return results;
            }
        """)
        print(f"  메뉴 후보 {len(menu_items)}개 발견")
        for item in menu_items[:100]:
            print(f"    [{item['tag']}] {item['text']} -> {item['href']}")

        # 5. 모든 링크 수집
        print("[5] 모든 링크 수집 중...")
        links = await page.evaluate("""
            () => {
                const results = [];
                document.querySelectorAll('a').forEach(a => {
                    const text = a.textContent.trim().replace(/\\s+/g, ' ');
                    const href = a.href || '';
                    if (text && href && !href.startsWith('javascript')) {
                        results.push({ text: text.slice(0, 80), href: href });
                    }
                });
                return results;
            }
        """)
        print(f"  링크 {len(links)}개 발견")
        for link in links[:80]:
            print(f"    {link['text']} -> {link['href']}")

        # 결과 저장
        result = {
            "url": page.url,
            "title": await page.title(),
            "menu_items": menu_items,
            "links": links,
        }
        Path("outputs/site_explore.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("[완료] 탐색 결과 저장: outputs/site_explore.json")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())