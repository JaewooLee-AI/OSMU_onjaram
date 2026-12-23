// 온자람 OSMU 사용자 설명서 (pptxgenjs, 구조화된 덱: 테마·레이아웃·섹션)
const pptxgen = require("pptxgenjs");
const path = require("path");
const { applyTheme } = require(path.join(process.env.SKILL_DIR, "scripts/apply_theme.js"));

const IMG = (n) => path.join(__dirname, "img", n + ".jpg");
const OUT = process.argv[2] || path.join(__dirname, "온자람_OSMU_사용자설명서.pptx");

const THEME = {
  name: "Onjaram OSMU",
  headFontFace: process.env.QA_FONT || "Malgun Gothic",
  bodyFontFace: process.env.QA_FONT || "Malgun Gothic",
  colors: {
    dk1: "1F2A24", lt1: "FFFFFF", dk2: "26372C", lt2: "F3F6F3",
    accent1: "4A7C59", accent2: "2C4A6F", accent3: "E07A5F", accent4: "F0ECE1",
    accent5: "8FB39A", accent6: "9DB0C8", hlink: "2C4A6F", folHlink: "4A7C59",
  },
};

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.333 x 7.5
pres.title = "온자람 OSMU 사용자 설명서";
pres.author = "주식회사 온자람";
pres.company = "주식회사 온자람";
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
const C = pres.SchemeColor;

const W = 13.333, H = 7.5;
const FOOT = "온자람 OSMU 사용자 설명서";

// ---------- 레이아웃 ----------
pres.defineSlideMaster({
  title: "TITLE",
  background: { color: C.text2 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.8, y: 2.2, w: 11.7, h: 1.6, fontSize: 44, bold: true, color: C.background1, valign: "bottom", align: "left" }, text: "" } },
    { placeholder: { options: { name: "body", type: "body", x: 0.8, y: 3.95, w: 11.7, h: 1.2, fontSize: 20, color: C.accent5, valign: "top" }, text: "" } },
  ],
});
pres.defineSlideMaster({
  title: "SECTION",
  background: { color: C.text2 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 2.3, y: 2.6, w: 10.2, h: 1.2, fontSize: 38, bold: true, color: C.background1, valign: "middle", align: "left" }, text: "" } },
    { placeholder: { options: { name: "body", type: "body", x: 2.3, y: 3.8, w: 10.2, h: 1.2, fontSize: 18, color: C.accent5, valign: "top" }, text: "" } },
  ],
  slideNumber: { x: 12.3, y: 7.0, w: 0.6, h: 0.3, fontSize: 10, color: C.accent5, align: "right" },
});
pres.defineSlideMaster({
  title: "CONTENT",
  background: { color: C.background1 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.5, y: 0.3, w: 12.3, h: 0.7, fontSize: 28, bold: true, color: C.text2, valign: "middle", align: "left", margin: 0 }, text: "" } },
    { placeholder: { options: { name: "body", type: "body", x: 0.5, y: 0.98, w: 12.3, h: 0.45, fontSize: 14, color: C.accent1, valign: "top", margin: 0 }, text: "" } },
    { text: { text: FOOT, options: { x: 0.5, y: 7.05, w: 6, h: 0.3, fontSize: 10, color: "7A877F", margin: 0 } } },
  ],
  slideNumber: { x: 12.3, y: 7.05, w: 0.55, h: 0.3, fontSize: 10, color: "7A877F", align: "right" },
});

let secTitle = "";
function section(title, sub, num) {
  pres.addSection({ title });
  secTitle = title;
  const s = pres.addSlide({ masterName: "SECTION", sectionTitle: secTitle });
  s.addShape(pres.shapes.OVAL, { x: 0.8, y: 2.75, w: 1.2, h: 1.2, fill: { color: C.accent3 }, line: { color: C.accent3 }, objectName: "섹션 번호 원" });
  s.addText(String(num), { x: 0.8, y: 2.75, w: 1.2, h: 1.2, fontSize: 36, bold: true, color: C.background1, align: "center", valign: "middle", isTextBox: true, objectName: "섹션 번호" });
  s.addText(title, { placeholder: "title" });
  s.addText(sub, { placeholder: "body" });
  return s;
}

// ---------- 화면 + 번호 설명 슬라이드 ----------
const SHOT = { x: 0.5, y: 1.55, w: 7.9 };
SHOT.h = SHOT.w * 860 / 1280;              // 5.31
function px(x, y) { return { x: SHOT.x + (x / 1280) * SHOT.w, y: SHOT.y + (y / 860) * SHOT.h }; }

function marker(slide, n, cx, cy) {
  const p = px(cx, cy), r = 0.34;
  slide.addShape(pres.shapes.OVAL, {
    x: p.x - r / 2, y: p.y - r / 2, w: r, h: r, fill: { color: C.accent3 }, line: { color: C.background1, width: 1.5 },
    shadow: { type: "outer", color: "000000", opacity: 0.25, blur: 3, offset: 1, angle: 90 }, objectName: `표시 ${n}`,
  });
  slide.addText(String(n), { x: p.x - r / 2, y: p.y - r / 2, w: r, h: r, fontSize: 12, bold: true, color: C.background1,
    align: "center", valign: "middle", margin: 0, isTextBox: true, objectName: `표시 번호 ${n}` });
}

function shotSlide({ title, sub, shot, items, tip }) {
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: secTitle });
  s.addText(title, { placeholder: "title" });
  s.addText(sub || "", { placeholder: "body" });
  s.addImage({ path: IMG(shot), x: SHOT.x, y: SHOT.y, w: SHOT.w, h: SHOT.h, objectName: "화면 캡처", altText: title + " 화면" });
  s.addShape(pres.shapes.RECTANGLE, { x: SHOT.x, y: SHOT.y, w: SHOT.w, h: SHOT.h, fill: { type: "none" }, line: { color: "C9D3CC", width: 0.75 }, objectName: "캡처 테두리" });
  items.forEach((it, i) => { if (it.at) marker(s, i + 1, it.at[0], it.at[1]); });

  // 오른쪽 설명
  const X = 8.75, Wd = 4.1;
  const tipH = tip ? 0.95 : 0;
  const avail = (SHOT.y + SHOT.h) - SHOT.y - (tip ? tipH + 0.15 : 0);
  const rowH = avail / items.length;
  const dense = items.length + (tip ? 1.5 : 0) > 7;   // 설명이 많으면 글자를 줄여 겹치지 않게
  const HS = dense ? 12.5 : 14, DS = dense ? 10.5 : 12;
  items.forEach((it, i) => {
    const y = SHOT.y + i * rowH;
    s.addShape(pres.shapes.OVAL, { x: X, y: y + 0.03, w: 0.34, h: 0.34, fill: { color: C.accent3 }, line: { color: C.accent3 }, objectName: `설명 번호 원 ${i + 1}` });
    s.addText(String(i + 1), { x: X, y: y + 0.03, w: 0.34, h: 0.34, fontSize: 12, bold: true, color: C.background1, align: "center", valign: "middle", margin: 0, isTextBox: true });
    s.addText([
      { text: it.h, options: { bold: true, fontSize: HS, color: C.text2, breakLine: true } },
      { text: it.d, options: { fontSize: DS, color: "3F4A43" } },
    ], { x: X + 0.45, y: y - 0.02, w: Wd - 0.45, h: rowH, valign: "top", margin: 0, paraSpaceAfter: 2, isTextBox: true, objectName: `설명 ${i + 1}` });
  });
  if (tip) {
    const ty = SHOT.y + SHOT.h - tipH;
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: X, y: ty, w: Wd, h: tipH, rectRadius: 0.08, fill: { color: C.background2 }, line: { color: "D5E0D8", width: 0.75 }, objectName: "도움말 상자" });
    s.addText([{ text: "도움말  ", options: { bold: true, color: C.accent1 } }, { text: tip, options: { color: "3F4A43" } }],
      { x: X + 0.15, y: ty + 0.05, w: Wd - 0.3, h: tipH - 0.1, fontSize: 12, valign: "middle", margin: 0, isTextBox: true, objectName: "도움말" });
  }
  return s;
}

// 화면 두 개 나란히 + 아래 설명 (확인 창 등)
function twoShotSlide({ title, sub, shots }) {
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: secTitle });
  s.addText(title, { placeholder: "title" });
  s.addText(sub || "", { placeholder: "body" });
  const w = 6.0, h = w * 860 / 1280;
  shots.forEach(([img, head, text], i) => {
    const x = 0.5 + i * (w + 0.3);
    s.addImage({ path: IMG(img), x, y: 1.55, w, h, objectName: head + " 화면", altText: head });
    s.addShape(pres.shapes.RECTANGLE, { x, y: 1.55, w, h, fill: { type: "none" }, line: { color: "C9D3CC", width: 0.75 } });
    s.addText([{ text: head, options: { bold: true, fontSize: 15, color: C.text2, breakLine: true } }, { text, options: { fontSize: 12, color: "3F4A43" } }],
      { x, y: 1.7 + h, w, h: 1.25, valign: "top", margin: 0, isTextBox: true, objectName: head + " 설명" });
  });
  return s;
}

// 카드 격자(제목+설명)
function cardGrid(s, items, { x0 = 0.5, y0 = 1.55, cols = 3, w = 3.95, h = 2.55, gapX = 0.22, gapY = 0.2, fill, ink = C.text2, body = "3F4A43", icon } = {}) {
  items.forEach(([head, text], i) => {
    const x = x0 + (i % cols) * (w + gapX), y = y0 + Math.floor(i / cols) * (h + gapY);
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.1, fill: { color: fill || C.background2 }, line: { color: "D5E0D8", width: 0.75 }, objectName: `상자 ${i + 1}` });
    s.addShape(pres.shapes.OVAL, { x: x + 0.22, y: y + 0.22, w: 0.46, h: 0.46, fill: { color: C.accent3 }, line: { color: C.accent3 }, objectName: `상자 번호 원 ${i + 1}` });
    s.addText(icon ? icon : String(i + 1), { x: x + 0.22, y: y + 0.22, w: 0.46, h: 0.46, fontSize: 15, bold: true, color: C.background1, align: "center", valign: "middle", margin: 0, isTextBox: true });
    s.addText(head, { x: x + 0.82, y: y + 0.2, w: w - 1.0, h: 0.5, fontSize: 16, bold: true, color: ink, valign: "middle", margin: 0, isTextBox: true, objectName: `상자 제목 ${i + 1}` });
    s.addText(text, { x: x + 0.25, y: y + 0.85, w: w - 0.45, h: h - 1.0, fontSize: 12.5, color: body, valign: "top", margin: 0, paraSpaceAfter: 4, isTextBox: true, objectName: `상자 설명 ${i + 1}` });
  });
}

