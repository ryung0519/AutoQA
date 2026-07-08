"""
4단계: 결과 리포팅 및 상세 결함 요약 / 기능 리스트 Excel 출력

기획서 규칙:
    - 결과가 F(Fail)인 경우에만 엑셀의 '상세 테스트 결과' 칸에 AI가 판단한
      구체적인 비동작/동작 맥락을 서술형으로 기록한다.
    - 누구나 동일하게 따라갈 수 있도록, 클릭한 모든 물리적 경로를
      입력 칸에 텍스트로 아주 상세히 적는다.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import os

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from autoqa.core.models import FeatureCategoryLevel, FeatureNode, FeatureTree, TestCase, TestResult, TestResultStatus

_UNIFIED_HEADER = [
    "번호", "대분류", "중분류", "소분류", "TC_ID",
    "테스트 시나리오", "입력", "기대 출력",
    "테스트 결과", "상세 테스트 결과", "스크린샷(전)", "스크린샷(후)",
]

_HEADER_COL_IDX = {title: i for i, title in enumerate(_UNIFIED_HEADER, start=1)}

STATUS_FILL = {
    TestResultStatus.PASS: PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid"),
    TestResultStatus.FAIL: PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid"),
    TestResultStatus.BLOCKED: PatternFill(start_color="FFEB9C", end_color="FFEB9C", fill_type="solid"),
    TestResultStatus.NOT_RUN: PatternFill(start_color="D9D9D9", end_color="D9D9D9", fill_type="solid"),
}

_FAIL_INPUT_FILL = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
_HEADER_FILL_BLUE = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")

# 통합 시트 컬럼 너비 (1-based index → width)
_UNIFIED_WIDTHS = {1: 6, 2: 14, 3: 16, 4: 22, 5: 16, 6: 42, 7: 38, 8: 32, 9: 10, 10: 52, 11: 18, 12: 18}


def _safe_save(wb: Workbook, output_path: str) -> str:
    """파일이 열려 있어 PermissionError 발생 시 타임스탬프를 붙인 새 파일명으로 저장한다."""
    try:
        wb.save(output_path)
        return output_path
    except PermissionError:
        p = Path(output_path)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        alt_path = str(p.parent / f"{p.stem}_{ts}{p.suffix}")
        wb.save(alt_path)
        import warnings
        warnings.warn(
            f"[Excel 저장] '{output_path}' 파일이 열려 있어 저장 불가 → '{alt_path}' 로 저장했습니다.",
            stacklevel=3,
        )
        return alt_path


class ExcelReporter:
    """4단계 모듈: TestResult 목록을 받아 엑셀 네이티브 리포트를 생성한다"""

    def build(self, results: list[TestResult], output_path: str) -> str:
        """결과만 있을 때 단일 시트로 저장 (하위 호환용)"""
        wb = Workbook()
        ws = wb.active
        ws.title = "테스트 결과"
        headers = [
            "번호", "대분류", "중분류", "소분류", "TC_ID",
            "테스트 시나리오", "입력", "기대 출력",
            "상세 테스트 결과", "재현 경로",
        ]
        for col_idx, title in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=col_idx, value=title)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = _HEADER_FILL_BLUE
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for row_idx, result in enumerate(results, start=2):
            tc = result.tc
            is_fail = result.status == TestResultStatus.FAIL
            values = [
                row_idx - 1,
                tc.major,
                tc.middle,
                tc.minor,
                tc.tc_id,
                tc.scenario,
                tc.input_data,
                tc.expected_output,
                (result.detail_summary or "") if is_fail else "",
                " → ".join(result.reproduction_path) if is_fail else "",
            ]
            for col_idx, value in enumerate(values, start=1):
                cell = ws.cell(row=row_idx, column=col_idx, value=value)
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        self._apply_widths(ws)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        return _safe_save(wb, output_path)

    def build_with_tc_sheet(self, test_cases: list[TestCase], results: list[TestResult], output_path: str) -> str:
        """TC 목록과 테스트 결과를 하나의 통합 시트로 저장한다.

        - 모든 TC를 순서대로 나열하고, 실행된 TC에는 테스트 결과/상세 결과를 기입한다.
        - 테스트 결과가 F인 행은 '입력' 열을 실제 수행 단계(재현 경로)로 교체한다.
        - 실행되지 않은 TC는 '테스트 결과' 열이 공란으로 남는다.
        """
        result_map: dict[str, TestResult] = {r.tc.tc_id: r for r in results}

        wb = Workbook()
        ws = wb.active
        ws.title = "테스트 결과"
        self._write_unified_header(ws)

        for seq, tc in enumerate(test_cases, start=1):
            row_idx = seq + 1
            result = result_map.get(tc.tc_id)
            self._write_result_row(ws, row_idx, seq, tc, result)

        self._apply_widths(ws)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        save_path = _safe_save(wb, output_path)
        return save_path

    # ── 내부 헬퍼 ───────────────────────────────────────────────────

    @staticmethod
    def _write_unified_header(ws: Worksheet) -> None:
        for col_idx, title in enumerate(_UNIFIED_HEADER, start=1):
            cell = ws.cell(row=1, column=col_idx, value=title)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = _HEADER_FILL_BLUE
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    @staticmethod
    def _write_result_row(
        ws: Worksheet,
        row_idx: int,
        seq: int,
        tc: TestCase,
        result: TestResult | None,
    ) -> None:
        is_fail = result is not None and result.status == TestResultStatus.FAIL

        # '입력': F이고 재현 경로가 있으면 상세 수행 단계로 교체, 아니면 원본 input_data
        input_data = tc.input_data
        if is_fail and result.reproduction_path:
            input_data = "; ".join(result.reproduction_path)

        # '테스트 결과': P / F / BLOCKED / 공란(미실행)
        test_result_val = result.status.value if result else ""

        # '상세 테스트 결과': F일 때만 채움
        detail = (result.detail_summary or "") if is_fail else ""

        values = [
            seq,
            tc.major, tc.middle, tc.minor,
            tc.tc_id, tc.scenario,
            input_data,
            tc.expected_output,
            test_result_val,
            detail,
        ]
        for col_idx, value in enumerate(values, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            cell.alignment = Alignment(vertical="top", wrap_text=True)

        # '테스트 결과' 열 배경색
        if result:
            fill = STATUS_FILL.get(result.status)
            if fill:
                ws.cell(row=row_idx, column=_HEADER_COL_IDX["테스트 결과"]).fill = fill

        # F일 때 '입력' 열을 연노랑으로 강조
        if is_fail:
            ws.cell(row=row_idx, column=_HEADER_COL_IDX["입력"]).fill = _FAIL_INPUT_FILL

        # 네거티브 TC는 행 전체에 연노랑 배경 (결과 열 제외)
        if tc.is_negative_case and not result:
            neg_fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
            for col_idx in range(1, len(_UNIFIED_HEADER) - 1):  # 테스트결과/상세결과 열 제외
                ws.cell(row=row_idx, column=col_idx).fill = neg_fill

        # 스크린샷 하이퍼링크 (경로가 있는 경우만)
        if result:
            for col_key, ss_path in [("스크린샷(전)", result.screenshot_before), ("스크린샷(후)", result.screenshot_after)]:
                if ss_path:
                    abs_path = os.path.abspath(ss_path)
                    uri = "file:///" + abs_path.replace("\\", "/")
                    cell = ws.cell(row=row_idx, column=_HEADER_COL_IDX[col_key], value="보기")
                    cell.hyperlink = uri
                    cell.font = Font(color="0563C1", underline="single")
                    cell.alignment = Alignment(horizontal="center", vertical="top")

    @staticmethod
    def _apply_widths(ws: Worksheet) -> None:
        for col_idx, width in _UNIFIED_WIDTHS.items():
            ws.column_dimensions[get_column_letter(col_idx)].width = width


# ── 기능 리스트 Excel 출력 (1_main.py에서 사용) ─────────────────────

_HEADER_FILL = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")

# 깊이별 행 배경색 (0=대분류, 1=중분류, 2=소분류, 3=소소분류, ...)
_DEPTH_FILLS = [
    PatternFill(start_color="2E75B6", end_color="2E75B6", fill_type="solid"),  # 대분류 (진파랑)
    PatternFill(start_color="9DC3E6", end_color="9DC3E6", fill_type="solid"),  # 중분류 (연파랑)
    None,                                                                        # 소분류 (흰색)
]

# 깊이 → 한국어 컬럼명
def _depth_col_name(depth: int) -> str:
    if depth == 0:
        return "대분류"
    if depth == 1:
        return "중분류"
    return "소" * (depth - 1) + "분류"  # 소분류, 소소분류, 소소소분류 ...


def _tree_max_depth(nodes: list, current: int = 0) -> int:
    """트리에서 삭제되지 않은 노드 기준 최대 깊이(0-based)를 반환한다."""
    if not nodes:
        return current - 1
    result = current
    for node in nodes:
        if not node.is_deleted:
            child_depth = _tree_max_depth(
                [c for c in node.children if not c.is_deleted], current + 1
            )
            result = max(result, child_depth)
    return result


def _collect_leaf_rows(
    node, path: list[tuple[str, str]]
) -> list[tuple[list[tuple[str, str]], "FeatureNode"]]:
    """
    삭제되지 않은 leaf 노드까지의 경로(name, description)를 모두 수집한다.
    반환: [(경로 리스트, leaf FeatureNode), ...]
    """
    if node.is_deleted:
        return []
    current_path = path + [(node.name, node.description)]
    active_children = [c for c in node.children if not c.is_deleted]
    if not active_children:
        return [(current_path, node)]
    rows = []
    for child in active_children:
        rows.extend(_collect_leaf_rows(child, current_path))
    return rows


def export_feature_list_excel(tree: FeatureTree, output_path: str) -> str:
    """
    검수 완료된 기능 리스트를 Excel로 저장한다.

    컬럼 구조: 번호 | 대분류 | 중분류 | 소분류 | [소소분류 ...] | 설명
    - 깊이에 따라 소분류 컬럼이 자동으로 늘어난다 (소소분류, 소소소분류 등).
    - 각 행은 leaf 기능 하나를 나타내며, 부모 경로 이름을 앞 컬럼에 채운다.
    - 설명은 leaf 노드(가장 하위)의 description을 사용한다.
    """
    active_roots = [n for n in tree.root_nodes if not n.is_deleted]
    max_depth = _tree_max_depth(active_roots)  # 0-based (0=대분류 only)
    if max_depth < 0:
        max_depth = 0

    # 컬럼 목록: 번호, 대분류, ..., 소*N분류, 설명, 사전조건
    depth_cols = [_depth_col_name(d) for d in range(max_depth + 1)]
    all_headers = ["번호"] + depth_cols + ["설명", "사전조건"]

    wb = Workbook()
    ws = wb.active
    ws.title = "기능리스트"

    # 헤더 행
    for col_idx, title in enumerate(all_headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=title)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # 데이터 행: leaf별 한 행
    row_idx = 2
    for root in active_roots:
        for leaf_path, leaf_node in _collect_leaf_rows(root, []):
            depth = len(leaf_path) - 1  # leaf의 깊이 (0-based)
            fill = _DEPTH_FILLS[min(depth, len(_DEPTH_FILLS) - 1)]
            bold = depth < 2

            # 번호
            ws.cell(row=row_idx, column=1, value=row_idx - 1).alignment = Alignment(
                horizontal="center", vertical="center"
            )

            # 분류 컬럼 채우기 (경로의 각 단계를 해당 컬럼에)
            for col_depth, (name, _desc) in enumerate(leaf_path):
                col_idx = col_depth + 2  # 1=번호이므로 +2
                cell = ws.cell(row=row_idx, column=col_idx, value=name)
                cell.alignment = Alignment(vertical="center", wrap_text=True)
                if fill:
                    cell.fill = fill
                if bold:
                    cell.font = Font(bold=True, color="FFFFFF" if depth == 0 else "000000")

            # 설명 컬럼 (leaf의 description)
            desc_col = max_depth + 3  # 1(번호) + (max_depth+1)(분류들) + 1
            leaf_desc = leaf_path[-1][1]
            cell = ws.cell(row=row_idx, column=desc_col, value=leaf_desc)
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            if fill:
                cell.fill = fill

            # 사전조건 컬럼
            precond_col = max_depth + 4
            if leaf_node.precondition:
                cell = ws.cell(row=row_idx, column=precond_col, value=leaf_node.precondition)
                cell.alignment = Alignment(vertical="center", wrap_text=True)
                cell.fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")

            row_idx += 1

    # 컬럼 너비
    ws.column_dimensions["A"].width = 6
    for d in range(max_depth + 1):
        col_letter = get_column_letter(d + 2)
        base_width = 16 if d == 0 else (18 if d == 1 else 22)
        ws.column_dimensions[col_letter].width = base_width
    desc_letter = get_column_letter(max_depth + 3)
    ws.column_dimensions[desc_letter].width = 45
    precond_letter = get_column_letter(max_depth + 4)
    ws.column_dimensions[precond_letter].width = 35

    ws.freeze_panes = "B2"

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)
    return output_path


def import_feature_list_excel(path: str, target_url: str) -> FeatureTree:
    """
    사용자가 직접 편집한 Excel 기능리스트를 읽어 FeatureTree로 복원한다.

    지원 포맷:
      - 번호 | 대분류 | 중분류 | 소분류 | 설명 | [사전조건]  (export_feature_list_excel 출력)
      - 대분류 | 중분류 | 소분류 | 설명 | [사전조건]          (번호 없는 수동 편집 포맷)

    병합 셀(Merged Cell) 방식으로 작성된 Excel도 지원:
      윗 행의 대분류/중분류 값이 아래 행에서 비어 있으면 자동으로 채워(fill-down)서 파싱한다.
    """
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    if len(rows) < 2:
        return FeatureTree(target_url=target_url, root_nodes=[], is_reviewed_by_human=True)

    headers = [str(h).strip() if h is not None else "" for h in rows[0]]

    # 컬럼 탐색
    num_col_idx = next((i for i, h in enumerate(headers) if h == "번호"), None)
    desc_col_idx = next(
        (len(headers) - 1 - i for i, h in enumerate(reversed(headers)) if h == "설명"),
        len(headers) - 1,
    )
    precond_col_idx = next((i for i, h in enumerate(headers) if h == "사전조건"), None)

    # depth 컬럼 범위: 번호가 있으면 그 다음부터, 없으면 col 0부터 → 설명 직전까지
    depth_start = (num_col_idx + 1) if num_col_idx is not None else 0
    depth_col_indices = list(range(depth_start, desc_col_idx))

    if not depth_col_indices:
        return FeatureTree(target_url=target_url, root_nodes=[], is_reviewed_by_human=True)

    level_map = [
        FeatureCategoryLevel.MAJOR,
        FeatureCategoryLevel.MIDDLE,
        FeatureCategoryLevel.MINOR,
    ]

    node_map: dict[tuple[str, ...], FeatureNode] = {}
    roots: list[FeatureNode] = []
    # fill-down 캐시: 병합 셀로 인해 빈 칸이 된 상위 레벨 값을 아래 행에 채움
    fill_cache: list[str] = [""] * len(depth_col_indices)

    for row in rows[1:]:
        if not row or all(v is None for v in row):
            continue

        # 각 depth 컬럼 원본 값 추출
        raw_vals: list[str] = []
        for col_idx in depth_col_indices:
            val = row[col_idx] if col_idx < len(row) else None
            raw_vals.append(str(val).strip() if val is not None else "")

        # 뒤쪽 빈 값이 몇 개인지 파악 (fill-down 적용 범위 결정)
        trimmed_len = len(raw_vals)
        while trimmed_len > 0 and not raw_vals[trimmed_len - 1]:
            trimmed_len -= 1
        if trimmed_len == 0:
            continue

        # Fill-down 적용: 비어 있는 앞쪽 컬럼을 캐시(이전 행 값)로 채움
        path_vals: list[str] = []
        for i in range(trimmed_len):
            v = raw_vals[i]
            if v:
                path_vals.append(v)
                fill_cache[i] = v
                # 더 깊은 레벨 캐시 초기화 (이 레벨이 바뀌면 하위 레벨도 새로 시작)
                for j in range(i + 1, len(fill_cache)):
                    fill_cache[j] = ""
            else:
                path_vals.append(fill_cache[i])

        # 뒤쪽 빈 값 제거
        while path_vals and not path_vals[-1]:
            path_vals.pop()
        if not path_vals:
            continue

        desc = ""
        if desc_col_idx < len(row) and row[desc_col_idx] is not None:
            desc = str(row[desc_col_idx]).strip()

        precondition = ""
        if precond_col_idx is not None and precond_col_idx < len(row) and row[precond_col_idx] is not None:
            precondition = str(row[precond_col_idx]).strip()

        # 경로의 각 레벨 노드를 생성 (없을 때만)
        for depth, name in enumerate(path_vals):
            if not name:
                break
            path_key = tuple(path_vals[: depth + 1])
            is_leaf = depth == len(path_vals) - 1

            if path_key in node_map:
                if is_leaf and precondition:
                    node_map[path_key].precondition = precondition
                continue

            level = level_map[min(depth, len(level_map) - 1)]
            parent_key = tuple(path_vals[:depth]) if depth > 0 else None
            parent_id = node_map[parent_key].id if parent_key and parent_key in node_map else None

            node = FeatureNode(
                name=name,
                level=level,
                url=target_url,
                parent_id=parent_id,
                description=desc if is_leaf else "",
                precondition=precondition if is_leaf else "",
            )
            node_map[path_key] = node

            if depth == 0:
                roots.append(node)
            elif parent_key and parent_key in node_map:
                node_map[parent_key].children.append(node)

    return FeatureTree(target_url=target_url, root_nodes=roots, is_reviewed_by_human=True)
