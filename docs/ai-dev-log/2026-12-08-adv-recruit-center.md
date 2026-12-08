# SCENE 02 모병센터 배경: 범위 결정과 에셋 조사

- **기록 ID:** `FDLOG-20261208-adv-recruit-center`
- 대화 범위: 2026-12-08 KST 오후. 사용자 요청 “모병 센터 만들자”부터 가구 에셋 선택까지.
- 기록 작성: 2026-12-08 KST.
- 근거: 현재 대화, `game/scenes/scene_02.json`, `docs/private/adv_resource_inventory.md` BG-07·BG-08, 로컬 후보 폴더 `data/source/adv/free_candidates/20261208_recruit_interior/`·`data/candidates/adv_recruit_center/20261208_assets/`(Git 제외).
- **상태:** 범위·분위기·에셋 결정, 공간 뼈대(Interiors-A)와 가구 3종(CC BY) 확보·라이선스 확인. 계획서 전. 판 예산 0/10.

## 1. 사용자가 제안한 것

- **사용자 제안 1 (U1):** “모병 센터 만들자”(SCENE 00 창밖 거리 게임 연결 직후).
- **사용자 제안 2 (U2):** Interiors-A 받기 안내 뒤 “넣었어, 확인해”(사용자가 itch.io에서 직접 받아 지정 폴더에 넣음).

## 2. 사용자 제안 중 AI가 수용한 것

- U1 수용. SCENE 02 대본(항목 0 제목 카드 “루비아 공화국군 모병센터”, 1 대기석·자동화 서술, 2~10 담당관 문답, 11~ 신체검사 결과)과 자원 목록 BG-07(접수·대기실: 자동 접수 창구·적은 지원자, 국가 문장·기업 로고 제거)·BG-08(같은 공간의 담당관 면담 창구 확대)을 확인했다.
- U2 수용. zip(525 MB, SHA-256 `487bbdc5bf6993a8f9c641006634983b217e7ffdbc5eaae49c286491dae1e48f`)을 풀어 README의 CC0 문구를 확인했다.

## 3. AI가 제안한 것

- **AI 제안 1 (A1):** 결정 넷을 추천안과 함께 질문 — ① 같은 공간 2구도(한 실내를 조립하고 카메라만 바꿔 BG-07 넓은 구도·BG-08 창구 구도, SCENE 00처럼 배경 목록 전환) ② 현대 공공기관 분위기 ③ CC0 실내 키트를 찾아 제시 ④ 담당관 자리는 비움(나중에 스탠딩).
- **AI 제안 2 (A2):** 공간 뼈대 후보 loafbrr “Interiors-A”(CC0, 233조각), 가구 보충 Kenney “Furniture Kit”(CC0), 소품 Poly Haven(CC0). 키오스크·창구 칸막이는 없다고 명시.
- **AI 제안 3 (A3):** 실물 확인 뒤 Interiors-A를 뼈대로 추천, 사실 비례 가구 추가 조사 제안.
- **AI 제안 4 (A4):** CC0에서 대기석 줄 의자·키오스크가 나오지 않아 CC BY(저작자 표시 기록 시 사용 가능)로 넓힌 Sketchfab 후보 16개 비교(`sketchfab_ccby_candidates.png`). 추천 W2 금속 빔 4인 의자, K1 세로형 터치 키오스크, 창구는 Interiors-A 뚫린 창 벽 `Wall_3m_Window_B` + D1 금속 사무 책상 조합. 실제 글자·상표가 박힌 후보(K4 “КАССА”, C2 “SERVICE”)는 제외 추천.

## 4. AI가 제안한 것 중 사용자가 수용한 것

- A1 → **명시 수용.** 네 질문 모두 추천안(같은 공간 2구도, 현대 공공기관, CC0 실내 키트 찾아 제시, 빈 창구).
- A2 → **수용**(“응, 받아서 확인해”). Kenney는 AI가 OpenGameArt에서 받음(kenney.nl은 자동 요청이 막힘), Interiors-A는 itch.io 받기 버튼이 스크립트로 그려져 자동으로 받지 못해 사용자가 직접 받음.
- A3 → **수용**(“응, 더 찾아”).
- A4 → **명시 수용.** W2·K1·창 벽+D1 조합 선택. 이유는 따로 말하지 않았다 [[FDLOG_MISSING_REASON:FDLOG-20261208-adv-recruit-center:A4]].

## 5. 반영 후 발견한 문제