// =============================== 표지 ===============================
pres.addSection({ title: "표지" });
secTitle = "표지";
{
  const s = pres.addSlide({ masterName: "TITLE", sectionTitle: secTitle });
  s.addShape(pres.shapes.OVAL, { x: 9.6, y: -1.2, w: 5, h: 5, fill: { color: C.accent1, transparency: 55 }, line: { color: C.accent1, transparency: 100 }, objectName: "장식 원 1" });
  s.addShape(pres.shapes.OVAL, { x: 11.2, y: 4.6, w: 2.6, h: 2.6, fill: { color: C.accent3, transparency: 20 }, line: { color: C.accent3, transparency: 100 }, objectName: "장식 원 2" });
  s.addText("온자람 OSMU 사용자 설명서", { placeholder: "title" });
  s.addText("메모 한 벌로 블로그 · 카드뉴스 · 쇼츠까지 — 화면 따라 하기", { placeholder: "body" });
  s.addText("주식회사 온자람 · 2026년 12월판 (12월 23일 수정)", { x: 0.8, y: 6.4, w: 8, h: 0.4, fontSize: 14, color: C.accent5, margin: 0, isTextBox: true, objectName: "판 정보" });
}

// =============================== 시작하기 전에 ===============================
pres.addSection({ title: "시작하기 전에" });
secTitle = "시작하기 전에";
{
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: secTitle });
  s.addText("처음에 꼭 해야 할 일", { placeholder: "title" });
  s.addText("왼쪽 '필수'만 끝내면 글을 쓸 수 있습니다. 가운데·오른쪽은 카드·쇼츠를 제대로 쓰려면 해 둘 일입니다", { placeholder: "body" });
  const cols = [
    ["필수 — 이것부터", C.accent3, [
      ["Google API 키 넣고 [적용]", "설정 → 🤖 AI 연결·모델 → 간편 설정. [키 확인하고 모델·가격 불러오기] 뒤 [적용]하면 글쓰기·이미지·음성 모델이 정해집니다."],
      ["대표 전화·이메일·주소 확인", "브랜드 킷 → 회사 공통. 카드·쇼츠 마지막 상담 안내에 그대로 들어갑니다."],
      ["브랜드 킷 팩트 읽어 보기", "가격·회기·인증·연락처는 여기 적힌 것만 글에 씁니다. 틀리거나 지난 값을 고쳐 두세요."],
      ["대시보드 '시작 점검' 확인", "맨 위 빨간 '먼저 준비할 것이 있습니다' 상자가 사라지면 준비 완료."],
    ]],
    ["권장 — 카드·쇼츠를 쓴다면", C.accent1, [
      ["★ 회사 로고를 고화질 PNG로", "브랜드 킷 → 회사 공통 → 회사 로고 → [로고 바꾸기]. 투명 배경 PNG, 가로세로 500px 이상. 작거나 흐린 그림이면 카드·쇼츠에서 뭉개져 보입니다."],
      ["음성 모델 확인", "간편 설정이 함께 정합니다. 없으면 무료 음성으로, 그것도 안 되면 쇼츠를 만들지 않고 원인을 알려 줍니다."],
      ["월 예산·환율", "설정 → 📈 사용량. 70%·90%에서 알려 줍니다."],
      ["배경 음악 넣기", "설정 → 📣 생성 채널. 상업적 사용이 허용된 음원만."],
    ]],
    ["선택 — 필요할 때", C.accent2, [
      ["AI 영상 모델", "쇼츠 표지 장면용 짧은 AI 영상. 간편 설정이 추천하지만 비용이 커서 필요할 때만 씁니다."],
      ["네이버 로그인", "네이버 게시 화면에서 처음 한 번. 이 PC에만 저장됩니다."],
      ["네이버 키워드 API", "설정 → 🔍 네이버 API(기본 꺼짐). 검색량을 재고 싶을 때만."],
      ["웹 검색 기본값", "설정 → 📣 생성 채널. 글마다 켤 수도 있습니다."],
    ]],
  ];
  const cw = 3.98, gap = 0.18;
  cols.forEach(([head, color, rows], c) => {
    const x = 0.5 + c * (cw + gap), y0 = 1.55;
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y: y0, w: cw, h: 0.55, rectRadius: 0.08, fill: { color }, line: { color }, objectName: `${head} 머리` });
    s.addText(head, { x: x + 0.2, y: y0, w: cw - 0.4, h: 0.55, fontSize: 16, bold: true, color: C.background1, valign: "middle", margin: 0, isTextBox: true });
    rows.forEach(([h, d], r) => {
      const y = y0 + 0.7 + r * 1.2;
      const star = h.startsWith("★");
      s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w: cw, h: 1.1, rectRadius: 0.06, fill: { color: star ? "FCEDE7" : C.background2 }, line: { color: star ? C.accent3 : "D5E0D8", width: star ? 1.5 : 0.75 }, objectName: `${head} ${r + 1}` });
      s.addText([{ text: h, options: { bold: true, fontSize: 13.5, color: star ? C.accent3 : C.text2, breakLine: true } }, { text: d, options: { fontSize: 11, color: "3F4A43" } }],
        { x: x + 0.15, y: y + 0.06, w: cw - 0.3, h: 1.0, valign: "top", margin: 0, paraSpaceAfter: 2, isTextBox: true });
    });
  });
}
{
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: secTitle });
  s.addText("꼭 알아야 할 일", { placeholder: "title" });
  s.addText("AI가 빠르게 만들어 주지만, 비용·사실·윤리·동의는 사람이 챙깁니다", { placeholder: "body" });
  cardGrid(s, [
    ["돈이 드는 일은 먼저 묻습니다", "AI 이미지·음성·영상·웹 검색은 비용이 듭니다. 확인 창의 금액은 등록 단가로 계산한 예상치이고, 실제 청구액은 Google AI Studio에서 확인합니다. AI 영상은 720p 6초에 약 $0.42로 가장 비쌉니다."],
    ["AI 초안은 사람이 확인", "숫자·기관 이름·연락처·표현을 읽고 고친 뒤 게시합니다. 네이버 [발행] 버튼은 사람이 직접 누릅니다."],
    ["상담 윤리", "개별 내담자의 나이·시기·상황은 쓰지 않습니다. 치료·완치·효과 보장, 낙인·공포 표현도 쓰지 않습니다. 검수가 잡아 주지만 마지막 확인은 사람이 합니다."],
    ["사진·영상은 동의 받은 것만", "얼굴이 보이는 사람은 게시 동의를 받고, 내담자가 나오는 영상은 쓰지 않습니다. 다른 글에 올린 사진을 다시 쓸 때도 동의를 다시 확인합니다."],
    ["AI로 만든 것은 밝힙니다", "블로그 AI 사진에는 '(AI로 만든 이미지)'가 자동으로 붙습니다. AI 영상이 든 쇼츠를 올릴 때는 유튜브·인스타그램의 'AI로 만든 콘텐츠' 표시를 켭니다."],
    ["데이터는 이 PC에만", "글·사진·API 키(암호화)는 이 PC 데이터 폴더에 있습니다. 다른 PC로 옮길 때는 설정 → 📦 데이터 옮기기. 배경 음악·올린 동영상은 새 PC에서 다시 넣습니다."],
  ]);
}

// 이 앱으로 하는 일
pres.addSection({ title: "한눈에 보기" });
secTitle = "한눈에 보기";
{
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: secTitle });
  s.addText("이 앱으로 하는 일", { placeholder: "title" });
  s.addText("메모와 사진을 한 번 넣으면, 블로그 글을 쓰고 그 글로 카드뉴스와 쇼츠까지 만듭니다", { placeholder: "body" });
  const steps = [
    ["메모·사진", "주제·하고 싶은 말을\n짧게 적고 사진을 올림", C.accent4, C.text2],
    ["블로그 글", "AI가 온자람 말투로 쓰고\n상담 윤리 기준으로 검수", C.accent1, C.background1],
    ["카드뉴스", "글을 4~6장 카드로\n나눠 그림", C.accent1, C.background1],
    ["쇼츠 영상", "카드 내용을 화면에 담고\n음성·음악을 붙임", C.accent1, C.background1],
    ["네이버 게시", "크롬 창에 자동 입력,\n마지막 [발행]만 직접", C.accent2, C.background1],
  ];
  const bw = 2.2, gap = 0.3, x0 = (W - (steps.length * bw + (steps.length - 1) * gap)) / 2, y0 = 2.2;
  steps.forEach(([h, d, fill, ink], i) => {
    const x = x0 + i * (bw + gap);
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y: y0, w: bw, h: 2.4, rectRadius: 0.12, fill: { color: fill }, line: { color: fill }, objectName: `단계 ${i + 1}` });
    s.addText(String(i + 1), { x: x + 0.2, y: y0 + 0.2, w: 0.5, h: 0.5, fontSize: 22, bold: true, color: ink === C.text2 ? C.accent3 : C.accent4, margin: 0, isTextBox: true });
    s.addText([{ text: h, options: { bold: true, fontSize: 20, color: ink, breakLine: true } }, { text: d, options: { fontSize: 13, color: ink } }],
      { x: x + 0.2, y: y0 + 0.8, w: bw - 0.4, h: 1.5, valign: "top", margin: 0, paraSpaceAfter: 6, isTextBox: true });
    if (i < steps.length - 1) s.addShape(pres.shapes.RIGHT_ARROW, { x: x + bw + 0.04, y: y0 + 1.05, w: 0.22, h: 0.3, fill: { color: C.accent3 }, line: { color: C.accent3 }, objectName: `화살표 ${i + 1}` });
  });
  const notes = [
    ["글마다 골라서", "블로그만, 카드뉴스만, 셋 다 — 워크벤치의 '이번에 만들 것'에서 고릅니다."],
    ["비용 확인 먼저", "AI 이미지·음성·영상처럼 비용이 드는 작업은 예상 금액을 보여 주고 물어본 뒤 실행합니다."],
    ["사람이 마지막 확인", "검수 결과·동의 체크를 거치고, 네이버 [발행] 버튼은 사람이 누릅니다."],
  ];
  notes.forEach(([h, d], i) => {
    const x = 0.9 + i * 4.0;
    s.addShape(pres.shapes.OVAL, { x, y: 5.25, w: 0.42, h: 0.42, fill: { color: C.accent3 }, line: { color: C.accent3 }, objectName: `요점 ${i + 1}` });
    s.addText("✓", { x, y: 5.25, w: 0.42, h: 0.42, fontSize: 16, bold: true, color: C.background1, align: "center", valign: "middle", margin: 0, isTextBox: true });
    s.addText([{ text: h, options: { bold: true, fontSize: 15, color: C.text2, breakLine: true } }, { text: d, options: { fontSize: 12, color: "3F4A43" } }],
      { x: x + 0.55, y: 5.2, w: 3.3, h: 1.4, valign: "top", margin: 0, isTextBox: true });
  });
}

