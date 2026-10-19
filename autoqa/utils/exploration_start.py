"""Terminal choice for a remembered first click (stage one only)."""
import asyncio
import sys

from autoqa.config_loader import ExplorationStart
from autoqa.storage.exploration_start_store import load_first_action, clear_first_action


async def choose_exploration_start(url, configured, *, first_click=None, manual=False, skip=False, reset=False):
    if reset:
        clear_first_action(url)
        configured = ExplorationStart()
    if skip:
        return ExplorationStart()
    if first_click is not None:
        return ExplorationStart("click", first_click.strip())
    # A value already present takes precedence over manual capture.
    saved = configured if configured.target or configured.selector else load_first_action(url)
    if saved:
        print(f"[첫 동작] 저장된 '{saved.target}'을 로그인 후 자동 클릭합니다.")
        return ExplorationStart("click", saved.target, saved.selector)
    if manual or configured.mode == "manual":
        return ExplorationStart("manual")
    if not sys.stdin.isatty():
        return ExplorationStart()
    while True:
        choice = (await asyncio.to_thread(input,
            "\n[로그인 후 첫 동작]\n1. 이름을 지정해 자동 클릭\n"
            "2. 처음 한 번 직접 클릭하고 저장\nEnter. 지정 없이 탐색\n선택: ")).strip()
        if not choice or choice == "0":
            return ExplorationStart()
        if choice == "2":
            return ExplorationStart("manual")
        if choice == "1":
            target = (await asyncio.to_thread(input, "클릭할 메뉴/버튼의 정확한 이름: ")).strip()
            if target:
                return ExplorationStart("click", target)
        print("1, 2 또는 Enter를 입력하세요. 자동 클릭에는 메뉴/버튼 이름이 필요합니다.")