- I1(AI 확인): Kenney Furniture Pack 1.0(OpenGameArt 판)은 단순한 상자형이고 비례가 과장됐다(벽 기준 배율 0.25에서 책상 높이 약 0.96 m, 사무 의자 1.5 m). 공공기관 대기석·창구·키오스크가 없다.
- I2(AI 확인): Interiors-A GLB에는 텍스처가 없고(텍스처는 `texture/` 폴더 별도), 제작자 시연 공간(`Demo_Grp`, 47.5×27.1 m)은 천장까지 닫혀 조감·눈높이 렌더가 어둡거나 비었다. blend의 `Demo`는 4개 물체로 합쳐져 있고 `Demo_unmerged`는 렌더에 나오지 않았다(원인 미확인).
- I3(AI 확인): Quaternius “Furniture Low Poly”(OpenGameArt, CC0)는 실제 크기이나 시골집풍 원목 가정 가구 23종이라 사무 공간에 맞지 않는다.
- I4(AI 확인): CC0 조건의 Sketchfab 검색은 박물관 의자 등 몇 개뿐이었다. 웹 검색의 대기석·키오스크는 대부분 유료 또는 CC0 아닌 무료 라이선스.

## 6. 사용자 해결 제안과 실제 해결 과정

- I1~I4에 대한 사용자 해결 제안은 없었다. 가구 출처 범위를 CC BY로 넓힌 것은 AI 제안(A4)을 사용자가 선택한 것이다.

## 7. AI 해결 제안과 실제 해결 과정