shotSlide({
  title: "화면 구성 — 왼쪽 메뉴 7개", sub: "모든 일은 왼쪽 메뉴에서 시작합니다. 메뉴를 옮겨도 지금 작업 중인 글은 그대로 열립니다",
  shot: "01_dashboard",
  items: [
    { at: [90, 110], h: "대시보드", d: "준비 상태·진행 현황·이번 달 AI 비용" },
    { at: [90, 171], h: "워크벤치", d: "메모를 쓰고 블로그 글을 만들고 고치는 곳" },
    { at: [90, 233], h: "카드·쇼츠", d: "카드뉴스를 크게 보며 다듬고 쇼츠 영상 만들기" },
    { at: [90, 294], h: "보관함", d: "지난 글 검색·정리, 이미지 보관함(내 사진·AI 이미지·AI 영상)" },
    { at: [90, 356], h: "브랜드 킷", d: "회사 소개·말투·금기어·로고 등 AI가 따르는 기준" },
    { at: [90, 417], h: "네이버 게시", d: "블로그에 반자동으로 올리기" },
    { at: [90, 478], h: "설정 · 토큰", d: "AI 연결·카드 디자인·사용량·데이터 옮기기" },
  ],
});

// =============================== 1. 준비 ===============================
section("처음 한 번: 준비하기", "AI 연결 → 브랜드 킷 확인 → 기본 생성 대상. 한 번 해 두면 다음부터는 메모만 쓰면 됩니다", 1);

shotSlide({
  title: "AI 연결하기 (Google 키 하나로)", sub: "설정 → 🤖 AI 연결·모델 — 키를 넣으면 쓸 수 있는 모델과 공식 가격을 불러와 추천합니다",
  shot: "19_set_ai",
  items: [
    { at: [135, 228], h: "첫 탭 'AI 연결·모델'", d: "설정 화면의 첫 탭입니다. 다른 탭은 필요할 때만 엽니다." },
    { at: [128, 379], h: "Google API 키 넣기·바꾸기", d: "Google AI Studio에서 받은 키를 붙여 넣습니다. 키는 암호화되어 이 PC에만 저장됩니다." },
    { at: [133, 420], h: "[키 확인하고 모델·가격 불러오기]", d: "글쓰기(기본·고급)·AI 이미지·음성·AI 영상 모델과 공식 가격을 불러와 추천합니다. [적용]을 눌러야 저장됩니다." },
    { at: [345, 498], h: "이미지 모델 성향·해상도", d: "보통은 '가성비 고속'·'1K 경제형'이면 충분합니다." },
    { at: [122, 558], h: "지금 설정 확인", d: "각 기능에 어떤 모델이 지정됐는지 한 줄로 보여 줍니다. '지정 안 됨'이 남았는지 보세요." },
    { at: [250, 658], h: "고급 설정", d: "Claude·GPT를 쓰거나 단가를 직접 넣을 때만 펼칩니다." },
  ],
  tip: "대시보드 맨 위 '먼저 준비할 것이 있습니다' 상자가 사라지면 준비 완료입니다.",
});

shotSlide({
  title: "브랜드 킷 — AI가 따르는 회사 기준", sub: "글마다 이 내용이 AI에 그대로 전달됩니다. 사실(가격·인증·연락처)은 여기 적힌 것만 씁니다",
  shot: "16_brandkit",
  items: [
    { at: [122, 189], h: "킷 목록", d: "공감·회복(B2C)과 전문·신뢰(B2B·B2G) 두 킷이 기본입니다. 글마다 맞는 킷을 고릅니다." },
    { at: [262, 285], h: "새 킷 만들기·복제·이름 변경", d: "새 사업 분야가 생기면 킷을 복제해 고칩니다. 삭제는 '보관'이라 되살릴 수 있습니다." },
    { at: [122, 425], h: "업종·사업 분야", d: "이 킷이 다루는 분야. 키워드 추천과 글의 배경 설명에 쓰입니다." },
    { at: [122, 505], h: "브랜드 페르소나", d: "누구의 목소리로 쓰는지 정합니다." },
    { at: [122, 677], h: "톤앤매너 가이드", d: "말투·문장 길이·금지 표현을 줄마다 하나씩 적습니다." },
  ],
});

shotSlide({
  title: "브랜드 킷 — 핵심 팩트와 저장", sub: "아래로 내리면 핵심 팩트·용어집·키워드·금기어(회사 공통)가 이어집니다",
  shot: "17_brandkit2",
  items: [
    { at: [215, 295], h: "핵심 팩트", d: "가격·회기·연락처·거점 주소처럼 글에 들어가도 되는 사실. 문서에 없는 값은 비워 둡니다." },
    { at: [205, 696], h: "용어집·키워드·금기어", d: "바른 표기와 피할 표현(치료·완치 등)을 정합니다. 금기어는 자동으로 바꿔 씁니다." },
    { h: "두 개의 저장 버튼", d: "[킷 저장]은 이 킷의 값, [회사 공통 저장]은 기업명·연락처·금기어처럼 모든 킷에 쓰는 값입니다." },
    { h: "저장 안 하고 떠나면?", d: "다른 메뉴나 킷으로 가려 할 때 '저장하고 이동 / 저장 안 하고 이동'을 묻습니다." },
  ],
});

shotSlide({
  title: "회사 로고 · 연락처 (회사 공통)", sub: "브랜드 킷을 아래로 내리면 '회사 공통' — 모든 킷의 카드·쇼츠에 쓰입니다",
  shot: "42_bk_logo",
  items: [
    { at: [125, 310], h: "회사 로고", d: "카드 표지·상담 안내 카드, 쇼츠 첫 장면·상담 안내 장면에 들어갑니다(예시 화면은 임시 그림)." },
    { at: [202, 322], h: "[로고 바꾸기] — 고화질 PNG로", d: "투명 배경 PNG, 가로세로 500px 이상. 작은 그림은 뭉개져 보입니다." },
    { at: [405, 322], h: "[로고 빼기]", d: "로고 없이 그립니다. 글마다 끄려면 카드·쇼츠 ①의 '회사 로고'에서." },
    { at: [285, 170], h: "카드뉴스·쇼츠 기본 배색", d: "로고에서 뽑은 초록·크림 배색. 앱 화면 색(브랜드 컬러)과는 따로입니다." },
    { at: [440, 565], h: "대표 전화 · 이메일 · 주소", d: "카드·쇼츠 마지막 상담 안내에 그대로 들어갑니다. 바꾼 뒤에는 [회사 공통 저장]." },
  ],
  tip: "로고를 바꾸면 이미 그린 카드에 '다시 그리기' 안내가 뜹니다. [모두 다시 그리기]를 누르면 새 로고로 바뀝니다.",
});

shotSlide({
  title: "기본 생성 대상 · 쇼츠 길이", sub: "설정 → 📣 생성 채널 — 워크벤치 [만들기]의 처음 상태를 정합니다",
  shot: "22_set_channels",
  items: [
    { at: [200, 309], h: "기본 생성 대상", d: "블로그·카드뉴스·쇼츠 중 평소에 만드는 것을 체크합니다. 글마다 바꿀 수 있습니다." },
    { at: [355, 529], h: "쇼츠 대본 기본 길이", d: "20·30·45·60초. 대본은 카드에서 중요한 문장을 골라 이 길이에 맞춥니다. 30~45초를 권합니다." },
    { at: [298, 605], h: "[기본 생성 대상 저장]", d: "누르면 다음 글부터 적용됩니다." },
    { at: [245, 695], h: "✍️ 블로그 글 품질", d: "아래로 내리면 글 품질 단계마다 쓸 모델을 정합니다(다음 장)." },
  ],
});

shotSlide({
  title: "글 품질 단계 정하기 — 빠르게·꼼꼼하게·고급", sub: "설정 → 📣 생성 채널 → ✍️ 블로그 글 품질. 처음 값 그대로 써도 됩니다",
  shot: "52_set_quality",
  items: [
    { at: [460, 367], h: "새 글의 글 품질", d: "새 글을 시작할 때의 단계. 처음에는 '꼼꼼하게'입니다." },
    { at: [640, 448], h: "단계마다 쓸 모델", d: "'따라가기'는 AI 연결·모델 설정을 따르고, 직접 고르면 그 모델로 고정됩니다." },
    { at: [795, 448], h: "생각한 뒤 쓰기", d: "켜면 더 오래 걸리고 비용이 늘지만 내용이 더 충실해집니다." },
    { at: [470, 588], h: "예상 금액", d: "블로그 초안 한 편 기준입니다. 실제 금액은 글 길이에 따라 달라집니다." },
    { at: [295, 753], h: "[처음 값으로 되돌리기]", d: "바꾼 단계를 모두 처음 상태로 돌립니다." },
  ],
  tip: "쓰는 모델의 서비스 종료일이 45일 안으로 다가오면 여기와 대시보드 '시작 점검'에서 알려 줍니다.",
});

shotSlide({
  title: "웹 검색 기본값 · 쇼츠 배경 음악", sub: "설정 → 📣 생성 채널을 더 내리면 — 바깥 자료와 음악에 대한 처음 값입니다",
  shot: "22b_set_music",
  items: [
    { at: [262, 416], h: "🔎 웹 검색 자료 보강", d: "새 글에서 웹 검색 스위치를 켠 채로 시작할지. 기본은 꺼짐이고, 바꾸면 바로 저장됩니다." },
    { at: [245, 592], h: "🎵 쇼츠 배경 음악", d: "말할 때는 음악이 저절로 작아지고, 앞뒤는 서서히 커지고 작아집니다." },
    { at: [488, 677], h: "기본 배경 음악 · 음악 크기", d: "작게·보통·크게. 쇼츠 화면의 처음 값이 됩니다." },
    { at: [122, 727], h: "[배경 음악 추가]", d: "MP3 등 음원을 넣으면 '내가 넣은 음원'에 목록이 생깁니다." },
    { at: [425, 727], h: "[배경 음악 저장]", d: "고른 음악과 크기를 기본값으로 저장합니다. 더 내리면 인스타 캡션을 함께 쓸지도 정합니다." },
  ],
  tip: "음원은 상업적 사용이 허용된 것만 넣으세요. 이 PC에만 저장되고 데이터 옮기기에는 들어가지 않습니다.",
});

