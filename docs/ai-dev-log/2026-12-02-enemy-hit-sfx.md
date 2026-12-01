# 적 피격·Break·착지·파편·Break Assault 효과음

- **기록 ID:** `FDLOG-20261202-enemy-hit-sfx`
- 대화 시각/범위: 2026-12-01 밤~2026-12-02 KST. 개별 발언의 정확한 시각은 모름 [[FDLOG_MISSING_TIME:FDLOG-20261202-enemy-hit-sfx:scope]] — 이 세션 대화에서 아래 검색 단서로 찾는다.
- 기록 작성 시각: 2026-12-02 KST(분 단위 미기록)
- 근거: 이 세션 대화. 검색 단서 “적 피격 SFX를 더 다듬어보자”, “too metal pipish”, “베이스가 없으니 가벼워보여”, “Freesound only”, “Break Assault할 때 SFX 강화”, “반영하고 커밋”. 선행 기록 [미사일 MLRS 효과음](2026-12-01-missile-mlrs-sfx.md).
- 상태: 로컬 bank 연결·자동 검사·게임 믹서 오프라인 녹음 완료. 사용자 청취는 중간 시안 일부만, 직접 플레이 확인 전. 이 기록과 함께 커밋.

## 1. 사용자가 제안한 것

- **U1:** Break·착지·파편 소리를 만들고 적 피격 SFX를 다듬는다(“지금은 너무 그래”). 질문 응답으로 검·총 피격 모두, 가볍고 무게가 없음, “too metal pipish CLANG!”.
- **U2:** “레이어로 만든다면 좋을듯”, 새 CC0 후보 추가.
- **U3:** “베이스가 없으니 가벼워보여”, “More bass”, “BASS”, “베이스도 좀 더 deep하게”.
- **U4:** Red Library가 CC0인지 질문 뒤 “Freesound only”.
- **U5:** 레이어 추가: 미드·하이엔드·리버브, 이후 “중간이랑 high 조금 디테일하게, bass 더 깊게”, “더 레이어 많이 써서 풍성하게”, “레이어나 디테일 더 추가”.
- **U6:** “일단 게임에 넣어봐”, HTML 발표 서버 미리보기에도 반영(서버 재시작은 사용자가 수행).
- **U7:** “Break Assault할 때 SFX 강화”, 이어 “반영하고 커밋”.
- U1~U7의 별도 이유는 직접 밝히지 않음 [[FDLOG_MISSING_REASON:FDLOG-20261202-enemy-hit-sfx:U1-U7]].

## 2. 사용자 제안 중 AI가 수용한 것

- U1 → 수용. 원인은 금속 표적 검 피격이 2.6초 `hit-metal.ogg`(-20 dB까지 1.12초 울림, 디코딩 피크 2.09)만 재생하고 총 금속음도 같은 파일을 쓴 것. 울림을 0.1초 크런치로 줄이고 boom 몸통을 더했다. `EncounterApplication.play_sound`로 Break·카운터 착지·Break Assault 여운·파편에 소리를 연결했다.
- U2 → 수용. 한 파일 합성을 구성음(`imp_*.ogg`)으로 나눠 bank 사건 레이어로 동시 재생한다. 늦게 시작하는 층은 파일 앞 무음으로 맞춘다.
- U3 → 수용. 베이스 전용 층(`imp_sub` → `imp_sub_deep` 52 Hz → `imp_sub_deeper` 44 Hz)과 음량 상향.
- U4 → 수용. Red Library를 피격·파편 재료에서 빼고 녹음자가 Freesound에 직접 CC0로 공개한 Nox_Sound 금속 폴리·SamsterBirdies 고철 낙하를 썼다. JeffPearson metal-impact는 1.8초 울림이라 미사용.
- U5 → 수용. 미드 크런치(2단), 하이 디테일(파편 반짝임), 잔향 꼬리·초기 반사, 저중역, 클릭, 짧은 공명, 공기압, punch, 긁힘, 장갑판 덜그럭, 불꽃 지글거림, 에너지 레벨별 음량을 추가했다. `hit_metal` 18레이어.
- U6 → 수용. 본편 교전·훈련장·발표 서버가 같은 `movement_config.json`과 로컬 bank를 쓰는 것을 확인했다. 발표 서버는 소리를 브라우저로 보내지 않고 숨긴 게임이 이 PC 스피커로 재생한다.
- U7 → 수용. 전용 사건 `assault_charge`·`assault_windup`·`assault_hit`·`assault_final`·`assault_aftermath`.