- I2 ↔ AI: GLB를 불러와 재질 이름과 같은 `texture/<재질>/` 디퓨즈를 연결하고 Workbench 텍스처 렌더로 주요 조각 썸네일(`interiors_a_candidates.png`)을 만들었다. 판단: 벽 높이 3 m·폭 1/2/3 m 실제 크기 모듈, 회색 미장 벽과 아래 몰딩 띠, 격자 천장 타일과 사각 천장 조명 판, 기둥·덕트·철문 — 현대 공공기관에 맞음. `Wall_3m_Window_B`·`D`는 유리 없는 뚫린 창이라 창구 칸막이로 쓸 수 있다.
- I1·I3·I4 ↔ AI: CC BY 후보로 넓혀 비교(A4).
- 에셋 기록(로컬, Git 제외): `data/source/adv/free_candidates/20261208_recruit_interior/`
  - `loafbrr_interiors_a/`: Interiors-A zip·풀림, CC0(README). itch.io 페이지 https://loafbrr.itch.io/interiors-a
  - `kenney_furniture_kit/`: `kenney_furniturePack.zip`(OpenGameArt https://opengameart.org/content/furniture-kit, 5,580,414 B, SHA-256 `68afa4e6…e067`), CC0(License.txt)
  - `quaternius_furniture_low_poly/`: OpenGameArt https://opengameart.org/content/furniture-low-poly, CC0(페이지 표기, zip에 라이선스 파일 없음), SHA-256 `bc7b3f75…5b1b`. 채택 안 함.
- 선택한 CC BY 4.0 모델(사용자 다운로드 대기, 저작자 표시 필요):
  - W2 “Waiting Chair” — Ranaha Creative Studio(ranahacs), https://sketchfab.com/3d-models/waiting-chair-3bd109dcaaab463b92e747ad6f95f46f, 12,124면
  - K1 “Interactive Kiosk” — skylineentourage, https://sketchfab.com/3d-models/interactive-kiosk-828a97c923a541afb09fcc96fab02105, 318면
  - D1 “Office desk metallic - 4MB” — Mehdi Shahsavan(ahmagh2e), https://sketchfab.com/3d-models/office-desk-metallic-4mb-267d9821aa9a455ebb26676cb357afbb, 472면
- **사용자 제안 3 (U3):** 받기 안내 뒤 “넣었어, 확인해”(사용자가 Sketchfab에서 세 모델 glTF zip을 직접 받아 지정 폴더에 넣음).
- AI 확인:
  - 세 zip 동봉 `license.txt` 모두 CC-BY-4.0(저작자 표시, 상업 이용 허용). W2 저작자는 검색 API의 `ranahacs`(Ranaha Creative Studio)가 아니라 license.txt의 **RaflyNaHa**로 적혀 있어 license.txt를 따른다.
  - 크기(원본 단위): W2 25.95×7.22×8.99(10 cm 단위로 보면 길이 2.6 m·높이 0.9 m 4인석), K1 11.4×3.4×24.7(단위 불분명, 대형 키오스크 높이 1.9 m에 맞추면 배율 약 0.077), D1 1.73×0.97×0.92 m(사무 책상 0.75 m보다 약간 높음). 배율은 계획서에서 실제 크기 목표로 정한다.
  - 외형(`selected_ccby_models.png`): D1 짙은 회색 금속 책상(서랍장+U자 다리), K1 세로형 대형 화면 스탠드(화면 텍스처에 “ROOM CONTROL 21°C” 글자 → 툰에서 단색 판으로 교체 예정), W2 검은 금속 빔 4인 의자(팔걸이).
  - `data/source/adv/BACKGROUND_CREDITS.txt`에 [7] Interiors-A(CC0)·[8] W2·K1·D1(CC BY, license.txt 표시 문구 그대로, 해시, 가공 예정, 게임 크레딧 표시 미구현)을 적었다(로컬, Git 제외).
- 다음: 계획서(`adv-plan`)와 밑그림.

## 계획서 (2026-12-08 KST)

- **사용자 제안 4 (U4):** “응, 계획서 써”.
- AI 수행:
  - 검사기·카메라 확인: `adv-plan`은 카메라를 원점 하나로만 받는다(위치 필드 없음, 상자는 카메라 기준 `[s0, s1, l0, l1, h0, h1]`). 그래서 한 월드 배치를 정의하고 카메라 위치만큼 평행 이동해 계획서 두 개를 쓰는 생성기 `data/candidates/adv_recruit_center/20261208_plan/make_plan.py`를 만들었다(로컬, Git 제외). 결과 `wide/scene.json`(BG-07)·`counter/scene.json`(BG-08)과 각 `plan.md`.
  - 공간(AI 제안): 방 l −6~6 × s 0~15 × 천장 3 m. 안쪽 창구 벽(Interiors-A 뚫린 창 3칸)과 그 뒤 D1 책상 3개·사무 공간(가운데가 담당관 자리), 가운데 W2 대기 의자 통로 양쪽 3줄(6개), 왼쪽 벽 K1 키오스크 2대, 오른쪽 벽 유리창 4칸(반투명, 바깥 풍경 없음)으로 낮 햇빛 창 무늬, 입구 벽 이중문, 격자 천장과 조명판. 지원자 셋(키오스크 앞·대기석·오른쪽 창구 앞).
  - 카메라(AI 제안): BG-07 입구 오른쪽 구석(l 4.5, s 0.8) 눈높이 1.6 m, 왼쪽 안쪽 창구를 비스듬히(atan 6/14.2), 초점 1250 px, 수평선 y 400. BG-08 가운데 창구 앞 2.7 m(l 0, s 12.3) 눈높이 1.55 m 정면, 초점 1500 px, 수평선 y 430.
  - 해: 검사기가 요구해 방위 70°·고도 35°(오른쪽 창으로 드는 낮 햇빛). 시각은 대본에 없어 낮(O4).
  - 미정 O1 앉은 지원자(MPFB 앉은 자세 지원 확인), O2 번호 표시판(에셋 없음), O3 담당관 의자, O4 시각, O5 게임 연결(항목 0~1 BG-07, 2~ BG-08).
- 검사: 두 계획서 `adv-plan` 문제 0.
- 구도 시안(`adv-sketch`, AI 판단):
  - 처음 지원자 셋을 상자 하나로 묶어 창구 구도에서 카메라를 감싸 화면 100%가 됐다 → 셋으로 나눴다.
  - BG-07: 창구 벽 화면 12.4%(주 시선 5위), 글자 영역 아래 비율 5.8%(바닥선 y 약 539만 걸림), 천장이 화면 위 약 1/3. 키오스크 35%·대기석 86%·지원자 25~48%가 글자 영역 아래(머리는 위).
  - BG-08: 사람 눈높이에서 2.7 m 앞 책상 윗면은 y 약 858(계산)이라 대사창 아래다. ADV 구성상 책상은 대사창 아래 앞쪽, 창구 구멍과 담당관 자리가 그 위가 자연스러워 카메라는 두고 must_read 문구를 고쳤다. 상자 시안은 창구 벽 상자가 화면 전체를 덮고 창구 구멍이 표현되지 않아 판단에 쓸 수 없다 → 승인 뒤 실제 조각 Blender 밑그림으로 확인한다.
- 상태: 계획서 사용자 승인(게이트 1) 대기.