// =============================== 2. 글 만들기 ===============================
section("글 만들기 — 워크벤치", "메모 → [만들기] → 결과 확인 → 고치기 → 게시 대기열", 2);

shotSlide({
  title: "대시보드 — 오늘 할 일 한눈에", sub: "앱을 켜면 처음 나오는 화면입니다. 글을 누르면 워크벤치에서 열립니다",
  shot: "01_dashboard",
  items: [
    { at: [122, 124], h: "시작 점검", d: "빠진 준비를 빨간 상자로 알려 줍니다. 예시는 글쓰기 모델이 빠진 상태." },
    { at: [1081, 122], h: "[설정으로 이동]", d: "고칠 곳으로 바로 갑니다. '선택 기능 상태'를 펼치면 이미지·음성·FFmpeg 등도 보입니다." },
    { at: [122, 250], h: "내 블로그 현황·제안", d: "공개 블로그 글을 가져와 겹치는 주제·시즌 주제를 제안합니다(로그인 불필요)." },
    { at: [240, 397], h: "상태별 개수 — 누르면 걸러 보기", d: "누른 상태의 글만 보입니다. 오른쪽 끝은 이번 달 AI 비용(추정)." },
    { at: [570, 471], h: "진행 보드", d: "소재 대기 → 생성 중 → 초안 완료 → 게시 대기 → 게시 완료." },
    { at: [1235, 535], h: "게시한 글", d: "누르면 네이버 글(주소가 있을 때). 연필은 워크벤치, 그림은 카드·쇼츠." },
  ],
});

shotSlide({
  title: "글이 많아졌을 때의 대시보드", sub: "칸마다 최근 5건만 보여 화면이 길어지지 않습니다. 나머지는 [모두 보기]로 찾습니다",
  shot: "46_dash_many",
  items: [
    { at: [756, 132], h: "상태 카드", d: "예: '게시 대기'를 누르면 대기 중인 글만 최근 15건까지 보입니다. 다시 누르면 전체로." },
    { at: [250, 213], h: "실패한 작업", d: "접혀 있습니다. 누르면 최근 5건이 펼쳐지고 [다시 시도]·[삭제]를 고릅니다." },
    { at: [520, 265], h: "14일 넘게 멈춘 글", d: "손대지 않은 지 14일이 넘은 글 수. [오래된 순으로 보기]를 누르면 보관함에서 모아 봅니다." },
    { at: [700, 641], h: "[모두 보기 (N건)]", d: "그 상태로 걸러진 보관함이 열립니다." },
    { at: [1150, 374], h: "작업 화면으로", d: "게시 완료 글은 아이콘으로 워크벤치·카드·쇼츠를 엽니다." },
  ],
});

twoShotSlide({
  title: "실패한 작업과 멈춘 글 정리하기", sub: "가끔 이 두 줄만 정리해도 목록이 깔끔해집니다",
  shots: [
    ["54_fail_open", "실패한 작업 펼치기", "실패한 이유가 글마다 한 줄로 보입니다. [다시 시도]는 같은 메모로 다시 만들고(AI 비용이 듭니다), [삭제]는 한 번 더 묻습니다. 5건이 넘으면 [실패한 글 모두 보기]로 보관함에서 봅니다."],
    ["49_stale", "14일 넘게 멈춘 글", "오래 멈춘 순서로 나옵니다. 이어서 쓸 글은 [워크벤치]로 열고, 쓰지 않을 글은 오른쪽 끝 더 보기(점 세 개)에서 '보관'하세요. 보관은 삭제가 아니라서 다시 꺼낼 수 있습니다."],
  ],
});

shotSlide({
  title: "새 글 시작 — 메모 쓰기", sub: "워크벤치 → [새 콘텐츠]. 짧은 메모만으로도 글을 만들 수 있습니다",
  shot: "05_wb_input",
  items: [
    { at: [1112, 43], h: "[새 콘텐츠] · 작업할 콘텐츠", d: "새 글을 만들거나, 왼쪽 목록에서 최근 글을 고릅니다. 지난 글은 📚 보관함에서 찾습니다." },
    { at: [437, 203], h: "브랜드 킷", d: "이 글의 분야에 맞는 킷을 고릅니다(공감·회복 / 전문·신뢰)." },
    { at: [640, 250], h: "제목 (선택)", d: "비워 두면 AI가 짓습니다." },
    { at: [640, 367], h: "담당자 메모", d: "주제와 꼭 넣을 내용. 개별 내담자의 나이·시기·상황은 쓰지 않습니다." },
    { at: [213, 465], h: "공지 정보 · 서비스·신청 정보", d: "일시·장소·비용처럼 정확해야 하는 값은 여기 칸에 넣습니다. 본문에 빠지면 알려 줍니다." },
    { at: [208, 541], h: "콘텐츠 모드", d: "내용 우선 / 균형(기본) / 노출 우선 — 검색 키워드를 얼마나 넣을지." },
  ],
});

shotSlide({
  title: "글 유형 · 웹 검색 · 글 품질 · 서식", sub: "왼쪽을 아래로 내리면 글의 형식을 정합니다. 왼쪽과 오른쪽은 따로 스크롤됩니다",
  shot: "06_wb_input2",
  items: [
    { at: [195, 240], h: "글 유형", d: "현장 후기 · 칼럼·마음 이야기 · 모집·안내. 고정 인사·소제목 구조·문의 안내가 유형에 맞게 붙습니다." },
    { at: [310, 473], h: "🔎 웹 검색으로 자료 보강", d: "켜면 만들기 전에 구글 검색으로 근거 자료를 찾아 글에 씁니다(선택)." },
    { at: [447, 585], h: "글 품질", d: "빠르게 · 꼼꼼하게(기본) · 고급. 바로 아래에 쓰는 모델과 초안 예상 금액이 나옵니다(다음 장)." },
    { at: [405, 692], h: "원고 서식", d: "굵게·형광·소제목·요약 상자를 얼마나 쓸지. 보통은 '킷 기본'으로 둡니다." },
  ],
  tip: "현장 후기에 사람이 나온 사진을 쓰면, 게시 전에 동의 확인 3항목을 체크해야 [게시]가 켜집니다.",
});

shotSlide({
  title: "글 품질 고르기 — 빠르게 · 꼼꼼하게 · 고급", sub: "글마다 다르게 고를 수 있습니다. 고르면 바로 저장됩니다",
  shot: "51_quality",
  items: [
    { at: [445, 640], h: "빠르게", d: "생각 과정 없이 바로 씁니다. 간단한 안내·공지처럼 내용이 이미 정해진 글에. 초안 약 18원." },
    { at: [445, 688], h: "꼼꼼하게 (기본)", d: "같은 모델이 먼저 생각한 뒤 씁니다. 평소 글은 이대로 두면 됩니다. 초안 약 31원." },
    { at: [445, 736], h: "고급 (중요한 글)", d: "고급 글쓰기 모델을 씁니다. 대표 칼럼·기관 제안처럼 공들일 글에. 초안 약 165원." },
    { h: "어디에 적용되나요?", d: "블로그 초안과 '수정 요청해서 다시 쓰기'에만. 검수·태그·카드뉴스·쇼츠는 그대로입니다." },
  ],
  tip: "금액은 2026년 12월 단가·환율 1,400원 기준 예상치입니다. 고급 모델이 지정되지 않으면 화면에 경고가 나옵니다.",
});

shotSlide({
  title: "웹 검색으로 자료 보강 (선택)", sub: "메모만으로는 글이 일반론에 머물 때 — 최근 통계·공공 제도·심리교육 자료를 찾아 근거로 씁니다",
  shot: "35_web_report",
  items: [
    { h: "켜는 곳", d: "워크벤치 '글 유형' 아래 스위치(글마다). 처음 값은 설정 → 📣 생성 채널." },
    { at: [112, 651], h: "검색어", d: "결과 아래 '컴플라이언스 / SEO 리포트'를 펼치면 보입니다." },
    { at: [250, 720], h: "출처 링크", d: "누르면 원문이 열립니다. 본문의 숫자·기관 이름을 확인하세요." },
    { h: "쓰는 규칙", d: "자료에 있는 사실만, 회사 정보는 브랜드 킷 우선, 다른 상담 기관은 소개하지 않음." },
    { h: "비용", d: "구글 검색은 월 5,000회까지 무료(그 뒤 1,000회당 약 $14). 칼럼 한 편 약 40원." },
  ],
  tip: "출처에 개인 블로그 글이 섞일 수 있으니 게시 전에 꼭 확인하세요.",
});

shotSlide({
  title: "사진을 넣고, 만들 것을 골라 [만들기]", sub: "체크한 것만 만듭니다. 생성은 수십 초가 걸리며, 그동안 다른 메뉴로 가도 됩니다",
  shot: "07_wb_input3",
  items: [
    { at: [490, 224], h: "사진 추가 · 보관함에서 고르기", d: "본문 [IMAGE: …] 자리에 들어가고 카드에도 쓰입니다." },
    { at: [580, 265], h: "동영상 추가", d: "영상은 쇼츠에, 대표 장면 1컷은 블로그 사진으로 씁니다." },
    { at: [365, 369], h: "사진 자리를 AI 이미지로 채우기", d: "글을 만든 뒤에 켜집니다(비용 확인 후)." },
    { at: [218, 456], h: "이번에 만들 것", d: "블로그(+인스타 캡션) · 카드뉴스 · 쇼츠 대본." },
    { at: [355, 644], h: "카드뉴스는 1장만", d: "요약 카드 한 장만 만들 때 켭니다." },
    { at: [122, 728], h: "[저장]", d: "메모·설정만 저장합니다(만들지 않음)." },
    { at: [648, 728], h: "[만들기]", d: "이미 만든 글이면 고친 내용이 바뀐다고 먼저 묻습니다." },
  ],
});