## 3. AI가 제안한 것

- **A1 (구현상 판단):** `tail_mix_budgets` 사건명 키에서 한 play 호출의 레이어 전체를 가장 새 소리로 본다. 다층 사건이 자기 레이어를 줄이던 문제를 막는다.
- **A2 (구현상 판단):** `diffuse_tail`에 선택 키 `dry`(기본 1)를 두어 잔향만 있는 레이어를 만든다.
- **A3:** Red Library 권리 단서 기록. “abandonware”는 법적 상태가 아니며 미국의 1923~1946년 발행 녹음은 발행 후 100년 보호라는 일반 정보(법률 자문 아님)와 함께 제시했다.
- **A4 (구현상 판단):** Break Assault 중 기본 검 피격음을 약타 0.8·결정타 0.6으로 낮춰(`play_sword_impact(gain=)`) 전용 층과의 합을 제한한다.

## 4. AI가 제안한 것 중 사용자가 수용한 것

- A3 → 사용자는 위험 회피 쪽(“Freesound only”)을 골랐다.
- A1·A2·A4 → 구현상 판단. 사용자 사전 승인 없음, 결과 청취 승인 전.

## 5. 반영 후 발견한 문제

- **I1:** 1차 한 파일 시안은 150 Hz 아래 비중이 32%로 종전 clang(54%)보다 낮아 가볍게 들렸다(U3).
- **I2:** 레이어·베이스를 더할 때마다 단독 재생·연사·연타에서 클리핑이 생겼다.
- **I3:** Break Assault 전용 층을 더하자 레벨 3 연출 타임라인 클리핑이 180 → 3,310샘플로 늘었다. 변경 전에도 레벨 3 기본 피격음 겹침으로 180샘플이 있었다.

## 6. 사용자 해결 제안과 실제 해결 과정

- I1 ↔ U3: 베이스 상향 요청. 베이스 전용 층을 분리하고 단계적으로 깊게·크게 했다.

## 7. AI 해결 제안과 실제 해결 과정

- I2: 문제 사건만 다른 층 음량을 낮추고 베이스를 유지했다. 최종 클리핑 샘플: `hit_metal` 레벨 1~3·4연타 0, `hit` 레벨 2·3 2(기존 검 타격·둔탁 1.0이 0 dBFS 근처), 총 900·1,800 RPM 0·2, Break·착지 0.
- I3: 전용 층 음량(결정타 ×0.55, 약타 ×0.7)과 A4로 314샘플. 기본 피격음을 0.6으로 더 낮추면 182샘플이지만 약타가 2 dB 작아져 0.8을 택했다. 결정타 -13.0→-11.9 dB(80 Hz 아래 63→71%), 여운 폭발 -15.2→-10.8 dB, 첫 약타 -9.7→-10.7 dB.
- 남은 문제: 실제 장치 청취·직접 플레이, 레이어 증가에 따른 믹서·CPU 비용, 다른 효과음과 동시 발생 시 클리핑은 미검증.

## 확인 상태

- 구현: `encounter_application.py`(play_sound·Break·착지·파편·Break Assault 사건), `movement_audio.py`(play_sword_impact gain), `effects.py`(play_serial), `processing.py`(dry), `sound_preview.py`(`--only impacts`), `movement_config.json`(tail 기준), `impact_sources.json`. 로컬 명세·bank·출력은 `data/`(Git 제외).
- 자동 검사: 효과음·Break Assault·카운터·전투 행동·적 교전·이동 수명주기 테스트 통과. 사건명 기준 레이어 공유·잔향 dry 테스트 추가.
- 게임 로딩 경로: 10개 사건이 참조하는 54개 파일 적재, 경고·누락 없음.
- 커밋: 이 기록과 함께. 업로드 안 함.
