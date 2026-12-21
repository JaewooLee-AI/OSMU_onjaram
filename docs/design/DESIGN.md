# 온자람 OSMU 공식 디자인 시스템 (Design System v1.0)

주식회사 온자람(마음성장파트너 · 온자람심리상담센터)의 앱 UI, 카드뉴스, 쇼츠 영상 전체가 공유하는 비주얼 디자인 시스템입니다.

---

## 1. 브랜드 성격과 2트랙 전략

온자람 콘텐츠는 독자와 목적에 따라 두 가지 비주얼 트랙으로 분기합니다. 두 트랙 모두 **치료·완치 약속, 낙인 표현, 과장 마케팅**을 배제하고 차분하고 신뢰할 수 있는 톤을 유지합니다.

| 구분 | Track A · Warm Editorial (`html-editorial` / `editorial`) | Track B · Academic Clinical Editorial (`html-report` / `report`) |
| :--- | :--- | :--- |
| **대상** | 개인 내담자, 청년, 학부모, 지역 주민 (B2C) | 기업 EAP 인사담당자, 학교, 관공서, 복지기관 (B2B·B2G) |
| **핵심 감정** | 따뜻함, 수용, 쉼, 일상 회복 | 정갈함, 전문성, 구조화된 신뢰, 객관성 |
| **모서리(Radius)** | `24px ~ 32px` (부드러운 둥근 카드) | `8px ~ 10px` (단정한 각진 리포트) |
| **주조색** | 세이지 그린 (`#35593F` / `#4A7C59`) | 트러스트 네이비 (`#2C4A6F` / `#1C2F47`) |
| **강조색** | 마인드 코랄 (`#E07A5F`) + 소프트 형광펜 | 마인드 코랄 (`#E07A5F`) 단일 핵심 강조 + 세이지 |
| **다크 변형** | 포레스트 다크 (`#26372C`) + 앰비언트 글로우 | 딥 네이비 (`#1C2F47`) + 골드/코랄 포인트 |

---

## 2. 컬러 토큰 (Color Tokens)

### 브랜드 핵심 팔레트 (`core/brand_seed.py`)
- **Warm Cream (`--bg`)**: `#FAF8F5` — 기본 캔버스 (눈이 편안한 따뜻한 종이 질감)
- **Soft Oat (`--subtle`)**: `#F0ECE1` — 보조 서피스, 인포 박스, 표 교차 행
- **Pure White (`--surface`)**: `#FFFFFF` — 부유 카드(Elevated Card) 바탕
- **Sage Green (`--primary`)**: `#4A7C59` / **Deep Sage (`--primary-dark`)**: `#35593F`
- **Trust Navy (`--secondary`)**: `#2C4A6F` / **Midnight Navy**: `#1C2F47`
- **Mind Coral (`--accent`)**: `#E07A5F` — CTA·핵심 지표·단일 포컬 포인트
- **Charcoal (`--text`)**: `#2B2D2F` — 본문 / **Muted Gray (`--muted`)**: `#6E7378`

### 앱 UI 시맨틱 상태 컬러 (`flet_app/theme.py`)
- **소재 대기 (`awaiting_media`)**: `#EFECE6` / `#57534E`
- **대기열 (`queued`)**: `#FFF5E6` / `#9A5B13`
- **생성 중 (`processing`)**: `#FEF3C7` / `#92400E`
- **초안 완료 (`draft`)**: `#EBF3ED` / `#2E5A3C`
- **게시 대기 (`ready_to_publish`)**: `#FDEEE9` / `#B54A2E`
- **게시 완료 (`published`)**: `#E6F4EA` / `#1E6B38`
- **실패 (`failed`)**: `#FDECEA` / `#B3261E`

---

## 3. 타이포그래피 (Typography)

- **기본 서체**: `Pretendard` (OFL, 4종 웨이트: Regular 400 · Medium 500 · SemiBold 600 · Bold 700)
- **세리프 옵션**: `GowunBatang` (OFL, Regular · Bold — 칼럼·마음노트용)
- **한글 조판 규칙 (HTML/CSS Pro 기준)**:
  - `word-break: keep-all` (어절 단위 줄바꿈으로 조사·단어 중간 끊김 방지)
  - 헤드라인 자간 `letter-spacing: -0.025em`, 줄간격 `line-height: 1.24 ~ 1.30`
  - 본문 줄간격 `line-height: 1.55`, 숫자 정렬 `font-variant-numeric: tabular-nums`
  - 강조어(`*단어*`): 밝은 카드에서는 하단 42% 소프트 형광펜, 어두운 카드에서는 밝은 포인트 컬러

---

## 4. 서피스 & 깊이감 (Surface & Elevation)

- **Light Elevated Card**: `#FFFFFF` 바탕 + `1px solid rgba(36, 40, 43, 0.08)` + `box-shadow: 0 12px 30px rgba(36, 40, 43, 0.06)`
- **Dark Glass Card**: `rgba(255, 255, 255, 0.07)` + `1px solid rgba(255, 255, 255, 0.14)` + 은은한 상단 방사형 광원(`radial-gradient`)
- **아이콘 규칙**: 원색 이모지를 UI 장식으로 사용하지 않고, `1.8px` 균일 선 두께의 단색 벡터 아이콘(앱: Material Rounded/Outlined, 카드: 인라인 Lucide SVG)으로 통일.

---

## 5. 규격 및 12종 아키타입

### 지원 비율 (폭 `1080px` 고정)
- **4:5 세로 (인스타 기본)**: `1080 × 1350px`
- **3:4 세로**: `1080 × 1440px`
- **1:1 정사각**: `1080 × 1080px`
- **9:16 세로 (쇼츠/릴스)**: `1080 × 1920px` (상단 안전 여백 `120px`, 하단 UI 가림 영역 `240px` + 자막 띠 `250px` 준수)

### 12종 슬라이드 아키타입
1. `cover`: 풀블리드 배경 사진 + 다크 스크림 + 대형 타이틀 + 리드/요약
2. `body` / `single`: 텍스트 중심(포인트 바 + 큰 본문) 또는 사진 비율에 따른 좌우/상하 적응 배치
3. `checklist`: 인라인 체크 SVG 배지가 있는 부유 화이트 카드 목록
4. `steps` / `numbered` / `howto`: `01, 02, 03` 탭 숫자 배지 + 제목/보조 설명 2단 카드
5. `qa`: `Q` / `A` 원형 배지 + 구분선 기반 질문·답변 카드
6. `quote`: 인용 아이콘 + 강조 문장 + 화자/핵심 메시지
7. `big_number`: 대형 타뷸러 숫자 + 설명 + 하단 실천/근거 항목
8. `comparison_table`: 라운드 헤더가 있는 2~3열 비교표
9. `event_info`: 라벨 뱃지 + 값 2열 안내 행
10. `call_to_action`: 예약·전화·위치·이메일 화이트 행 카드 + 선택적 할인 배지/QR + 하단 코랄 CTA 바