twoShotSlide({
  title: "사진 없이 만들 때 — AI 이미지로 채울까요?", sub: "블로그를 고르고 사진 없이 [만들기]를 누르면 먼저 묻습니다(이미지 모델이 있을 때)",
  shots: [
    ["45_ask_photos", "사진 없이 만들까요?", "[AI 이미지로 채우기]: 글을 쓴 뒤 사진 자리(최대 4곳)를 AI 그림으로 채우고 카드에도 씁니다. 예상 최대 금액이 보입니다. [사진 자리 안내만]: 예전처럼 '사진 자리' 표시만 남깁니다. 현장 후기는 실제 사진을 먼저 올리세요."],
    ["44_ai_img_dialog", "사진 자리 설명 직접 쓰기", "나중에 [사진 자리를 AI 이미지로 채우기]를 눌러도 이 창이 뜹니다. 자리마다 설명을 고쳐 쓰면 그 문장 그대로 그립니다(얼굴·글자 금지 규칙은 항상 붙음). 사진 설명에는 '(AI로 만든 이미지)'가 붙습니다."],
  ],
});

shotSlide({
  title: "AI 그림 느낌 고르기 — 사진 · 일러스트", sub: "AI 이미지를 만들기 전 확인 창의 [그림 느낌]에서 고릅니다(블로그·카드 모두)",
  shot: "55_look_open",
  items: [
    { at: [575, 339], h: "자동 (권장)", d: "글마다 사진과 일러스트를 번갈아, 한 글 안에서는 같은 느낌으로 그립니다." },
    { at: [510, 483], h: "사진 3가지", d: "다큐 사진 · 필름 사진 · 맑은 사진. 실제 현장 사진이 아니므로 후기에는 쓰지 마세요." },
    { at: [560, 723], h: "일러스트 5가지", d: "수채화 · 종이 공예 · 플랫 · 색연필 · 판화. 무거운 주제를 부드럽게 전할 때 좋습니다." },
    { h: "장면은 글에 맞춰 새로", d: "글쓰기 모델이 장소·소재가 겹치지 않게 장면을 정합니다(적은 추가 비용)." },
    { h: "직접 쓴 장면은 그대로", d: "장면 설명을 고쳐 쓰면 그 문장대로 그립니다. '수채화로'처럼 느낌을 적으면 그 말을 따릅니다." },
  ],
  tip: "고른 느낌은 다음 글에도 그대로 남습니다. 다시 섞어 쓰려면 '자동'으로 돌려 두세요.",
});

shotSlide({
  title: "결과 확인 — 게시 전 확인 상자", sub: "다 만들면 결과가 맨 위에 보이고, 메모·설정은 접혀 있습니다",
  shot: "02_wb_result",
  items: [
    { at: [465, 195], h: "[고쳐서 다시 만들기]", d: "접어 둔 메모·설정을 펼칩니다. 사진 추가·AI 이미지도 여기 안에 있습니다." },
    { at: [262, 264], h: "[카드·쇼츠 열기]", d: "같은 글의 카드뉴스·쇼츠 화면으로 바로 갑니다." },
    { at: [255, 367], h: "게시 전 확인", d: "검수·빠진 정보·동의 여부를 한곳에. 회색은 참고, 주황은 고칠 것." },
    { at: [310, 464], h: "네이버 본문 · 인스타 캡션 탭", d: "채널마다 결과를 따로 고칩니다." },
    { at: [640, 600], h: "본문 직접 고치기", d: "**굵게** ==형광== ## 소제목을 써도 됩니다. [IMAGE:] 줄을 옮기면 사진 위치가 바뀝니다." },
    { at: [810, 167], h: "미리보기", d: "고친 내용이 블로그에서 어떻게 보일지 바로 확인합니다." },
  ],
});

shotSlide({
  title: "태그 · 수정 요청 · 게시 대기열", sub: "본문 아래로 내리면 발행 태그와 'AI에게 고쳐 달라고 하기'가 있습니다",
  shot: "04_wb_result3",
  items: [
    { at: [640, 313], h: "발행 태그", d: "네이버에 붙일 태그. 띄어쓰기로 구분합니다." },
    { at: [228, 360], h: "[본문 저장]", d: "직접 고친 본문·태그를 저장합니다. 저장 안 하고 메뉴를 옮기면 물어봅니다." },
    { at: [350, 401], h: "복사해서 직접 붙여넣기", d: "자동 게시를 쓰지 않을 때 서식째 복사합니다." },
    { at: [272, 457], h: "수정 요청해서 다시 쓰기", d: "'도입부를 더 친근하게'처럼 적고 길이(그대로·20% 길게/짧게)를 골라 [수정 반영]." },
    { h: "[네이버 게시 대기열로]", d: "맨 아래 버튼. 고칠 것이 남아 있으면 목록을 보여 주고 한 번 더 묻습니다." },
  ],
});

shotSlide({
  title: "검수를 통과하지 못했을 때", sub: "상담 윤리·표현 검수에서 지적이 나오면 '게시 전 확인'이 주황색으로 바뀝니다",
  shot: "08_wb_fail",
  items: [
    { at: [318, 368], h: "게시 전 확인 — 고칠 것", d: "예: 효과를 단정하는 표현. 지적 내용은 화면 아래 '검수 결과'에 자세히 나옵니다." },
    { at: [640, 579], h: "본문에서 직접 고치기", d: "문장을 고쳐 [본문 저장]하거나, '수정 요청'에 '효과 단정 표현을 빼 줘'처럼 적습니다." },
    { h: "금지 표현 기준", d: "치료·완치·효과 보장, 낙인·공포 표현, 개별 내담자 사례는 쓰지 않습니다(브랜드 킷 금기어·가드레일)." },
    { h: "그래도 대기열에 넣으려면", d: "확인 창에서 [그래도 넣기]를 누를 수 있지만, 게시 전 사람이 꼭 확인합니다." },
  ],
});

// =============================== 3. 카드·쇼츠 ===============================
section("카드뉴스 · 쇼츠", "왼쪽 큰 미리보기를 보며 ①카드 만들기 → ②한 장씩 다듬기 → ③쇼츠 영상", 3);

shotSlide({
  title: "① 카드 기획 — 카드 만들기", sub: "카드·쇼츠 메뉴 — 디자인을 고르고 [카드 만들기]를 한 번 누르면 됩니다",
  shot: "10_studio",
  items: [
    { at: [925, 151], h: "탭 ① 기획 · ② 다듬기 · ③ 쇼츠", d: "오른쪽 세 탭이 작업 순서입니다." },
    { at: [1088, 273], h: "디자인 스타일 빠른 선택", d: "에디토리얼 4종(공감·회복) · 신뢰 리포트 2종(전문·신뢰)." },
    { at: [1177, 394], h: "카드 종류 · 디자인 · 배색 · 카드 크기", d: "종류를 고르면 맞는 디자인이 따라옵니다. 크기는 4:5가 기본." },
    { at: [797, 509], h: "회사 로고", d: "넣기(디자인 기본 자리) · 표지·상담 안내만 · 넣지 않음." },
    { at: [990, 509], h: "[미리보기·디자인 비교]", d: "이 글 내용으로 미리 그려 보고 비교합니다(비용 없음)." },
    { at: [1147, 588], h: "표지 모양 · 카드 속 사진", d: "글마다 표지가 달라 보이게 하고, 사진을 크게 쓸지 정합니다." },
    { at: [738, 706], h: "카드 장수·사진·동영상 → [카드 만들기]", d: "사진은 카드에, 동영상은 쇼츠에. 만들기 버튼은 아래로 내리면 나옵니다." },
  ],
});

// 표지 모양 예시
{
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: secTitle });
  s.addText("표지 모양 · 카드 속 사진", { placeholder: "title" });
  s.addText("① 카드 기획에서 고릅니다. 이미 만든 카드는 바꾼 뒤 [모두 다시 그리기]를 눌러야 반영됩니다", { placeholder: "body" });
  const h = 2.44, w4 = h * 1788 / 540, w2 = h * 884 / 540;
  s.addImage({ path: IMG("cover_styles"), x: 0.5, y: 1.95, w: w4, h, objectName: "표지 모양 네 가지", altText: "사진 가득, 위 글자와 아래 사진, 큰 글자만, 따옴표 표지" });
  s.addImage({ path: IMG("photo_fits"), x: 12.83 - w2, y: 1.95, w: w2, h, objectName: "카드 속 사진 두 가지", altText: "사진 전체 보이기와 꽉 채우기" });
  const cap = (x, w, text) => s.addText(text, { x, y: 1.55, w, h: 0.34, fontSize: 13, bold: true, color: C.text2, align: "center", valign: "middle", margin: 0, isTextBox: true, objectName: "이름 " + text });
  const cw = h * 432 / 540, step = h * 452 / 540;
  ["사진 가득", "위 글자 + 아래 사진", "큰 글자만", "따옴표"].forEach((t, i) => cap(0.5 + i * step, cw, t));
  ["전체 보이기", "꽉 채우기"].forEach((t, i) => cap(12.83 - w2 + i * step, cw, t));
  cardGrid(s, [
    ["표지 모양", "처음 값 '자동'은 최근 글과 겹치지 않게 앞의 세 가지를 돌려 씁니다. '큰 글자만'은 표지에 사진을 쓰지 않습니다."],
    ["'따옴표'는 직접 고를 때만", "실제 내담자의 말로 보일 수 있어 자동에서는 쓰지 않습니다. 내담자의 말이나 사례를 표지에 옮기지 마세요."],
    ["카드 속 사진", "처음 값은 AI 그림은 크게, 내 사진은 전체 보이기. '꽉 채우기'는 가장자리가 잘리니 얼굴이 잘리지 않았는지 확인하세요."],
  ], { y0: 4.65, h: 1.9 });
}

twoShotSlide({
  title: "미리보기·디자인 비교 · 실제 휴대폰 크기", sub: "만들기 전에 모양을 보고 고릅니다 — AI를 쓰지 않아 비용이 들지 않습니다",
  shots: [
    ["39_design_compare", "[미리보기·디자인 비교]", "이 글의 원고·사진으로 고른 디자인을 모두 그리고, 아래에 다른 디자인의 대표 카드 3장을 나란히 보여 줍니다. 마음에 들면 [이 디자인으로]. 문장은 AI가 다듬기 전 상태라 실제 결과와 조금 다릅니다."],
    ["40_phone_view", "📱 실제 휴대폰 크기로 보기", "왼쪽 위 스위치를 켜면 휴대폰 피드 크기(폭 270px)로 보여 줍니다. 여기서 읽히지 않는 글자는 줄이거나 카드를 나누세요."],
  ],
});

