"""
참고 문서 텍스트 추출 유틸리티

input/document/ 디렉토리를 자동 스캔하거나 직접 경로 목록을 받아 텍스트를 추출한다.
지원 형식: PDF (.pdf), Excel (.xlsx/.xls)

추출된 텍스트는 GPT 프롬프트의 "참고 문서" 섹션에 삽입되어
기능 분류 및 TC 생성 품질을 높이는 데 사용된다.

가중치 선택:
    scan_document_entries()로 파일 목록을 먼저 받고,
    build_reference_content(entries, priority_name=...)으로 우선 문서를 지정한다.
    priority_name을 지정하면 해당 문서가 앞에 배치되고 더 많은 글자 수를 할당받는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from autoqa.utils.logger import get_logger

logger = get_logger(__name__)

# 프로젝트 루트: autoqa/utils/doc_reader.py → 두 단계 위
from autoqa.paths import WORKSPACE

PROJECT_ROOT = WORKSPACE

_SUPPORTED_EXTENSIONS = {".pdf", ".xlsx", ".xls"}

# 우선 문서(가중치 선택 시)에 할당하는 최대 문자 수
_MAX_CHARS_PRIORITY = 12000
# 일반 문서당 최대 문자 수
_MAX_CHARS_PER_DOC = 4000
# 전체 합산 최대 문자 수
_MAX_TOTAL_CHARS = 20000


@dataclass
class DocEntry:
    """스캔된 단일 문서 정보"""
    name: str        # 파일명
    path: Path       # 절대 경로
    content: str     # 추출된 텍스트 (원문 전체, 아직 잘리지 않음)

    @property
    def char_count(self) -> int:
        return len(self.content)


def scan_document_entries(dir_path: str | Path) -> list[DocEntry]:
    """
    디렉토리의 지원 파일을 스캔해 DocEntry 목록을 반환한다.
    텍스트는 이미 추출되어 있으나 아직 잘리지 않은 원문 상태다.
    이후 build_reference_content()로 가중치 적용 + 합치기를 한다.
    """
    path = Path(dir_path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    if not path.exists() or not path.is_dir():
        return []

    entries: list[DocEntry] = []
    for f in sorted(path.iterdir()):
        if not f.is_file() or f.suffix.lower() not in _SUPPORTED_EXTENSIONS:
            continue
        try:
            content = _extract(f)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[참고문서] 파싱 실패 - 건너뜀: %s (%s)", f.name, type(exc).__name__)
            continue
        if not content.strip():
            continue
        entries.append(DocEntry(name=f.name, path=f, content=content))
        logger.info("[참고문서] 로드: %s (%d자)", f.name, len(content))

    return entries


def build_reference_content(entries: list[DocEntry], priority_name: str | None = None) -> str:
    """
    DocEntry 목록을 하나의 참고 텍스트 블록으로 합친다.

    priority_name: 가중치를 높일 파일명 (예: "사용자설명서.pdf").
        - 해당 문서를 맨 앞에 배치하고 _MAX_CHARS_PRIORITY 글자까지 허용
        - 나머지 문서는 _MAX_CHARS_PER_DOC 글자씩 할당
        - None이면 모든 문서에 동일한 _MAX_CHARS_PER_DOC 적용
    """
    if not entries:
        return ""

    # 우선 문서와 일반 문서 분리
    priority_entry: DocEntry | None = None
    others: list[DocEntry] = []
    for entry in entries:
        if priority_name and entry.name == priority_name:
            priority_entry = entry
        else:
            others.append(entry)

    ordered = ([priority_entry] if priority_entry else []) + others

    blocks: list[str] = []
    total_chars = 0

    for entry in ordered:
        if total_chars >= _MAX_TOTAL_CHARS:
            logger.info("[참고문서] 전체 한도 도달 — 이후 파일 생략")
            break

        is_priority = entry is priority_entry
        char_limit = _MAX_CHARS_PRIORITY if is_priority else _MAX_CHARS_PER_DOC
        text = entry.content

        if len(text) > char_limit:
            text = text[:char_limit] + f"\n... (이하 생략, 원문 {len(entry.content):,}자)"

        if is_priority:
            label = f"[★ 핵심 참고 문서: {entry.name} (최우선 반영)]"
        else:
            label = f"[참고 문서: {entry.name}]"

        blocks.append(f"{label}\n{text}")
        total_chars += len(text)

    return "\n\n".join(blocks)


def scan_directory(dir_path: str | Path) -> str:
    """
    디렉토리를 스캔해 모든 문서를 동일 가중치로 합친 텍스트를 반환한다.
    가중치 선택 없이 단순히 합칠 때 사용한다.
    """
    entries = scan_document_entries(dir_path)
    return build_reference_content(entries)


def load_reference_docs(paths: list[str]) -> str:
    """경로 목록으로 직접 지정할 때 사용 (레거시 호환)."""
    if not paths:
        return ""
    entries: list[DocEntry] = []
    for raw_path in paths:
        path = Path(raw_path)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        if not path.exists():
            logger.warning("[참고문서] 파일 없음 — 건너뜀: %s", path)
            continue
        try:
            content = _extract(path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[참고문서] 파싱 실패 - 건너뜀: %s (%s)", path.name, type(exc).__name__)
            continue
        if content.strip():
            entries.append(DocEntry(name=path.name, path=path, content=content))
    return build_reference_content(entries)


def _extract(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _extract_pdf(path)
    if suffix in (".xlsx", ".xls"):
        return _extract_excel(path)
    raise ValueError(f"지원하지 않는 파일 형식: {suffix}")


def _extract_pdf(path: Path) -> str:
    import pypdf  # noqa: PLC0415

    reader = pypdf.PdfReader(str(path))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _extract_excel(path: Path) -> str:
    suffix = path.suffix.lower()

    if suffix == ".xls":
        try:
            import xlrd  # noqa: PLC0415
        except ImportError as exc:
            raise ImportError(".xls 읽기에 xlrd 필요: pip install xlrd") from exc
        wb = xlrd.open_workbook(str(path))
        rows_all: list[str] = []
        for sheet in wb.sheets():
            rows_all.append(f"[시트: {sheet.name}]")
            for rx in range(sheet.nrows):
                cells = [str(sheet.cell_value(rx, cx)).strip() for cx in range(sheet.ncols)]
                if any(cells):
                    rows_all.append("\t".join(cells))
        return "\n".join(rows_all)

    import openpyxl  # noqa: PLC0415

    wb_x = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    rows_all = []
    for sheet in wb_x.worksheets:
        rows_all.append(f"[시트: {sheet.title}]")
        for row in sheet.iter_rows(values_only=True):
            cells = [str(c).strip() if c is not None else "" for c in row]
            if any(cells):
                rows_all.append("\t".join(cells))
    wb_x.close()
    return "\n".join(rows_all)
