from autoqa.core.models import PageElement
from autoqa.ai_providers.base_provider import select_classification_snapshots
from autoqa.modules.tree_explorer import (
    normalize_crawl_url,
    page_structure_fingerprint,
    url_template_key,
)
from autoqa.utils.ai_client import PageSnapshot


def test_normalize_removes_fragment_paging_and_tracking_params():
    url = (
        "https://Example.com/items/update?id=10&menuSn=7&pageIndex=2&pageSize=10"
        "&utm_source=test#menu3"
    )

    assert normalize_crawl_url(url) == "https://example.com/items/update?id=10&menuSn=7"


def test_record_ids_share_template_but_menu_values_do_not():
    system_a = "https://udb.unpl.co.kr/bos/db/dbSysInfo/forUpdate.do?sysId=UNPF&menuSn=100358"
    system_b = "https://udb.unpl.co.kr/bos/db/dbSysInfo/forUpdate.do?sysId=U-DBPRO&menuSn=100358"
    other_menu = "https://udb.unpl.co.kr/bos/db/dbSysInfo/forUpdate.do?sysId=UNPF&menuSn=999999"

    assert url_template_key(system_a) == url_template_key(system_b)
    assert url_template_key(system_a) != url_template_key(other_menu)


def test_numeric_record_ids_share_template():
    first = "https://udb.unpl.co.kr/bos/stdiz/stdDmn/forUpdate.do?dmnSn=467&menuSn=100246"
    second = "https://udb.unpl.co.kr/bos/stdiz/stdDmn/forUpdate.do?dmnSn=468&menuSn=100246"

    assert url_template_key(first) == url_template_key(second)


def test_semantic_tab_values_remain_separate_templates():
    info = "https://example.com/account/view?id=10&tab=info"
    history = "https://example.com/account/view?id=10&tab=history"

    assert url_template_key(info) != url_template_key(history)


def test_structure_fingerprint_ignores_numeric_record_values():
    def snapshot(record_number: str) -> PageSnapshot:
        return PageSnapshot(
            url=f"https://example.com/update?id={record_number}",
            title=f"게시글 {record_number} 수정",
            elements=[
                PageElement(index=0, role="textbox", name=f"제목 {record_number}", editable=True),
                PageElement(index=1, role="button", name="저장", editable=False),
            ],
        )

    assert page_structure_fingerprint(snapshot("467")) == page_structure_fingerprint(snapshot("468"))


def test_structure_fingerprint_keeps_different_controls_separate():
    base = PageSnapshot(
        url="https://example.com/view?id=1",
        title="상세",
        elements=[PageElement(index=0, role="button", name="수정", editable=False)],
    )
    different = PageSnapshot(
        url="https://example.com/view?id=2",
        title="상세",
        elements=[PageElement(index=0, role="button", name="승인", editable=False)],
    )

    assert page_structure_fingerprint(base) != page_structure_fingerprint(different)


def test_ai_selection_removes_duplicate_page_structures():
    elements = [PageElement(index=0, role="button", name="저장", editable=False)]
    snapshots = [
        PageSnapshot(url="https://example.com/update?id=1", title="수정 1", elements=elements),
        PageSnapshot(url="https://example.com/update?id=2", title="수정 2", elements=elements),
    ]

    selected = select_classification_snapshots(snapshots)

    assert len(selected) == 1
    assert selected[0].url.endswith("id=1")


def test_ai_selection_stays_within_page_character_budget():
    snapshots = [
        PageSnapshot(
            url=f"https://example.com/screen/{index}",
            title=f"화면 {index}",
            visible_text="가" * 1_000,
            elements=[PageElement(index=0, role="button", name=f"기능 {index}", editable=False)],
        )
        for index in range(10)
    ]

    selected = select_classification_snapshots(snapshots, char_budget=2_500)

    assert 1 <= len(selected) < len(snapshots)