shotSlide({
  title: "② 한 장 다듬기", sub: "왼쪽 썸네일에서 카드를 고르고, 오른쪽에서 글자·사진을 고칩니다",
  shot: "11_studio2",
  items: [
    { at: [866, 243], h: "제목 · 내용 · 아래 한 줄", d: "*강조*는 눈에 띄게. 내용은 줄바꿈 = 한 항목." },
    { at: [1060, 415], h: "사진 · [보관함에서 교체]", d: "(자동) · 올린 사진 · 보관함 이미지 · 사진 없음." },
    { at: [743, 464], h: "[이 칸을 AI 이미지로]", d: "이 카드 사진 칸만 AI로 그립니다(비용 확인 후)." },
    { at: [866, 533], h: "AI 그림 장면 (직접 쓰기 · 선택)", d: "쓰면 그 문장 그대로 그립니다(얼굴·글자 금지는 항상)." },
    { at: [866, 656], h: "말로 고치기", d: "'제목을 더 짧게'처럼 적고 [요청 실행]." },
    { at: [912, 760], h: "[지금 다시 그리기] · 바로 다시 그리기", d: "스위치가 켜져 있으면 고친 카드만 저절로 다시 그립니다." },
    { at: [1030, 819], h: "[AI 이미지 N장 한꺼번에]", d: "빈 사진 칸을 한 번에 채웁니다(예상 금액 표시)." },
  ],
});

shotSlide({
  title: "③ 쇼츠 제작 — 모양·음성·음악", sub: "왼쪽이 카드 대신 쇼츠 화면(9:16)으로 바뀝니다. 설정을 바꾸면 화면도 곧 따라 바뀝니다",
  shot: "12_studio3",
  items: [
    { at: [520, 149], h: "완성 영상 상자", d: "목소리까지 든 완성본은 여기서 봅니다." },
    { at: [330, 330], h: "쇼츠 장면 화면 (미리보기)", d: "목소리 없는 화면입니다. 아래에서 장면을 넘깁니다." },
    { at: [995, 249], h: "목표 길이 · 목소리 · 움직임", d: "대본은 30~45초를 목표로 짧게 만듭니다." },
    { at: [1162, 247], h: "[목소리 미리 듣기]", d: "첫 장면만 들어 봅니다(비용이 들면 먼저 알림)." },
    { at: [958, 361], h: "쇼츠 모양", d: "타이포그래픽 · 카드형. 이 글에 맞는 쪽에 '추천'." },
    { at: [843, 410], h: "[쇼츠 모양 비교하고 고르기]", d: "두 모양을 나란히 보고 고릅니다(비용 없음)." },
    { at: [1018, 508], h: "배경 음악 · 음악 크기", d: "설정에서 넣은 음원 중 고릅니다." },
    { at: [752, 603], h: "[카드에서 대본 만들기]", d: "카드를 고친 뒤 다시 누릅니다. AI 다듬기는 처음부터 켜짐." },
  ],
});

shotSlide({
  title: "쇼츠 모양 고르기 — 타이포그래픽 · 카드형", sub: "③ [쇼츠 모양 비교하고 고르기 (비용 없음)] — 이 글의 내용으로 그린 화면을 보고 고릅니다",
  shot: "47_shape_compare",
  items: [
    { at: [516, 176], h: "타이포그래픽", d: "글자가 화면을 채우고 말에 맞춰 바뀝니다. 마음을 전하는 칼럼에 추천." },
    { at: [516, 351], h: "카드형", d: "제목·항목·사진을 한 화면에 모아 보여 줍니다. 일정·비용·방법을 알리는 글, 현장 후기에 추천." },
    { at: [668, 246], h: "[이 모양 선택]", d: "누르면 그 모양으로 완성 영상을 만들지 바로 묻습니다(다음 장)." },
    { at: [655, 285], h: "[크게 보기] · 장면 넘기기", d: "왼쪽 휴대폰 화면에 크게 나옵니다. 글자가 잘 읽히는지 넘겨 보세요." },
    { at: [458, 672], h: "[움직이는 미리보기]", d: "고르기 전에 움직임을 볼 수 있습니다." },
  ],
  tip: "두 모양은 같은 대본을 써서, 모양을 바꿔도 고친 문장이 남습니다. 직접 찍은 동영상을 올리면 '영상 띠'도 나옵니다.",
});

twoShotSlide({
  title: "모양을 골랐으면 → [지금 만들기]", sub: "모양을 고르면 미리보기만 바뀝니다. 완성 영상은 새로 만들어야 바뀝니다",
  shots: [
    ["56_choose_make_zoom", "고르면 바로 묻습니다", "[지금 만들기]를 누르면 완성 영상이 고른 모양으로 바뀝니다. 대본과 목소리가 그대로면 만들어 둔 음성을 다시 써서 음성 비용이 들지 않습니다(창에 표시)."],
    ["57_old_video_zoom", "[나중에]를 누르면 — 노란 상자", "왼쪽 위에 완성 영상이 아직 예전 모양이라고 나옵니다. 준비되면 ['카드형' 모양으로 영상 만들기]를 누르세요. 그 전까지 [예전 영상 보기]는 바꾸기 전 영상입니다."],
  ],
});

twoShotSlide({
  title: "움직이는 미리보기 — 영상을 만들기 전에", sub: "왼쪽 장면 그림 아래 [움직이는 미리보기]를 누를 때만 만듭니다. AI를 쓰지 않아 비용이 없습니다",
  shots: [
    ["48_moving", "만드는 중 — 언제든 [취소]", "진행률이 보이고, [취소]를 누르거나 설정을 바꾸거나 다른 메뉴로 가면 바로 멈춥니다. PC 성능에 따라 걸리는 시간이 다릅니다."],
    ["50_playing", "재생 중 — 글자와 화면의 움직임 확인", "'🔇 미리보기 · 목소리 없음' 표시와 함께 반복해 보여 줍니다. [크게 보기 (목소리 없음)]는 PC 플레이어로 열고, [장면별로 보기]는 멈춘 화면으로 돌아갑니다. 장면 길이는 완성본과 조금 다릅니다."],
  ],
});



shotSlide({
  title: "쇼츠 표지 장면 AI 영상 (선택) · 영상 만들기", sub: "③ 쇼츠 제작을 아래로 내리면 — 첫 장면에만 깔 짧은 세로 영상을 AI로 만들 수 있습니다",
  shot: "36_ai_video",
  items: [
    { at: [884, 490], h: "AI 영상 화질 · 길이", d: "360p/720p(권장)/1080p, 4·6·8초. 720p 6초 약 $0.42." },
    { at: [1125, 490], h: "[표지 장면 AI 영상 (다시) 만들기]", d: "확인 창에서 금액과 그림 느낌을 보고 만듭니다." },
    { at: [866, 553], h: "영상 장면 직접 쓰기 (선택)", d: "쓰면 그 장면 그대로(얼굴 클로즈업·글자·병원 장면은 항상 금지)." },
    { at: [787, 667], h: "[보관함의 AI 영상 쓰기]", d: "예전에 만든 AI 영상을 다시 씁니다 — 비용 없음." },
    { at: [882, 730], h: "[대본 N장면 보기·고치기]", d: "장면마다 문구·내레이션·사진을 고칩니다." },
    { at: [728, 794], h: "[쇼츠 영상 만들기]", d: "음성 비용 확인 뒤 완성본을 만듭니다(몇 분)." },
  ],
  tip: "AI 영상이 든 쇼츠를 올릴 때는 'AI로 만든 콘텐츠' 표시를 켜세요.",
});

shotSlide({
  title: "AI 영상의 그림 느낌", sub: "[표지 장면 AI 영상 만들기]를 누르면 나오는 확인 창 — 여기서 [만들기]를 눌러야 비용이 듭니다",
  shot: "53_video_look",
  items: [
    { at: [850, 320], h: "예상 금액", d: "길이·화질·모델과 1초 단가까지 보여 줍니다." },
    { at: [690, 406], h: "그림 느낌 — 자동", d: "이 글의 카드에 쓴 AI 그림과 같은 느낌으로 만듭니다. 카드에 AI 그림이 없으면 차분한 실사 느낌입니다." },
    { h: "일러스트를 고르면", d: "수채화·종이 공예 같은 손그림 느낌을 유지하고, 그림 속 잎·구름 등이 조금만 움직입니다." },
    { h: "확인할 것", d: "그림체 인물의 얼굴이 나올 수 있습니다. 재생해 보고 맞지 않으면 쓰지 마세요. 다시 만들 때마다 비용이 듭니다." },
  ],
  tip: "이 선택은 블로그·카드 그림의 [그림 느낌]과 따로이며, 창을 열 때마다 '자동'으로 시작합니다.",
});

twoShotSlide({
  title: "만든 AI 영상 다시 쓰기 — 보관함", sub: "한 번 만든 AI 영상은 보관함에 쌓이고, 다른 글의 쇼츠에서 비용 없이 다시 씁니다",
  shots: [
    ["41_vault_ai_video", "보관함 → 이미지 보관함 → 'AI 영상'", "만든 영상이 모입니다. ★ 즐겨찾기, ▶ 재생(PC 플레이어), 연필로 태그·설명, 휴지통은 숨기기/삭제 — 쓰는 글이 있으면 파일은 남깁니다."],
    ["37_vault_video_pick", "③ [보관함의 AI 영상 쓰기]", "넣을 장면을 고르고 영상을 누르면 그 장면에 들어갑니다. 추가 비용 없음, 소리는 쓰지 않습니다. 올린 내 동영상은 글마다 동의를 받은 것이라 이 목록에 나오지 않습니다."],
  ],
});

shotSlide({
  title: "대본과 장면별 사진·동영상 고치기", sub: "③ [대본 N장면 보기·고치기]를 펼치면 장면마다 고칠 수 있습니다",
  shot: "13_studio4",
  items: [
    { at: [887, 397], h: "[대본 N장면 보기·고치기]", d: "누르면 펼쳐지고, 다시 누르면 접힙니다." },
    { at: [873, 483], h: "화면 문장", d: "한 줄에 하나씩, 위에서부터 차례로 나옵니다. *강조*는 눈에 띄게." },
    { at: [873, 540], h: "화면 문장 위 작은 글 (선택)", d: "목록 제목처럼 작게 덧붙이는 글입니다." },
    { at: [873, 598], h: "내레이션", d: "소리 내어 읽는 문장입니다. 화면 문장을 고치면 여기도 같은 내용으로 고칩니다." },
    { at: [873, 659], h: "이 장면의 사진·동영상", d: "자동으로 두거나, 올린 사진·동영상·AI 영상 중에서 고릅니다." },
    { at: [1012, 659], h: "동영상 시작(초)", d: "긴 동영상에서 쓸 부분의 시작 시각입니다." },
  ],
  tip: "대본을 다시 만들면 장면별로 고른 것은 지워지고, AI 표지 영상만 1장면에 다시 붙습니다.",
});

