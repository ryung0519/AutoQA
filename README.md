# WebAutoQA-Tree

URL을 입력하면 사이트를 크롤링해 기능 리스트를 만들고, TC를 생성하고, 실제 브라우저로 테스트를 실행한 뒤 엑셀 리포트를 출력하는 AI 기반 블랙박스 QA 자동화 도구입니다.

AI 판단 로직은 Claude / GPT / Gemini 중 원하는 프로바이더로 교체할 수 있습니다. API 키가 없으면 `mock` 프로바이더로 구조와 로직을 먼저 확인할 수 있습니다.

---

## 전체 프로세스

```
[1단계] 사이트 크롤링 + 기능 리스트 생성
            ↓
[사람 검수] Excel에서 기능리스트 삭제/이름수정 → 저장
            ↓
[2단계] TC 생성 → 브라우저 자동 실행 → 엑셀 리포트
```

| 단계 | 내용 | 담당 |
|---|---|---|
| 1. 크롤링 | Playwright로 사이트 BFS 탐색, AI가 기능을 대/중/소분류로 분류 | 자동 |
| 사람 검수 | Excel 열어서 불필요한 기능 삭제, 이름 수정, 저장 후 Enter | **사람** |
| 2. TC 생성 | 기능별 정상/경계/네거티브 TC를 AI가 생성 | 자동 |
| 3. 실행 | 접근성 트리 기반으로 AI가 액션 플랜 수립 → 실제 클릭/입력 | 자동 |
| 4. 리포팅 | PASS/FAIL/BLOCKED 결과를 엑셀로 저장 | 자동 |
| 5. HIR | BLOCKED 건에 대해 사람이 직접 경로를 입력해 학습 | **사람** (선택) |

---

## 빠른 시작

### 1. 설치

```bash
pip install -r requirements.txt
python -m playwright install chromium
```

### 2. config.yaml 설정

```yaml
target_url: "https://your-site.com"   # 테스트할 사이트 URL
provider: "claude"                     # mock | claude | gpt | gemini
api_key: "sk-ant-..."                  # 해당 프로바이더의 API 키
model: ""                              # 비워두면 프로바이더 기본 모델 사용

accounts:
  user:
    username: "testuser"               # 로그인 계정 (없으면 비워두기)
    password: "password"
```

### 3. 실행

```bash
# 1단계: 기능 리스트 탐색 + 검수
python 1_main.py

# 2단계: TC 생성 → 실행 → 리포트
python 2_main.py
```

---

## 사람이 해야 하는 항목

### 사전 설정 (필수)

`config.yaml`에서 다음 항목을 직접 입력해야 합니다.

| 항목 | 설명 |
|---|---|
| `target_url` | 테스트할 사이트 URL |
| `provider` | 사용할 AI (`claude` / `gpt` / `gemini`) |
| `api_key` | 해당 AI의 API 키 |
| `accounts.user.username` / `password` | 테스트에 사용할 로그인 계정 |

