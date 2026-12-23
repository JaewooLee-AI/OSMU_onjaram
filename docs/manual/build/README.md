# 사용자 설명서 다시 만들기

`docs/manual/온자람_OSMU_사용자설명서.pptx`는 아래 순서로 만들었습니다. 화면이 바뀌면 같은 순서로 다시 만들면 됩니다.

1. **시범 데이터**: `OSMU_DATA_DIR=/tmp/osmu_manual_data python seed_demo.py`
   — 실제 사진·내담자 정보·API 키 없이 시범 글 5개(AI·합성 이미지만)를 만듭니다. 실제 데이터 폴더는 건드리지 않습니다.
   웹 검색 스위치를 켠 화면을 찍으려고 Google 키 자리에 표시용 값(`manual-demo-not-a-real-key`, 실제 키 아님)을 넣고,
   결과 글에는 2026-12-11 실제 검색에서 나온 검색어·출처를 예시로 넣습니다.
   (방 사진은 Stitch가 만든 AI 이미지 `/tmp/edsh/stitch_trust.png`를 썼습니다 — 없으면 `art()`로 만든 그림으로 바꾸세요.)
   글이 많이 쌓인 화면과 모델이 모두 정해진 화면은 데이터 폴더를 복사해 따로 만듭니다:
   `cp -R /tmp/osmu_manual_data /tmp/osmu_manual_more` 뒤 `OSMU_DATA_DIR=/tmp/osmu_manual_more python seed_more.py`.
   (복사한 폴더에 맞게 파일 경로를 고치고, 임시 로고·합성 AI 영상 `/tmp/manual_build/soft.mp4`(FFmpeg 그라데이션, 4초·세로)·소리 없는 완성 영상까지 넣습니다.
   완성 영상 상자의 '목소리 포함' 표시는 캡처용 기록이며 실제 음성은 만들지 않습니다.)
2. **앱 띄우기**: `OSMU_DATA_DIR=/tmp/osmu_manual_more flet run --web --port 8560 flet_app/main.py`,
   첫 화면(모델이 없는 상태의 대시보드)은 `OSMU_DATA_DIR=/tmp/osmu_manual_data flet run --web --port 8561 flet_app/main.py`.
   끌 때는 `flet run`과 그것이 띄운 `main.py`를 모두 끕니다(하나만 끄면 다시 켜집니다).
3. **캡처**: `python cap.py s_steps.json 이름`(Playwright, 1280×860, 1.5배) → `/tmp/manual_build/shots/*.png`. 이름은 `s_steps.json`의 키 25개
   (`result`·`memo`·`studio`·`shapes`·`moving` 등). `01_dashboard`만 8561에서 `[["shot","01_dashboard"]]`로 찍습니다.
   클릭 좌표는 화면 배치 기준이라 화면이 바뀌면 좌표를 고쳐야 합니다. 4~5개씩 함께 돌려도 되지만 **`moving`·`shapes`·`choose`는 하나씩** 돌립니다
   (여러 창이 같은 미리보기 폴더를 지워 그림이 깨집니다). AI를 부르는 [만들기] 버튼은 누르지 않습니다.
   `choose`는 글의 쇼츠 모양을 카드형으로 바꿔 두므로 맨 마지막에 돌립니다.
   동영상 올리기 진행 창이 필요하면 `python cap_upload.py`(지금 설명서에는 쓰지 않음, 좌표는 예전 화면 기준).
4. **그림**: `OSMU_DATA_DIR=/tmp/osmu_manual_more python make_img.py` — 캡처를 `img/*.jpg`로, 시범 글의 카드를 예시 띠로,
   표지 모양·카드 속 사진·쇼츠 두 모양 예시는 시범 글로 새로 그려서(`img/`는 gitignore).
5. **슬라이드**: `NODE_PATH=<pptxgenjs가 설치된 node_modules> SKILL_DIR=<pptx 스킬 폴더> node build.js out.pptx` →
   `python fix_fonts.py out.pptx "Malgun Gothic"` (테마의 한글 글꼴·글자 언어 ko-KR 지정 — 빠지면 일부 환경에서 한글이 안 보임).
6. **확인**: 이 Mac의 LibreOffice는 한글을 그리지 못하므로 PowerPoint로 PDF를 내보내 확인했습니다
   (PowerPoint는 /tmp 파일을 열지 못하므로 저장소 안에 잠깐 복사해서 열고, 확인 뒤 지웁니다).

글꼴은 Windows 기본 '맑은 고딕(Malgun Gothic)'을 씁니다.