shotSlide({
  title: "디자인 고르기 — 두 가지 계열", sub: "공감·회복은 '온자람 에디토리얼', 전문·신뢰(기관 안내)는 '온자람 신뢰 리포트'",
  shot: "14_studio_report",
  items: [
    { at: [916, 334], h: "신뢰 리포트 (선택된 디자인)", d: "네이비 띠·번호 표 목록·라벨 표. 교육·특강 안내, 상담·신청 절차 카드의 기본값입니다." },
    { at: [136, 202], h: "위 띠의 로고", d: "브랜드 킷에 로고를 올리면 여기 들어갑니다. 없으면 임시 글자 'ONJARAM'이 나옵니다." },
    { h: "[모두 다시 그리기]", d: "로고·연락처·색이 바뀌면 왼쪽 미리보기 위에 버튼이 나옵니다. 누르면 카드를 한 번에 새로 그립니다." },
    { h: "카드 내용 맞춤 배치", d: "내 사진은 자르지 않고 비율대로, AI 그림은 크게. 글이 적으면 글자를 키웁니다." },
    { h: "예전 디자인", d: "숨겨 두었습니다(설정 → '이전 디자인도 보기')." },
  ],
});

// 결과물 예시
{
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: secTitle });
  s.addText("결과물 예시 — 카드뉴스", { placeholder: "title" });
  s.addText("위: 온자람 에디토리얼(공감·회복) · 아래: 온자람 신뢰 리포트(전문·신뢰). 내용에 맞춰 배치한 카드, AI 없이 규칙으로 기획한 예시입니다", { placeholder: "body" });
  const ew = 9.7, eh = ew * 540 / 2240;
  s.addImage({ path: IMG("cards_ed"), x: 0.5, y: 1.6, w: ew, h: eh, objectName: "에디토리얼 카드 예시", altText: "에디토리얼 카드 5장" });
  const rw = ew, rh = eh;
  s.addImage({ path: IMG("cards_rp"), x: 0.5, y: 1.8 + eh, w: rw, h: rh, objectName: "신뢰 리포트 카드 예시", altText: "신뢰 리포트 카드 5장" });
  s.addText([
    { text: "AI 글쓰기 모델을 연결하면", options: { bold: true, color: C.text2, breakLine: true } },
    { text: "카드 문장을 짧고 읽기 좋게 새로 써 줍니다. 위 예시는 블로그 문장을 그대로 나눠 담은 것입니다.", options: { color: "3F4A43" } },
  ], { x: 0.5 + rw + 0.3, y: 1.6, w: 12.3 - rw - 0.3, h: 2 * eh + 0.2, fontSize: 13, valign: "middle", margin: 0, isTextBox: true, objectName: "예시 설명" });
}
{
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: secTitle });
  s.addText("결과물 예시 — 쇼츠 두 모양", { placeholder: "title" });
  s.addText("같은 글·같은 대본을 두 모양으로 그렸습니다. 위: 타이포그래픽 · 아래: 카드형 (AI 없이 규칙으로 만든 예시)", { placeholder: "body" });
  const a = 7.6, ah = a * 596 / 1755;
  s.addImage({ path: IMG("shorts_graphic"), x: 0.5, y: 1.55, w: a, h: ah, objectName: "타이포그래픽 쇼츠 장면", altText: "타이포그래픽 쇼츠 장면 5개" });
  s.addImage({ path: IMG("shorts_card"), x: 0.5, y: 1.7 + ah, w: a, h: ah, objectName: "카드형 쇼츠 장면", altText: "카드형 쇼츠 장면 5개" });
  s.addText([
    { text: "타이포그래픽", options: { bold: true, color: C.text2, breakLine: true } },
    { text: "장면마다 글자 배치와 색이 달라지고, 최근 글과 겹치지 않는 순서로 고릅니다. 추가 그림이나 비용은 없습니다.", options: { color: "3F4A43", breakLine: true } },
    { text: " ", options: { breakLine: true } },
    { text: "카드형", options: { bold: true, color: C.text2, breakLine: true } },
    { text: "내용이 장면 앞부분에 차례로 나타난 뒤 멈춰 읽을 수 있습니다. 세로 사진·영상은 화면 가득, 가로는 제목 아래 창으로 나옵니다.", options: { color: "3F4A43", breakLine: true } },
    { text: " ", options: { breakLine: true } },
    { text: "올리기 전에", options: { bold: true, color: C.text2, breakLine: true } },
    { text: "완성 영상을 휴대폰으로 한 번 재생해 목소리·음악 크기와 글자를 확인하세요.", options: { color: "3F4A43" } },
  ], { x: 8.5, y: 1.6, w: 4.35, h: 2 * ah + 0.1, fontSize: 13, valign: "middle", margin: 0, isTextBox: true, objectName: "쇼츠 설명" });
}

// =============================== 4. 게시·관리 ===============================
section("게시와 관리", "네이버 반자동 게시 → 보관함에서 정리 → 실수 방지 장치", 4);

shotSlide({
  title: "네이버 블로그 반자동 게시", sub: "[지금 게시]를 누르면 크롬 창에 제목·본문·사진이 들어갑니다. [발행]은 그 창에서 직접",
  shot: "18_publish",
  items: [
    { at: [1076, 149], h: "네이버 로그인", d: "처음 한 번 로그인하면 이 PC에 저장됩니다. 언제든 [로그아웃]으로 지울 수 있습니다." },
    { at: [315, 267], h: "게시 대기 · 게시 완료", d: "워크벤치에서 '게시 대기열로' 보낸 글이 여기 모입니다." },
    { at: [305, 421], h: "콘텐츠 보기", d: "올릴 내용을 마지막으로 확인합니다." },
    { at: [133, 520], h: "[지금 게시]", d: "크롬 창이 열리고 자동으로 입력됩니다. 내용을 보고 그 창에서 [발행]." },
    { at: [402, 533], h: "[수동으로 완료]", d: "직접 붙여 넣어 올렸다면 눌러서 정리합니다." },
    { at: [1215, 489], h: "네이버 글 주소", d: "넣어 두면 대시보드·보관함에서 바로 열 수 있습니다." },
  ],
});

shotSlide({
  title: "보관함 — 지난 글 찾기와 정리", sub: "작업 목록에는 최근 15개만 보입니다. 나머지는 여기서 검색합니다",
  shot: "15_library",
  items: [
    { at: [360, 106], h: "콘텐츠 보관함 · 이미지 보관함", d: "글 목록과, 내 사진·AI 이미지·AI 영상을 모은 이미지 보관함을 오갑니다." },
    { at: [935, 170], h: "검색 · 정렬 · 상세 필터", d: "제목·메모·본문에서 찾고, 상태·보관·브랜드 킷·라벨·내용으로 거릅니다." },
    { at: [712, 216], h: "상태 칩", d: "대시보드 칸과 같은 이름으로 거릅니다. '14일 넘게 멈춘 글'도 있습니다." },
    { at: [728, 261], h: "용량", d: "카드 그림·쇼츠 영상·AI 이미지·사진이 차지하는 크기." },
    { at: [1068, 41], h: "30일 지난 글 보관", d: "게시 후 30일 지난 글을 한 번에 '보관'합니다(지우지 않음)." },
    { at: [978, 330], h: "워크벤치 · 카드·쇼츠로 이동", d: "그 글을 바로 엽니다." },
    { at: [1202, 305], h: "⋮ 더 보기", d: "보관 · 라벨 · 용량 정리(카드 PNG·영상만) · 삭제." },
  ],
});

{
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: secTitle });
  s.addText("실수 방지 — 삭제 확인과 저장 안 한 수정", { placeholder: "title" });
  s.addText("되돌릴 수 없는 일은 항상 한 번 더 묻습니다", { placeholder: "body" });
  const w = 6.0, h = w * 860 / 1280;
  [["30_dlg_delete", "글 삭제", "[보관]은 목록에서만 치우고 보관함에서 되살릴 수 있습니다. [삭제]는 되돌릴 수 없으며, 체크하면 그 글의 카드 그림·쇼츠 영상 파일도 함께 지웁니다."],
   ["31_dlg_unsaved", "저장 안 한 수정", "본문·메모·브랜드 킷을 고친 채 다른 메뉴로 가면 고친 곳을 알려 주고 '저장하고 이동 / 저장 안 하고 이동 / 취소'를 묻습니다. 카드·쇼츠의 글자는 자동 저장됩니다."]]
    .forEach(([img, head, text], i) => {
      const x = 0.5 + i * (w + 0.3);
      s.addImage({ path: IMG(img), x, y: 1.55, w, h, objectName: head + " 화면", altText: head + " 확인 창" });
      s.addShape(pres.shapes.RECTANGLE, { x, y: 1.55, w, h, fill: { type: "none" }, line: { color: "C9D3CC", width: 0.75 } });
      s.addText([{ text: head, options: { bold: true, fontSize: 15, color: C.text2, breakLine: true } }, { text, options: { fontSize: 12, color: "3F4A43" } }],
        { x, y: 1.7 + h, w, h: 1.25, valign: "top", margin: 0, isTextBox: true, objectName: head + " 설명" });
    });
}

// =============================== 5. 설정·문제 해결 ===============================
section("설정 더 보기 · 문제 해결", "카드 종류·디자인, 사용량, PC 옮기기, 자주 묻는 질문", 5);

shotSlide({
  title: "카드 종류·디자인 관리", sub: "설정 → 🃏 카드 종류·디자인 — 장 구성과 디자인을 우리 회사에 맞게",
  shot: "21_set_cards",
  items: [
    { at: [190, 339], h: "카드 종류", d: "장 구성·작성 틀·AI 지침을 담은 묶음(공감 사례형·마음 체크리스트형 등)." },
    { at: [998, 413], h: "미리보기", d: "샘플 문구로 실제 모양을 그려 봅니다. 디자인·배색을 바꿔 볼 수 있습니다." },
    { at: [1142, 392], h: "복제해서 수정", d: "내장 종류는 복제한 뒤 고치고, 상태를 '사용'으로 바꾸면 카드·쇼츠 목록에 나옵니다." },
    { at: [1069, 339], h: "JSON 가져오기", d: "다른 PC에서 만든 종류를 파일로 가져옵니다." },
    { h: "이전 디자인도 보기", d: "아래 '디자인' 칸의 스위치. 기본은 꺼져 있어 온자람 디자인만 보입니다." },
  ],
});