API 키 발급:
- Claude: [console.anthropic.com](https://console.anthropic.com) → API Keys
- GPT: [platform.openai.com/account/billing](https://platform.openai.com/account/billing) → 크레딧 충전 후 API Keys

## 참고 문서 활용 (선택)

테스트 대상 시스템의 기획서나 API 명세서가 있으면 AI가 더 정확한 기능 분류와 TC를 생성합니다.

- `input/document/` 폴더: 기획서, 명세서 (PDF, DOCX, TXT 등)
- `input/form/` 폴더: TC 형식 템플릿 (엑셀 등)

파일을 넣고 실행하면 자동으로 인식합니다.

---

### 기능 리스트 검수 (1단계 실행 중)

`1_main.py` 실행 시 AI가 기능 리스트 초안을 Excel로 저장합니다 (`outputs/feature_list.xlsx`).

```
기능리스트 초안이 Excel로 저장되었습니다: outputs/feature_list.xlsx

Excel 파일을 열어서 검토하세요:
  - 불필요한 기능 행 삭제
  - 기능명 수정 (해당 셀 직접 편집)
  - 행 추가 시 같은 컬럼 구조 유지

편집 완료 후 Excel을 저장(Ctrl+S)하세요.

Excel 편집 완료 후 Enter를 누르세요:
```

Excel을 저장하고 Enter를 누르면 검수가 완료됩니다. 이후에는 `2_main.py`만 반복 실행하면 됩니다 (기능 리스트를 다시 탐색할 필요 없음).

### 결과 확인 (2단계 완료 후)

`outputs/autoqa_report.xlsx`가 생성됩니다.

- **TC목록** 시트: 생성된 전체 TC 목록
- **테스트결과** 시트: PASS(초록) / FAIL(빨강) / BLOCKED(노랑) 색상 구분

FAIL 건: AI가 실패 원인을 서술란에 기재합니다.

BLOCKED 건: 요소를 찾지 못해 실행이 막힌 케이스입니다. 5단계(HIR)에서 직접 경로를 입력해 같은 URL에서는 이후 재사용할 수 있습니다.

---

## config.yaml 전체 옵션

```yaml
target_url: "https://example.com"

# AI 프로바이더: mock | claude | gpt | gemini
provider: "claude"

# API 키 (비워두면 환경변수 사용: ANTHROPIC_API_KEY / OPENAI_API_KEY / GEMINI_API_KEY)
api_key: ""

# 모델명 (비워두면 프로바이더 기본값 사용)
model: ""

# 브라우저 창 표시 여부
show_browser: false

# 리포트 저장 경로 (비워두면 outputs/ 폴더에 자동 저장)
output_excel_path: ""

# 학습 경로 저장 위치 (비워두면 프로젝트 폴더에 자동 생성)
learned_paths_path: ""

accounts:
  user:
    username: ""
    password: ""
  admin:               # 관리자 권한 기능이 있을 때만 입력, 비워두면 세션 1개만 사용
    username: ""
    password: ""
```

명령줄 인자를 주면 그 실행에서만 config.yaml 값을 덮어씁니다.

```bash
python 1_main.py --url https://other-site.com --provider gpt --api-key sk-xxxx
python 2_main.py --url https://other-site.com --provider gpt --api-key sk-xxxx
```

---

## 프로바이더별 패키지 설치

```bash
pip install anthropic       # claude
pip install openai          # gpt
pip install google-genai    # gemini
```

| 프로바이더 | 기본 모델 |
|---|---|
| claude | `claude-sonnet-4-6` |
| gpt | `gpt-4o` |
| gemini | `gemini-flash-latest` |

---

## 폴더 구조

```
autoqa-tree/
├── config.yaml                  # 설정 파일 (URL, API키, 계정 등)
├── 1_main.py                    # 1단계: 크롤링 + 기능 리스트 검수
├── 2_main.py                    # 2~5단계: TC생성 → 실행 → 리포트 → HIR
├── input/
│   ├── document/                # 기획서, 명세서 (선택)
│   └── form/                    # TC 형식 템플릿 (선택)
├── feature_trees/               # 검수 완료된 기능 리스트 JSON (자동 생성)
├── outputs/                     # 리포트 엑셀, 스크린샷 (자동 생성)
├── autoqa/
│   ├── config_loader.py
│   ├── core/
│   │   ├── models.py            # 데이터 모델
│   │   └── orchestrator.py      # 워크플로우 오케스트레이터
│   ├── modules/
│   │   ├── tree_explorer.py     # 크롤링 + 검수 게이트
│   │   ├── page_snapshot.py     # 접근성 트리 추출
│   │   ├── tc_generator.py      # TC 생성
│   │   ├── cross_session_runner.py  # 실제 클릭/실행
│   │   ├── excel_reporter.py    # 리포트 생성
│   │   └── hir_agent.py         # HIR (학습)
│   ├── ai_providers/
│   │   ├── base_provider.py     # 공통 프롬프트/파싱
│   │   ├── claude_provider.py
│   │   ├── gpt_provider.py
│   │   ├── gemini_provider.py
│   │   └── factory.py
│   └── utils/
│       ├── ai_client.py         # AIClient 인터페이스 + MockAIClient
│       └── logger.py
└── tests/
```

---

## 동작 방식과 한계

실행 단계(3단계)는 사이트 HTML 구조를 미리 알지 못해도 동작합니다. Playwright 접근성 트리에서 버튼/입력창/링크의 이름과 역할을 추출하고, AI가 TC 시나리오에 맞는 조작 순서를 판단해 실제로 클릭·입력합니다.

다음 케이스는 자동 실행이 막힐 수 있습니다.

- 텍스트 없이 아이콘만 있는 버튼
- 동일 이름의 요소가 여러 개 존재
- iframe / Shadow DOM 내부 요소
- CAPTCHA

이런 경우는 BLOCKED로 분류됩니다. 5단계(HIR)에서 사람이 한 번 경로를 입력하면 같은 URL에서는 해당 경로가 재사용됩니다.

---

## 현재 진행중인 문제점

**대부분의 TC가 BLOCKED로 나옴**

가장 흔한 원인은 SPA(React/Vue 등)에서 자바스크립트 렌더링이 늦게 완료되는 경우입니다. `page_snapshot.py`의 `SPA_RENDER_WAIT_SECONDS` 값을 늘려보세요. 그 외에 로그인 폼이 iframe 안에 있거나, 버튼에 텍스트 라벨이 없는 경우도 원인이 될 수 있습니다.

**`BrowserType.launch: Executable doesn't exist`**

Playwright 브라우저 실행파일이 없는 상태입니다.

```bash
python -m playwright install chromium
```

**`OSError: [WinError 123]`**

`config.yaml`의 경로 항목에 Linux 스타일 경로(`/home/...`)가 있을 때 Windows에서 발생합니다. 해당 항목을 빈 문자열로 두면 자동 처리됩니다.

---

## 테스트 실행

```bash
PYTHONPATH=. python -m pytest tests/ -v
```

- `test_core_workflow.py`: 검수 게이트, TC 포맷, 엑셀 출력 등 핵심 로직 (브라우저 불필요)
- `test_config_loader.py`: config.yaml 로딩, CLI 인자 우선순위
- `test_feature_tree_store.py`: 기능 리스트 저장/로드
- `test_real_execution.py`: 실제 Chromium으로 로그인, 클릭, PASS/FAIL/BLOCKED 판정

---

## 새 AI 프로바이더 추가

1. `autoqa/ai_providers/my_provider.py` 생성
2. `BaseLLMProvider` 상속
3. `async def _complete(self, system: str, user_prompt: str) -> str` 구현
4. `factory.py`의 `PROVIDER_REGISTRY`에 등록