shotSlide({
  title: "AI 사용 금액 보기", sub: "설정 → 📈 사용량 — 등록한 단가와 환율로 계산한 예상치입니다",
  shot: "24_set_usage",
  items: [
    { at: [605, 444], h: "오늘 · 이번 달 · 전체 · 글 1건당", d: "실제 청구액은 Google·OpenAI 등 각 콘솔에서 확인하세요." },
    { at: [712, 524], h: "환율 · 월 예산", d: "예산을 넣으면 70%·90%에 이르렀을 때 대시보드·워크벤치에 알려 줍니다(생성을 막지는 않음)." },
    { at: [255, 693], h: "모델별 사용량", d: "어떤 모델에 얼마가 쓰였는지. 단가가 없는 모델은 '단가 미등록'으로 따로 셉니다." },
  ],
});

shotSlide({
  title: "데이터 옮기기 — 다른 PC로", sub: "설정 → 📦 데이터 옮기기 — 세팅과 작업 내용을 .osmu 파일 하나로",
  shot: "25_set_transfer",
  items: [
    { at: [118, 400], h: "옮길 항목 고르기", d: "브랜드 킷·회사 설정·모델 등록·AI 비용 설정·키워드 측정값·제목 이력." },
    { at: [118, 508], h: "API 키 (선택)", d: "체크하면 비밀번호로 암호화해 담습니다. 비밀번호는 파일과 다른 경로로 알려 주세요." },
    { at: [118, 748], h: "작업 내용", d: "글·사진·카드 그림·쇼츠 영상까지. 받는 PC에 없는 글만 더하고, 같은 글은 그대로 둡니다." },
    { at: [118, 796], h: "비밀번호 → 내보내기", d: "받는 PC에서는 같은 탭 아래 [📂 .osmu 파일 열기]로 가져옵니다." },
  ],
  tip: ".osmu 파일과 비밀번호를 함께 가진 사람은 키를 쓸 수 있습니다. 파일은 안전하게 전달하세요.",
});

// 자주 묻는 질문 (두 장, 여섯 개씩)
function faqSlide(title, sub, qa) {
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: secTitle });
  s.addText(title, { placeholder: "title" });
  s.addText(sub, { placeholder: "body" });
  qa.forEach(([q, a], i) => {
    const col = i % 2, row = Math.floor(i / 2);
    const x = 0.5 + col * 6.25, y = 1.55 + row * 1.78;
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w: 6.0, h: 1.62, rectRadius: 0.08, fill: { color: C.background2 }, line: { color: "D5E0D8", width: 0.75 }, objectName: `질문 상자 ${i + 1}` });
    s.addShape(pres.shapes.OVAL, { x: x + 0.2, y: y + 0.2, w: 0.42, h: 0.42, fill: { color: C.accent1 }, line: { color: C.accent1 }, objectName: `질문 표시 ${i + 1}` });
    s.addText("Q", { x: x + 0.2, y: y + 0.2, w: 0.42, h: 0.42, fontSize: 14, bold: true, color: C.background1, align: "center", valign: "middle", margin: 0, isTextBox: true });
    s.addText([{ text: q, options: { bold: true, fontSize: 15, color: C.text2, breakLine: true } }, { text: a, options: { fontSize: 12.5, color: "3F4A43" } }],
      { x: x + 0.8, y: y + 0.18, w: 5.0, h: 1.35, valign: "top", margin: 0, paraSpaceAfter: 4, isTextBox: true, objectName: `질문 ${i + 1}` });
  });
}
faqSlide("자주 묻는 질문 — 글 · 이미지", "막히면 먼저 대시보드 맨 위 '시작 점검'을 보세요", [
  ["[만들기]가 회색이에요", "메모를 한 글자 이상 쓰면 켜집니다. 이미 '생성 중'인 글도 끝날 때까지 꺼져 있습니다."],
  ["글 내용이 너무 일반적이에요", "메모에 꼭 넣을 내용을 더 적고, 글 품질을 '꼼꼼하게'나 '고급'으로 고르세요. 근거 자료가 필요하면 웹 검색도 켭니다."],
  ["AI 이미지가 늘 비슷해요", "[그림 느낌]이 '자동'인지 보세요. 한 가지로 고정돼 있으면 계속 그 느낌으로 나옵니다. 원하는 장면이 있으면 직접 쓰세요."],
  ["AI 이미지·AI 영상 버튼이 꺼져 있어요", "설정 → AI 연결·모델에서 이미지·영상 모델(말로 고치기는 글쓰기 모델)이 지정됐는지 확인합니다."],
  ["웹 검색 스위치가 켜지지 않아요", "Google(Gemini) 키가 있어야 켜집니다. 다른 회사 모델로 글을 써도 검색은 Gemini가 합니다."],
  ["모델 서비스가 종료될 예정이라고 나와요", "설정 → AI 연결·모델에서 [키 확인하고 모델·가격 불러오기] 뒤 [적용]하세요. 글 품질에서 고정해 둔 모델은 생성 채널에서 직접 바꿉니다."],
]);
faqSlide("자주 묻는 질문 — 카드 · 쇼츠 · 관리", "쇼츠는 영상을 만들기 전에 왼쪽 화면과 움직이는 미리보기로 먼저 확인하세요", [
  ["카드 로고가 흐리거나 깨져 보여요", "브랜드 킷 → 회사 공통 → [로고 바꾸기]로 투명 배경 고화질 PNG(500px 이상)를 올리고 [모두 다시 그리기]."],
  ["쇼츠 모양을 바꿨는데 완성 영상이 그대로예요", "모양을 고르면 미리보기만 바뀝니다. [지금 만들기]나 노란 상자의 [… 모양으로 영상 만들기]를 눌러야 완성 영상이 바뀝니다."],
  ["쇼츠 목소리가 없거나 기계음이에요", "미리보기에는 원래 목소리가 없습니다. 음성 모델이 없거나 오류면 무료 음성으로 대신하고, 그것도 안 되면 영상을 만들지 않고 원인을 보여 줍니다. 설정에서 음성 모델을 확인하세요."],
  ["쇼츠가 목표 길이보다 길어요", "예전에 만든 긴 대본일 수 있습니다. [카드에서 대본 만들기]를 다시 누르세요. 그래도 길면 대본 문장을 줄이세요."],
  ["동영상 올리기가 오래 걸려요", "큰 영상은 1분 넘게 걸립니다. 진행 창의 퍼센트를 보며 기다리고, 300MB가 넘으면 잘라서 올리세요."],
  ["작업하던 글이 안 보여요", "대시보드는 칸마다 최근 5건, 작업 목록은 15개만 보입니다. [모두 보기]나 보관함에서 찾으세요(보관한 글은 상세 필터)."],
]);

// 하루 작업 순서
{
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: secTitle });
  s.addText("정리 — 글 한 편 작업 순서", { placeholder: "title" });
  s.addText("익숙해지면 메모부터 게시까지 한 화면 흐름으로 끝납니다", { placeholder: "body" });
  const steps = [
    ["워크벤치 [새 콘텐츠]", "브랜드 킷·글 유형을 고르고 메모를 씁니다. 정확해야 하는 값은 공지·서비스 칸에."],
    ["글 품질 고르고 [만들기]", "평소에는 '꼼꼼하게', 중요한 글은 '고급'. 블로그·카드뉴스·쇼츠 중 필요한 것만 체크합니다."],
    ["게시 전 확인 → 본문 다듬기", "주황 항목을 고치고 [본문 저장]. 필요하면 '수정 요청'."],
    ["카드·쇼츠에서 다듬기", "미리보기로 디자인을 고르고, 카드 글자·사진을 고친 뒤 쇼츠 모양을 고르고 [지금 만들기]."],
    ["게시 대기열 → 네이버 게시", "[지금 게시] 후 크롬 창에서 직접 [발행]. 글 주소를 남겨 둡니다."],
    ["보관함에서 정리", "게시 후 30일 지난 글은 일괄 보관, 14일 넘게 멈춘 글은 이어 쓰거나 보관."],
  ];
  steps.forEach(([h, d], i) => {
    const y = 1.6 + i * 0.88;
    s.addShape(pres.shapes.OVAL, { x: 0.7, y, w: 0.6, h: 0.6, fill: { color: i === 4 ? C.accent2 : C.accent1 }, line: { color: C.background1 }, objectName: `순서 ${i + 1}` });
    s.addText(String(i + 1), { x: 0.7, y, w: 0.6, h: 0.6, fontSize: 18, bold: true, color: C.background1, align: "center", valign: "middle", margin: 0, isTextBox: true });
    s.addText([{ text: h, options: { bold: true, fontSize: 16, color: C.text2, breakLine: true } }, { text: d, options: { fontSize: 13, color: "3F4A43" } }],
      { x: 1.55, y: y - 0.06, w: 7.0, h: 0.8, valign: "middle", margin: 0, isTextBox: true, objectName: `순서 설명 ${i + 1}` });
  });
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 9.0, y: 1.6, w: 3.85, h: 5.15, rectRadius: 0.12, fill: { color: C.text2 }, line: { color: C.text2 }, objectName: "꼭 지킬 것 상자" });
  s.addText([
    { text: "꼭 지킬 것", options: { bold: true, fontSize: 18, color: C.background1, breakLine: true } },
    { text: " ", options: { fontSize: 8, breakLine: true } },
    { text: "개별 내담자의 나이·시기·상황은 쓰지 않습니다", options: { bullet: true, breakLine: true } },
    { text: "치료·완치·효과 보장 표현은 쓰지 않습니다", options: { bullet: true, breakLine: true } },
    { text: "가격·인증·연락처는 브랜드 킷의 사실만", options: { bullet: true, breakLine: true } },
    { text: "사람이 나온 사진은 동의를 확인한 것만", options: { bullet: true, breakLine: true } },
    { text: "[발행]은 사람이 마지막으로 확인하고 누릅니다", options: { bullet: true } },
  ], { x: 9.3, y: 1.85, w: 3.3, h: 4.7, fontSize: 13, color: C.background1, valign: "top", margin: 0, paraSpaceAfter: 8, isTextBox: true, objectName: "꼭 지킬 것" });
}

(async () => {
  await pres.writeFile({ fileName: OUT });
  await applyTheme(OUT, THEME);
  console.log("wrote", OUT);
})();
