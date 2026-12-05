# 이동·전투 효과음

## 훈련장 음량

새 표적을 록온하거나 다른 표적으로 교체하면 로컬 `data/runtime/audio/lock_on_1.wav`를 `lock_on` 사건으로 한 번 재생한다. 같은 표적 유지·록온 해제·일시정지에는 재생하지 않는다. 파일과 사건 설정은 로컬 `data/runtime/audio/user_audio/bank.json`에 둔다.

교전·훈련장 효과음의 동시 재생 상한은 96채널이다. `sound-preview`도 같은 설정을 읽고, `--channels`로 비교할 수 있다.

`samples/sword_movement/movement_config.json`의 `audio.event_gains`와 `audio.sample_gains`를 레이어 게인·전체 음량에 곱한다. 같은 사건의 레이어는 공통 게인을 사용하며 샘플 차이는 선택된 파일에만 적용한다. 지속음의 출력 배율은 이 게인 위에 적용한다. `sound-preview`에서도 같은 훈련장 값을 읽는다.

## 검 금속 피격음

로컬 검 명중음은 Sonniss GDC 2026 번들 재료로 만든 역할별 파일을 bank에서 따로 재생한다. 원본·레시피·가공 음원은 Sonniss 라이선스(v2.0, 게임 내 사용 허용·효과음 파일 배포 금지)에 따라 `data/`에만 두고 공개 저장소에 올리지 않는다.

| 사건 | 레이어 | 용도 |
| --- | --- | --- |
| `hit` | 베이스(무게층) a·b·c 중 무작위 | 일반 표적 |
| `hit_metal` | 베이스 + 검 금속음 a·b·c 각각 무작위 + 파편 | 금속 표적, 궁극기·Break Assault |
| `hit_cut_light`·`hit_cut_heavy` | 써는 소리. 콤보 1~3타 light(−3반음·1.3배), 4타 heavy(−5반음·1.5배) | 콤보 금속 명중 |
| `hit_metal_combo` | 찢김 + 0.06초 지연한 베이스·검 금속음·파편 + 클랭 | 콤보 금속 명중 |

- 콤보 금속 명중 순서: 써는 소리 시작 → 0.04초 써는 소리 피크 → 0.06초 찢김·충격(베이스)·파편 → 0.078초 검 금속음. 금속음을 충격보다 18ms 늦춰 따로 들리게 한다. 지연은 파일 앞 무음으로 둔다. 써는 소리는 피크 앞 0.04초만 남긴다. 써는 소리·찢김·지연 피격음 파일에는 잔향(0.6초, wet 0.25)을 넣는다.
- 클랭: OGA 금속 충돌 10·11(몸통), CpawsMusic Sword 1(어택), OGA metal grit 01(질감)의 피크를 0.045초에 맞춰 섞고 금속음과 같이 0.078초 뒤에 낸다. 클랭 레이어는 `follow_layer: 1`로 금속음 레이어와 같은 순번의 파일을 고른다. a 금속음에는 2.5kHz 로우패스·몸통 피치 0.9배의 둔탁한 클랭, b·c에는 원재료 그대로의 클랭이 붙는다.
- `MovementSoundCues`가 명중한 타격 번호로 써는 소리를 고른다. 세 사건이 bank에 없거나 타격 번호가 없는 직접 호출(궁극기·Break Assault)은 `hit_metal`을 쓴다. `replaces_hit: true`로 금속 명중 시 `hit`를 대신한다.
- 음량: `hit_metal`은 사건 게인 0.75, 콤보 사건은 레이어 음량으로 세 소리 합 피크를 1 아래로 맞춘다. a·b·c 파일 차이는 `audio.sample_gains`로 보정한다. 콤보 금속음 게인은 a 1.0·b 0.7·c 0.77이며, 보통 레벨에서 다섯 소리 합 피크가 1을 넘지 않게 콤보 사건 음량을 0.852배로 맞췄다. 글자가 섞인 조합(예: a 베이스+c 금속음)은 순간 피크가 1을 넘을 수 있다.
- 재생성: `python automate/run.py sound-effects --recipe data/runtime/audio/sword_hit_v3_stems_recipe.json --output data/runtime/audio/sword_hit_v3 --format ogg`, 콤보 파일은 `sword_combo_v1_recipe.json`. 가공 단계(`post`)는 피킹 EQ·필터·리샘플·템포(WSOLA)·피크 기준 자르기·지연·덧씌우기·리미터·잔향·정규화를 지원한다. 이전 bank는 `user_audio/history/bank_before_sword_hit_v3_20261204.json`에 보존한다.
- 확인 상태: 자동 검사와 실제 창 1타 명중의 사건·파일 재생까지 확인했다. 4타 heavy의 실제 창 재생과 사용자 직접 플레이 청취는 확인 전이다.

검 필살기의 타격은 일반 검과 같은 `hit`·`hit_metal` 재생 규칙을 사용한다. 한 프레임에 여러 타격이 발생하면 한 번 묶어 호출하며 음원별 최소 재생 간격도 적용한다. 검 필살기의 마지막 타격 프레임에는 `ultimate_finisher`를 한 번 더 겹친다. 로컬 bank는 `thud.wav`(게인 0.6·재생률 0.72), `hit-metal.ogg`(0.45·0.72), `gun_explosion`(0.18·1.25)을 섞고, 공개 bank는 CC0 음원 세 레이어를 사용한다.

검 필살기 시전 확정에는 기존 시전음을 재생한다. 실제 돌진이 시작되는 프레임에 로컬 뱅크의 `sword_ultimate_dash`로 `sword_ultimate_dash.wav`를 재생한다. 샘플 게인은 0.6이며 원래 재생률을 사용한다.

단발·반복 명중의 믹서 출력은 `python automate/run.py sound-preview --only contact --channels 48 --output output/audio/metal_hit_ogg_20261118`로 기록한다.

## Overdrive 국소 폭발음

`gun_explosion`은 실녹음 층 8개의 에너지 폭발이다. 0.07초 흡입음과 전기 지직 뒤에 샷건 파열·포탄 몸통·전기 충격·붐·저음 타격·유리 파편이 터진다. 몸통은 150Hz~2kHz에 둔다. 원본 구간·음량·재생 설정은 `gun_fire_processing.json`의 `energy_blast`에 있다. 원본은 Sonniss GDC 2026(로컬 전용)과 CC0 녹음이다.

실제 탄환의 폭발 속성에 따라 폭발 VFX 생성 직후 재생하므로 Overdrive 종료 뒤 도착한 탄환도 소리를 낸다. 처치 연출의 `explode`도 같은 사건을 쓴다. 폭발하는 명중은 기본 피탄음·금속음을 겹치지 않는다. 최소 간격은 0.23초이고 터지는 동안 총 발사·꼬리·명중·도탄음을 0.4배로 낮춘다. `follow_rate_multiplier=false`로 Overdrive 전역 피치 배율을 제외한다.

준비: `python automate/run.py gun-fire-audio --connect`. 발사음과 함께 만들고 로컬 bank를 백업한 뒤 연결한다. 종전의 `sound-import --kind gun_explosion` 단일 음원 연결은 이 사건을 덮어쓴다.

## 가드 효과음

자동 가드는 `guard_light`(경감 약타), `guard_heavy`(피해가 `guard_field.heavy_sound_damage` 이상인 경감), `guard_break`(돌파), `guard_restore`(가드가 실제로 돌아온 순간)를 재생한다. 전기 임팩트·금속 몸통을 바탕으로 돌파에는 채찍 파열·저음 붐·유리 파편을, 재가동에는 역재생 전기음과 걸쇠를 쓴다. 층은 한 파일로 합치지 않고 bank의 레이어로 함께 재생한다.

준비: `python automate/run.py guard-audio --connect`. [guard_processing.json](guard_processing.json)을 읽어 `data/runtime/audio/guard_v1/`에 출력하고 로컬 bank를 `history/`에 백업한 뒤 네 사건을 교체한다. 원본은 Sonniss GDC 2026(로컬 전용, 효과음 자체 배포 금지)이며 공개 기본 bank에는 이 사건이 없어 소리를 내지 않는다. 실전 청취는 확인 전이다.

## 피탄음 묶음 구간 추출

`sound-effects`의 `processor: "extract_region"`은 `source`·`start_seconds`·`end_seconds`로 원본 구간을 추출한다. 피치·길이를 보간하지 않으며 `peak`(기본 0.58)·`fade_in_seconds`(기본 0.0005)·`fade_out_seconds`(기본 0.008)만 적용한다. 구간·피크·페이드는 유한값이어야 하며 페이드 합계가 구간 길이를 넘으면 거절한다. 원본 폴더의 `source.json` 출처 검사는 기존 제작과 같다.

일반 탄환의 직격에는 `gun_hit`에서 피탄 6종 중 하나를 기본 레이어 게인 1.05와 파일별 게인, 재생률 변주 ±5%로 재생한다. 사건 최소 간격 0.045초는 900RPM의 모든 직격음을 유지하고, 1,800RPM에서는 절반으로 줄인다. `metal`·`steel` 표적의 직격에는 `gun_hit_metal`을 추가한다. 이 사건은 최소 간격 0.06초로 도탄 4종 중 하나와 `smg-hit-metal.ogg` 바탕을 섞는다. 두 레이어의 기본 게인 0.16·0.8에 사건 게인 0.4를 곱한다. OGG 레이어의 `cooldown_seconds`는 0.55이며 해당 레이어의 실제 재생 시점부터 계산한다. 피탄·도탄은 직전 후보를 제외한다. 도탄은 재생률 변주를 사용하지 않는다.

구간·원본 해시·연결 전 bank는 `data/source/audio/revisions/20261117_smg_impacts_v1/`에 보존한다. GEN_3 도탄 두 구간은 원본부터 잔향이 겹치며 완전한 소스 분리 결과가 아니다. 실제 장치 청취·사용자 음색 승인은 아직 수행하지 않았다.

`python automate/run.py sound-preview --only gun-contact --channels 48 --output output/audio/smg_impacts_game_link`는 게임 재생기로 일반·금속 명중과 900·1,800 RPM의 직격 혼합 WAV를 기록한다. 1,800 RPM은 직격 레이어의 연사 비교다. 실제 Overdrive 폭발음 비교는 `--only gun-explosion`을 사용한다. 게임의 명중 시점은 탄환 충돌로 결정한다.

재생성: `python automate/run.py sound-effects --recipe data/source/audio/revisions/20261117_smg_impacts_v1/processing.json --output data/runtime/audio/user_audio/smg_impacts_v1 --preview output/audio/smg_impacts_v1/all_variations.wav`. 공개 시연에서 이 사용자 제공 원본을 필수 입력으로 사용하지 않는다.

발사음은 [Free Firearm Sound Library](https://github.com/buddingmonkey/FreeFirearmsSFXLibrary)(Still North Media, 미러의 CC0-1.0 표시 기준) 녹음으로 만든다. `python automate/run.py gun-fire-audio --connect`가 [gun_fire_processing.json](gun_fire_processing.json)을 읽어 `data/runtime/audio/gun_fire_v1/`에 출력하고 로컬 bank를 `history/`에 백업한 뒤 교체한다. 기관단총 `gun_fire`는 Swedish K 연사들의 마지막 발 5개를 0.45초씩 잘라 저음·중저음 EQ와 피크 누르기를 적용한 변주다. `gun_fire_tail`은 연사가 끊길 때 한 번 붙는 탄피 소리다. 샷건 `shotgun_fire`는 샷건 세 정을 겹치고 순간 피크를 누른 2개 변주다. 원본과 주소·해시(`source.json`)는 `data/source/audio/sources/free_firearm_library/`에 둔다. 핵심 총성 위에 기관단총은 170Hz 아래만 남긴 펀치 저음·야외 울림·탄피, 샷건은 타격·저역·붐·울림·펌프·탄피 층을 bank의 별도 레이어로 함께 재생한다. 층의 원본·구간·음량은 같은 설정의 `layers`에 있고, 일부는 Sonniss GDC 2026 번들(로컬 전용, 효과음 자체 배포 금지)을 쓴다. `gun_ricochet`은 기관단총 5~11발마다 불규칙하게 섞는 도탄음이다. cedarstudios의 [ricochet](https://freesound.org/people/cedarstudios/sounds/148840/)(CC0) 공개 HQ 미리듣기를 네 구간으로 자른다. 원본은 `python automate/run.py sound-sources --manifest samples/sound_effects/ricochet_sources.json --download`로 받는다. `sound-preview --only gun`으로 기관단총 단발과 900 RPM 연사를 기록한다.

`--regions`에는 원본 범위 안의 겹치지 않는 오름차순 `[시작, 끝]` 목록 JSON을 전달한다. `--event-volume`은 단일 사건의 재생 음량이며 휘두르기 교체에는 사용하지 않는다. 원본 직접 연결과 구간 목록을 함께 사용할 수 없다.

부스트는 `jet_boost.ogg`를 `sound-import --source data/source/audio/sources/jet_boost.ogg --kind boost --start-seconds 0.29 --trim-only --event-volume 0.85`로 추출한다. `--trim-only`는 정규화·끝 페이드 없이 앞 3ms만 페이드한다. 현재 로컬 bank는 부스트 cooldown 0.12초·레이어 재생률 변주 0.015를 유지한다. 기본 import가 사건 설정을 새로 생성하므로 재준비할 때도 로컬 bank의 이 두 값을 유지한다. `sound-preview --only boost`로 3초의 `jet_boost_preview.wav`를 기록한다.

대시 지속 마찰음은 `sound_bank.json`의 `motion.dash_scrape_gain=0.85`를 사용한다. 원래 두 레이어의 비율과 대시 밖의 마찰음·부스트·지속 분사음·자갈은 유지한다.

`python automate/run.py sound-preview --only gun --output output/audio/gun_review`는 게임과 같은 miniaudio 믹서로 단발과 900 RPM 연사·빈 탄창 소리를 WAV에 기록한다. 이 선택 경로는 `gun_fire`·`gun_empty`의 로컬 선택 bank 연결이 필요하다. 오프라인 PCM 출력·클리핑 검사는 실제 장치의 음색·음량 청취와 구분한다.

기관단총 사용자 음원은 `sound-import --kind gun_fire`와 `--kind gun_empty`로 연결한다. 원본의 구간·음량을 유지하려면 `--preserve-source`를 사용한다. 예: `python automate/run.py sound-import --source data/source/audio/sources/moniker_subriquet-gunshot_smg_shot_1-203471.mp3 --kind gun_fire --preserve-source`. 빈 탄창은 `moniker_subriquet-gunshot_smg_loop_end-203470.mp3`와 `--kind gun_empty`를 사용한다. 두 파일은 로컬 사용자 제공 입력이며 공개 CC0 시연의 필수 입력이 아니다. 원본 직접 연결에서는 bank의 파일 별칭이 보존한 MP3를 가리키며 실시간 발사마다 파일을 읽거나 변환하지 않는다.

miniaudio 0.11.24로 공통 음원을 실시간 혼합한다. 샘플은 로딩 때 44.1 kHz 스테레오 PCM으로 한 번 디코딩하고 각 재생이 공유한다. 장치 출력과 WAV 기록은 같은 네이티브 믹서를 사용한다. 믹서 최종 출력에는 스테레오 연동 lookahead 리미터(미리 보기 2ms·한계 0.98·복귀 60ms)가 있어 여러 효과음이 겹쳐 합이 한계를 넘는 순간만 미리 누른다. 한계 아래 소리는 2ms 지연 외에 그대로 통과한다. `automate/audio_engine/mixer.c`를 바꾸면 `python automate/run.py audio-engine`으로 다시 빌드한다. 기본 샘플은 CC0 명시 원본을 사용하며, 사용자가 선택한 음원은 개별 출처와 선택 교체 파일로 관리한다. 원본·가공 WAV·개인 경로가 포함된 결과는 `data/runtime/audio/`에 보존하고 Git에 포함하지 않는다.

## 준비와 실행

Pico2D 1.5.1이 설치된 Python 환경에서 프로젝트 루트 기준으로 실행한다. 원본 다운로드는 인터넷 연결이 필요하다.

```text
python automate/run.py sound-sources --download
python automate/run.py sound-effects
python automate/run.py sound-effects --demo
python automate/run.py sound-effects --only boost_jet
python automate/run.py sound-effects --demo --only boost_jet
python automate/run.py sound-preview --only boost
python automate/run.py sound-preview --only attacks
python tests/sword_movement_test.py --demo
```

`--demo` 음원은 `samples/sound_effects/generated/`에 별도 생성한다. 게임 이미지·모델·사용자 선택 음원이 없어도 CC0 샘플로 실행할 수 있다. `python tests/sword_movement_test.py --mute`로 효과음을 끈다.

사용자가 타수별로 편집한 파일은 `--attack-index`로 1~4타에 직접 지정한다. 편집 원본을 그대로 복사·보존하고 OGG를 직접 적재한다. 구간·음량·시작/끝은 다시 가공하지 않는다. 카운터·필살기의 일반 가져오기는 WAV 변환·짧은 시작/끝 페이드·최대 진폭 정규화를 적용한다.

```text
python automate/run.py sound-import --source data/runtime/audio/sword_combo_1.ogg --kind swing --attack-index 1
python automate/run.py sound-import --source data/runtime/audio/sword_combo_2.ogg --kind swing --attack-index 2
python automate/run.py sound-import --source data/runtime/audio/sword_combo_3.ogg --kind swing --attack-index 3
python automate/run.py sound-import --source data/runtime/audio/sword_combo_4.ogg --kind swing --attack-index 4
python automate/run.py sound-import --source data/source/audio/sources/sword_counter.mp3 --kind counter
python automate/run.py sound-import --source data/source/audio/sources/sword_special.mp3 --kind ultimate
python automate/run.py sound-import --source data/runtime/audio/boost.ogg --kind boost --processing samples/sound_effects/boost_processing.json
python automate/run.py sound-preview
```

`sound-import --source 경로 --inspect`는 원본 길이·해시·0.1초 구간 RMS를 표시한다. 묶음 휘두르기 입력에는 `--kind swing --split`의 무음 분리도 지원한다. `--start-seconds`·`--end-seconds`로 단일 구간을 지정할 수 있다. 타수 지정·무음 분리·구간 지정은 서로 함께 사용하지 않는다.

`sound-preview`는 실제 재생기를 통해 다음 청취 파일과 진폭·누락·변환 시간 보고서를 `output/audio/cc0_review/`에 기록한다. 게임 재생에 필요한 입력이 아니다.

- `levels_1_2_3.wav`: 레벨 1→2→3 순서로 휘두르기·명중.
- `combos_1_2_3_4.wav`: 레벨 1에서 1→2→3→4타 원음 확인.
- `run_scrape_boost.wav`: 발걸음→지속 마찰과 자갈→부스트.
- `counter_ultimate.wav`: 선택 음원이 있을 때 카운터→필살기.

`sound-preview --only mobility --output 출력폴더`는 부스트 한 번과 마찰 지속 재생 13초를 따로 기록한다. 6초 마찰 재료의 반복 경계를 두 번 넘겨 확인한다.

`sound-effects --only 음원명`은 해당 음원만 재생성한다. 레퍼런스 분석용 게임 음원은 공통 제작 입력으로 사용하지 않는다.

`sound-preview --only attacks --output 출력폴더`는 발 디딤과 검 1~4타의 음량 비교용 `attack_steps.wav`를 기록한다. 고정 간격으로 소리를 조합하는 청취 자료이며 실제 발 접지 프레임 검증을 대신하지 않는다.

## 현재 소리 기준

- 대시: 훈련장 사건 게인 0.7(진입·지속 분사). `dash_ignite.wav`의 약 0.34초 상승 가속을 진입 때 한 번 재생한다. 마찰음 위에 `dash_jet.wav`를 독립 루프로 겹치며 재생률 1.8로 높은 분사음을 낸다. 피치와 속도가 함께 변한다. 부스트·준비 중에는 지속 분사를 끄고, 대시 복귀에는 다시 진입음을 재생한다.
- 현재 로컬 명중: [검 금속 피격음](#검-금속-피격음)의 역할별 레이어를 사용한다. 이전 `hit_v1`·`hit_layers_v3`·`heavy_impacts_v2` 조합은 이전 bank 백업과 원본으로 보존한다.
- 로컬 선택 bank에서 이전 `cut_puff.wav`·`blade_stop.wav`·`blade_pipe.wav`·`blade_metal_scrape.wav`는 재생하지 않는다. 원본은 보존한다. 독립 CC0 시연용 기본 bank와 실제 로컬 선택 bank를 구분한다. 헛스윙에는 명중음을 재생하지 않으며 애니메이션의 hit stop을 추가한 것은 아니다.
- 달리기: 낮은 금속 충격의 무게와 흙 발걸음을 혼합한다. 달리기 모션 한 주기에 두 번 발생한다. 실제 발 접지 프레임의 정밀 조정은 남아 있다.
- 일반 검 공격: 각 타격마다 발 디딤을 한 번 재생한다. 달리기와 같은 재료에 음량 배율 0.3을 적용해 희미하게 재생한다. `sound_bank.json`의 `motion.attack_step_phases`는 1~4타의 임시 위상 `[0.18, 0.18, 0.2, 0.18]`이며 원본 모션의 진행률을 사용한다. 활주 대시·부스트 구간은 제외하고 해당 타격이 끝나기 전에 보행으로 돌아와도 뒤늦게 발 소리를 추가하지 않는다. 실제 접지 프레임의 정밀 조정은 남아 있다.
- 쓸림: 눈 밟기 재료를 짧게 겹쳐 만든 고른 스키 마찰과, 고역 공기 재료의 치이익 증기음을 독립 채널에서 동시에 혼합한다. 각각 6초의 연속 재료이며 에너지 공진층은 사용하지 않는다. 시작 0.05초·종료 0.1초만 페이드하며 재료 반복마다 다시 시작하지 않는다. 자갈은 작은 음량의 별도 사건이다. 눈 재료는 마찰 질감용이며 훈련장의 지형을 눈으로 바꾸지 않는다. 여러 지형 재질의 자동 판별은 미연결이다.
- 검: 현재 로컬 선택 bank는 사용자 제공 VARCO AI GEN 1~3을 조합한 0.28~0.41초 후보 8개를 사용한다. 타수마다 서로 다른 두 후보를 선택하고 같은 타수의 직전 선택을 반복하지 않는다. 재생률 변주는 ±2%, 레벨 3 배율은 1.16이다. 3타에는 0.42초 바람층을 유지한다. 원본·이전 Heavy Whoosh·이전 선택 bank는 보존한다. 기본 CC0 도형 시연은 변경하지 않는다.
- 검 휘두르기의 레벨 1은 기본음, 레벨 2는 작은 고역 바람층, 레벨 3은 더 뚜렷한 바람층과 빠른 피치·속도를 사용한다. 수치는 잠정 청취용이다.
- 레벨은 사건 발생 시점에 적용한다. 각 레이어는 독립 채널에서 혼합하며 miniaudio 재생 인스턴스의 피치로 재생속도를 함께 바꾼다. 레벨별 완성 파일이나 런타임 AI 생성은 사용하지 않는다.
- 공개 CC0 시연의 부스트는 준비 종료 시 제트 가속에 저역 충격과 짧은 공기 폭발을 겹친 `boost_jet.wav`를 재생한다. 전체 약 0.8초·peak 0.82의 시험값이다. 실제 로컬 훈련장은 위의 `jet_boost.ogg` 추출 후보를 사용한다. 대시의 높은 지속 분사음과 구분하며 원본·종전 출력은 보존한다.
- `C`는 현재 카운터 표시 시연이 켜질 때, `V`는 에너지 레벨 3에서 필살기 쿨다운이 시작될 때 재생한다. 쿨다운 중 재입력에는 필살기 소리가 나지 않는다. 본편 카운터 판정·필살기 공격 구현을 뜻하지 않는다.
- 일시정지·포커스 상실·메뉴 진입은 소리를 정지한다. 초기화는 사건 중복 상태를 지운다. 오디오 장치·필수 음원 실패 시 경고와 함께 효과음만 비활성화한다.

## 파일 책임

| 경로 | 책임 |
| --- | --- |
| `sources.json` | CC0 원본 페이지·작성자·다운로드 선택 기준 |
| `processing.json` | CC0 공통 음원의 구간·대역·길이·루프·부스트 충격/분사 조립 값 |
| `sound_bank.json` | 사건별 레이어·음량·재생률·변주·재생 간격 |
| `boost_processing.json` | 보존한 종전 선택 부스트 원음의 중심 대역·잡음 억제·시간 포락선 |
| `user_selected_sources.json` | 사용자가 고른 Pixabay 음원의 출처 정보 |
| `data/source/audio/sources/` | 다운로드 원본·출처 페이지·원본 묶음 해시 |
| `data/runtime/audio/training_cc0_v1/` | 가공한 공통 음원. 레벨 구분 없음 |
| `data/runtime/audio/user_audio/` | 선택 원본·해시·분리 구간·가공 음원·선택 교체 bank |
| `ferrial_drive/audio/effects.py` | 원본 적재·채널 혼합·피치·루프·수명 |
| `ferrial_drive/combat/movement_audio.py` | 공격 구간·명중·달리기 위상·마찰·부스트 사건 연결 |

## 출처

CC0 여부는 각 원본 페이지에서 확인한다. 원본 페이지와 해시를 함께 보존한다.

- TinyWorlds / pdsounds.org, [Different steps](https://opengameart.org/content/different-steps-on-wood-stone-leaves-gravel-and-mud), CC0.
- AntumDeluge, [Scrapes](https://opengameart.org/content/scrapes), CC0.
- IgnasD, [Walking on snow sound](https://opengameart.org/content/walking-on-snow-sound), CC0. 대시 마찰 질감 재료.
- pyranostudios, [Air whoosh](https://opengameart.org/content/air-whoosh), CC0.
- BMacZero / Brian MacIntosh, [Mechanical Sounds](https://opengameart.org/content/mechanical-sounds), CC0.
- qubodup, [Jet Turbine Noise.flac](https://freesound.org/people/qubodup/sounds/205581/), CC0. 제트 엔진 시험 녹음이며 페이지에 공개된 HQ MP3 미리듣기 표현을 사용한다. 로그인 다운로드용 FLAC 원본과 구분한다.
- m_cel, [Jet Engine](https://freesound.org/people/m_cel/sounds/534856/), CC0. 공개 HQ MP3를 보존하며 대시 지속 분사와 진입 가속에 사용한다.

검 명중 클랭 재료:

- blacklodgegames, [27 Metal Audio Samples SFX](https://opengameart.org/content/27-metal-audio-samples-sfx), CC0. `dull_metal_collision_10`·`11`, `metal_grit_01`을 가공해 사용.
- "Sword 1.wav" by CpawsMusic (https://freesound.org/people/CpawsMusic/sounds/437116/), licensed under CC BY 3.0 (https://creativecommons.org/licenses/by/3.0/). 가공해 사용. 게임 크레딧(`game/credits.json`)에 표기한다.

총 명중음 재료. 저음 몸통·금속 파열·파편을 별도 레이어로 만들며 명세는 `gun_hit_processing.json`, 생성·연결은 `python automate/run.py gun-hit-audio --connect`다. 결과는 `data/runtime/audio/gun_hit_v1/`, 연결 전 bank는 `user_audio/history/`에 남는다. 금속 명중 사건에는 도탄 층만 남긴다.

- "Low Metal Thud 2.wav" by F.M.Audio (https://freesound.org/s/620830/), CC BY 4.0. 가공해 사용. 게임 크레딧에 표기한다.
- "Large Anvil & Steel Hammer 2.wav" by Benboncan (https://freesound.org/s/103630/), CC BY 4.0. 가공해 사용. 게임 크레딧에 표기한다.
- CC0: Lunardrive 문 닫힘(48980), `metal_impact_low`(850040), SamsterBirdies 고철 낙하(587443), blacklodgegames 금속 샘플. 각 원본의 `source.json`에 페이지와 해시가 있다.

로컬 검 명중음은 [Sonniss GDC 2026 Game Audio Bundle](https://gdc.sonniss.com/) 재료를 사용한다. 라이선스 v2.0은 상업 게임 내 사용을 허용하고 출처 표기를 요구하지 않는다. 원본·가공 음원을 효과음 파일로 배포하는 것과 AI 학습 사용은 금지하므로 `data/`에만 둔다. 사용한 라이브러리·파일 경로와 구간은 로컬 레시피(`data/runtime/audio/sword_*_recipe.json`)에 남긴다.

사용자 선택 원본은 CC0로 표시하지 않는다. [Pixabay Content License](https://pixabay.com/service/license-summary/)를 별도로 따른다. 아래 음원 ID·작성자 연결은 사용자가 제공한 출처 문구를 근거로 하며 개별 작품 페이지 주소는 아직 확인하지 않았다.

- 카운터 `241729`: Sound Effect by [u_fe12rqkbth](https://pixabay.com/ko/users/u_fe12rqkbth-46044709/) from Pixabay.
- 필살기 `40520`, 휘두르기 `7174`: Sound Effect by [freesound_community](https://pixabay.com/ko/users/freesound_community-46691455/) from Pixabay.

사용자 부스트 원본 `jet_boost.ogg`는 개별 출처·라이선스 확인을 기다린다. 다른 음원의 Pixabay/CC0 표기를 적용하지 않는다. 현재 원본·해시·구간 설정은 `data/runtime/audio/user_audio/boost_source.json`, 이전 연결은 `data/source/audio/revisions/`에 보존한다.

필터 수식 참고: Robert Bristow-Johnson / W3C, [Audio EQ Cookbook](https://www.w3.org/TR/audio-eq-cookbook/). 게임 실행에 추가 오디오 패키지를 요구하지 않는다.

CC0 샘플의 자동 검사·창 없는 실행·청취 파일 기록과 사용자 음색 승인은 구분한다. 자동 검사 통과로 실제 스피커의 음량·무게감·모션 동기화를 승인하지 않는다.

`sound-preview --only contact --output 출력폴더`는 헛스윙→기본 명중→금속 명중→3타 바람의 `miss_stop_metal_thrust.wav`와 0.28초 간격 4회 금속 명중의 `metal_hits_repeated.wav`를 기록한다. `--only mobility`의 `dash_boost_comparison.wav`는 대시 진입/지속→부스트 비교다.

금속 완성본은 로컬 `hit_metal` 사건에 `replaces_hit: true`를 지정한다. 이 경우 금속 표적은 완성본만 재생하고 기본 `hit`를 겹치지 않는다. 일반 표적과 공개 기본 레이어 방식은 유지한다. `sound-preview`도 같은 시각의 기본 명중을 제외해 실제 게임과 중복 여부를 맞춘다. 사용자 제공 MP3·OGG는 `files`의 상대 경로로 직접 연결할 수 있으며 파일 변환은 필수가 아니다.

- Anthousai, [hit - metallic - metal pipe 01.wav](https://freesound.org/people/Anthousai/sounds/406556/), CC0. 공개 HQ MP3 표현을 파이프 명중의 재료로 사용한다.
- qubodup, [Short Rusty Metal Scrape](https://freesound.org/people/qubodup/sounds/743259/), CC0. 공개 HQ MP3 표현을 금속 마찰의 재료로 사용한다.

Heavy Whoosh는 `heavy_whoosh_sources.json`·`heavy_whoosh_processing.json`을 사용한다. 다운로드는 `sound-sources --manifest`, 가공은 `sound-effects --recipe`로 별도 명세를 지정한다. 출력은 `data/runtime/audio/user_audio/heavy_whoosh/`에 둔다. 기본 CC0 명세/출력과 섞지 않는다.

## 미사일·이펙트 효과음 시안

미사일 발사·비행 루프·폭발과 샷건·Break·착지·잔해의 CC0 시안이다. 게임 bank에는 아직 연결하지 않았다.

- 원본: `missile_fx_sources.json`. humanoide9000 [meteor flyby](https://freesound.org/people/humanoide9000/sounds/329029/), dpren [SciFi Gun - Mega Charge Cannon](https://freesound.org/people/dpren/sounds/440147/), qubodup [Rocket Boost Engine Loop](https://freesound.org/people/qubodup/sounds/146770/), 모두 CC0. 공개 HQ MP3 미리듣기 표현이다. 기존 `jet_turbine`·`metal_pipe`·`mechanical`도 재료로 사용한다.
- 가공: `missile_fx_processing.json`. `layered_burst`와 루프 가공만 사용한다. charge cannon의 타격 시작은 4.88초 부근이므로 타격층은 4.875초부터 자른다.
- 현재 v2는 v1 대비 모든 레이어·루프의 피치를 0.8배로 낮추고 길이·오프셋·엔벨로프를 1.25배로 늘린다. 필터는 `highpass_hz`·`lowpass_hz`를 `null`로 두어 생략한다. 키를 생략한 종전 레시피는 기존 기본 대역을 유지한다. v1 레시피는 `data/runtime/audio/missile_fx_draft_v1/processing.json`에 보존한다.
- 준비: `python automate/run.py sound-sources --manifest samples/sound_effects/missile_fx_sources.json --download`, `python automate/run.py sound-effects --recipe samples/sound_effects/missile_fx_processing.json --output data/runtime/audio/missile_fx_draft_v2 --format ogg --preview output/audio/missile_fx_draft_v2/all_drafts.wav`.
- 무거운 폭발 v3: `missile_blast_heavy_a`·`_b`는 필터 없이 몸통 0.5배·저역 몸통 0.3배·럼블 약 0.45배로 낮추고 파열음 게인을 0.5로 줄인다. `_lp`는 같은 구조에 몸통·저역 몸통·럼블 레이어만 저역 통과(900/250/400 Hz, B는 1000/250/400 Hz)를 적용한다. `--only`로 네 항목만 `data/runtime/audio/missile_fx_draft_v3/`에 생성하며 청취 파일은 `output/audio/missile_fx_draft_v3/heavy_blasts.wav`다.
- `--format ogg`는 `soundfile`의 Vorbis(품질 0.6)로 저장한다. 기본값은 WAV다. 연속 청취 파일은 WAV로 기록한다.
- 자동 검사(클리핑·시작 지연·루프 이음매·OGG 디코딩)와 실제 청취·사용자 음색 승인은 구분한다. 현재 청취 승인 전이다.

## MLRS 미사일 효과음 시안

후방 미사일은 에너지 무기가 아니라 MLRS형 로켓이다. 에너지 캐논 재료를 쓰지 않고 실녹음 CC0 재료로 만든다.

- 게임 연결: `MissileFlight.update(..., sound=)`가 발사가 있는 간격마다 `missile_launch`, 탄착이 있는 간격마다 `missile_blast`를 한 번 요청한다. 로컬 `data/runtime/audio/user_audio/bank.json`에서 `missile_launch`는 `mlrs_launch_c.ogg`(음량 0.7·최소 간격 0.06초), `missile_blast`는 `mlrs_blast_1~5.ogg` 중 직전 제외 무작위(음량 0.75·최소 간격 0.03초)를 재생한다. 두 사건 모두 Overdrive 전역 피치를 따르지 않으며 재생률 변주는 ±3%다. 공개 시연 bank에는 사건이 없어 소리가 나지 않는다.
- `mlrs_launch_c`는 불꽃놀이 로켓 쉭(게인 0.35)에 felix.blume 다이너마이트 첫 0.25초의 쿵(게인 1.0)을 겹치고 drive 2.0을 적용한다. 쉭만 있는 `_a`는 실제 화면에서 묻혔다.
- 폭발은 화면의 모든 탄착과 맞추기 위해 최소 간격을 0.03초로 두고, 겹침은 `movement_config.json`의 `tail_mix_budgets`로 제한한다. 기준 키가 사건명(`missile_blast`·`missile_launch`, 각 1.0)이면 같은 사건의 서로 다른 변주 파일이 한 기준을 공유한다. 가장 새 소리는 원래 음량을 유지하고 이전 꼬리를 줄인다. 파일명 키는 종전처럼 같은 파일끼리만 묶는다.
- `python automate/run.py sound-preview --only missile --output output/audio/mlrs_game_link_v3`가 게임 믹서로 단발과 연사를 기록한다. 연사 탄착 시각은 실제 `SwapActions`·`MissileFlight`를 60 Hz로 갱신한 40 m 표적의 프레임이다(발사 0·0.1초, 탄착 0.617~0.783초). 현재 설정은 클리핑 0, 폭발 5회 모두 재생이다. 0.12초 간격에서는 탄착 6개 중 2개만 소리가 나 화면과 어긋났다. 다른 효과음과 겹칠 때의 클리핑은 아직 확인하지 않았다.
- 현재 연결 음원은 v3(`data/runtime/audio/mlrs_draft_v3/`): Red Library를 녹음자가 Freesound에 직접 CC0로 공개한 실폭발 녹음으로 교체했다. 폭발 그룹은 최대 0.4초 단기 음량을 약 -7 dB로 맞췄다(피크 상한 -1 dBFS, `mlrs_blast_3`은 상한 때문에 약 2.6 dB 작다). 게임 믹서 녹음: 단발·연사 클리핑 0, 연사 폭발 5회 재생, 연사 피크 -0.1 dBFS.

- 원본: `mlrs_sources.json`. 게임 연결 폭발 재료는 felix.blume [Dynamite explosion in the mountain](https://freesound.org/people/felix.blume/sounds/251401/)(5,300 m 산길 다이너마이트, Schoeps M/S 녹음), sidohzen [Explosion with debris - authentic. 4kg TNT](https://freesound.org/people/sidohzen/sounds/165808/)(캄보디아 지뢰 제거 폭파), Evan Cruder [120527 09 Dynamite 4](https://freesound.org/people/Evan%20Cruder/sounds/160798/)(페루 축제 다이너마이트)다. 모두 녹음자가 Freesound에 CC0로 직접 공개했다. 이전 재료인 Craig Smith [Red Library: Explosions](https://archive.org/details/Red_Library_Explosions)의 WAV 5개(R28-38·R29-59·R09-52·R30-01·R30-12), Kinoton [Firework Single Rocket #1](https://freesound.org/people/Kinoton/sounds/347163/), markedit [Fireworks.wav](https://freesound.org/people/markedit/sounds/158727/). 모두 CC0. Red Library는 1930~40년대 광학 녹음이며 에너지 99%가 약 1.6~2.1 kHz 아래에 있다. **권리 단서:** 할리우드 스튜디오 효과음을 Craig Smith가 디지털화해 [Freesound에 CC0로 직접 공개](https://freesound.org/people/craigsmith/packs/27307/)했지만 원 스튜디오 권리 정리는 명시되지 않았다. 미국의 1923~1946년 발행 녹음은 발행 후 100년 보호이므로 만료 전일 수 있다. 상용 출시 전에는 녹음자가 직접 공개한 음원으로 교체를 검토한다. 현재 게임 연결 음원은 Red Library를 쓰지 않으며, 원본 폴더는 이전 시안 재생성용으로만 보존한다.
- 가공: `mlrs_processing.json`. 폭발은 세 녹음의 단일 폭발 구간을 0.85배(4·5번 0.75·0.78배) 피치 몸통으로, 같은 구간의 0.6배 피치·150 Hz 저역 통과 베이스층(0.8)과 근거리 불꽃놀이의 밝은 파열(77.86·19.91·37.51초, 0.6)을 겹친다. 5번은 TNT 녹음의 8.2~9.9초 저역 파편 울림을 더한다. 최종 혼합에 `drive` 3.0(tanh 소프트 새추레이션)을 적용해 실녹음의 큰 피크 대비 평균 음량 차이를 줄인다. `drive`·필터 `null`을 생략한 종전 레시피는 동작이 같다. `mlrs_blast_1_raw`는 crack 없는 비교본이다. 발사는 Kinoton 로켓 원구간(`_a`), 0.7배 피치(`_b`), 4발 연속 참고본(`_salvo`)이다.
- 준비: `python automate/run.py sound-sources --manifest samples/sound_effects/mlrs_sources.json --download`, `python automate/run.py sound-effects --recipe samples/sound_effects/mlrs_processing.json --output data/runtime/audio/mlrs_draft_v3 --format ogg --preview output/audio/mlrs_draft_v3/all_drafts.wav`.
- 자동 검사(클리핑·시작 지연·대역)와 실제 청취·사용자 음색 승인은 구분한다. 현재 청취 승인 전이다.

## 무거운 적 피격·Break·착지·파편음

금속 파이프 같은 긴 울림을 줄이고 무게를 더한다. 사용자 제공 원본(`hit/` 그룹, 라이선스 미확인)과 CC0 원본을 섞으므로 명세·출력·bank는 로컬에만 둔다.

- 새 CC0 원본: `impact_sources.json`. Nox_Sound [Foley_Impact_Metal_Long_Mono](https://freesound.org/people/Nox_Sound/sounds/569555/)(울림 짧은 금속 폴리), SamsterBirdies [Scrap metal dropping / crashing](https://freesound.org/people/SamsterBirdies/sounds/587443/)(고철 낙하), JeffPearson [metal-impact](https://freesound.org/people/JeffPearson/sounds/850040/)(1.8초 울림·저역 10%로 미사용). 모두 녹음자가 Freesound에 직접 CC0로 공개했다.
- 구성음 명세: `data/source/audio/revisions/20261201_heavy_impacts_v1/processing_layers.json`. 변경 전 bank는 같은 폴더의 `bank_before.json`, 한 파일로 합성한 1차 시안 명세는 `processing.json`.
- 재생성: `python automate/run.py sound-effects --recipe data/source/audio/revisions/20261201_heavy_impacts_v1/processing_layers.json --output data/runtime/audio/user_audio/heavy_impacts_v2 --format ogg`.
- 한 파일로 굽지 않고 구성음(`imp_*.ogg`)을 bank의 사건 레이어로 동시에 재생한다. 레이어마다 음량·재생률 변주를 따로 조정한다. 늦게 시작하는 파편 꼬리·덜그럭은 bank에 지연 기능이 없어 파일 앞 무음(0.08·0.04초)으로 맞춘다. 첫 레이어 음량은 1차 합성본과 같은 혼합이 되도록 `사건 음량 × 레시피 게인 ÷ 합성 피크`로 계산했다.
- 구성음: 검 타격 어택 `imp_sword_crack`, cinematic boom 몸통 `imp_boom`(짧은·긴·착지 길이), 둔탁음 `imp_thud`, 0.1초 금속 크런치 `imp_knock`, 탄 명중 어택 `imp_bullet_1·2`, 금속 틱 `imp_tick`, 장갑 피격 `imp_armor_1~4`(Nox 중간 세기 충격 4회), 고철 충돌 `imp_scrap_crash`·`imp_scrap_hit`, 고철 파편 `imp_scrap_debris_1~3`, 덜그럭 `imp_rattle`(BMacZero CC0), 베이스 전용 `imp_sub`(·`_short`·`_long`, boom 약 0.66배 재생률·저역 통과 140~180 Hz).
- 사건: `hit_metal`(크런치·boom·장갑 피격 무작위·knock·베이스, `replaces_hit` 유지), `hit`(기존 검 타격·둔탁 + boom 0.3·베이스 0.3, 단독 렌더 클리핑 21샘플 때문에 0.4·0.5에서 낮춤), `gun_hit`(탄 명중·짧은 boom·틱·짧은 베이스), `gun_hit_metal`(`imp_knock` 0.3), `break`, `enemy_landing`, `debris`. 종전 `hit-metal.ogg`(2.6초, -20 dB까지 1.12초 울림, 디코딩 피크 2.09)는 `hit_metal`·총 금속음에서 뺐다. 필살기 마무리음은 1차 합성본 `heavy_hit_1`을 쓴다.
- `break`·`enemy_landing`·`debris`는 `EncounterApplication.play_sound`로 Break 발생, 카운터 착지·Break Assault 여운, 돌진·휩쓸림 파편에서 재생한다. bank에 사건이 없으면 착지는 종전 `step` 저속 재생으로 대체한다.
- `tail_mix_budgets`의 사건명 키(`hit_metal`·`gun_hit` 1.0)는 한 번의 재생 호출이 시작한 레이어 전체를 가장 새 소리로 보고 원래 음량을 유지하며, 이전 호출의 꼬리만 줄인다.
- `python automate/run.py sound-preview --only impacts`가 검 금속·총·Break·착지·파편 단발과 0.28초 간격 금속 4연타를 게임 믹서로 기록한다.
- 게임 믹서 녹음(96채널): 150 Hz 아래 비중은 검 금속 단발 81%, Break 78%, 착지 86%, 총 단발 32%. 1차 한 파일 시안의 검 금속 명중 구간은 32%였다. 클리핑 샘플은 검 `contact` 1(일반 표적 `hit`, 0 dBFS 한 샘플), 금속 4연타 0, 총 단발 0, 900 RPM 6, 1,800 RPM 14(변경 전 80·173). 실제 청취·직접 플레이는 확인 전이다.

- Freesound 재료 교체 후(`heavy_impacts_v3` 녹음): Red Library 파편 꼬리(`imp_debris_tail*`)와 사용자 제공 둔탁음은 `hit_metal`·`break`·`enemy_landing`·`debris`에서 빠졌다. 150 Hz 아래 비중은 검 금속 77%, Break 80%, 착지 88%. Break 레이어는 겹침 클리핑 때문에 0.85배로 낮췄다. 클리핑 샘플은 `impacts` 0, 금속 4연타 0, `contact` 1(일반 표적 `hit`), 총 900·1,800 RPM 6·14.
- 베이스 상향(사용자 “More bass”): 베이스 레이어 `hit_metal` 0.4→0.65, `hit` 0.2→0.35, `gun_hit` 0.3→0.45. 총의 나머지 레이어는 0.85배로 낮춰 연사 클리핑을 줄였다. 게임 믹서 녹음(`output/audio/heavy_impacts_v4/before|after`) 150 Hz 아래 비중: 검 금속 77→87%, 총 32→51%, 일반 표적 검 49→55%. 클리핑 샘플: 총 900·1,800 RPM 6·14→0·4, 검 `contact` 1(변화 없음), 금속 4연타 0. 실제 청취 확인 전이다.
- 2차 베이스 상향(사용자 “BASS”): 베이스 `hit_metal` 0.9·`hit` 0.5·`gun_hit` 0.6, `hit_metal`·`gun_hit`의 나머지 레이어는 0.85배. 150 Hz 아래 비중: 검 금속 92%, 총 64%, 일반 표적 검 62%. 80 Hz 아래는 57·27·40%로 거의 그대로다(베이스층이 주로 80~150 Hz). 클리핑 샘플: 검 `contact` 3(일반 표적 `hit`), 총 1,800 RPM 10, 900 RPM 0, 금속 4연타 0. 녹음은 `output/audio/heavy_impacts_v5/`.
- 미드·하이·리버브·깊은 베이스(사용자 요청): 미드 크런치 `imp_mid_1~3`(Nox 금속 충격, 200 Hz~3 kHz만), 하이 디테일 `imp_high_1~3`(고철 밝은 충돌, 2 kHz 위만), 잔향 꼬리 `imp_verb_metal`(0.7초)·`imp_verb_gun`(0.4초), 깊은 베이스 `imp_sub_deep`·`_short`(boom 0.5배·저역 통과 100~110 Hz, 중심 52 Hz). 잔향 꼬리는 `diffuse_tail`의 선택 키 `dry: 0`으로 원음 없이 만든다(생략 시 종전처럼 원음 포함). `hit_metal`: 기존 레이어 + 미드 0.3·하이 0.2·잔향 0.3, 베이스는 `imp_sub_deep` 0.9. `gun_hit`: + 미드 0.15·하이 0.12·잔향 0.15, 베이스 `imp_sub_deep_short` 0.5. `hit`: 베이스 `imp_sub_deep` 0.3 + 잔향 0.25. 사건별 단독 WAV는 `output/audio/hit_sfx_wav/`(게임 믹서, 클리핑 0). 반복 녹음 클리핑 샘플: 검 `contact` 0, 금속 4연타 0, 총 900·1,800 RPM 4·0. 실제 청취 확인 전이다.
- 디테일·더 깊은 베이스(사용자 요청): 미드 `imp_mid_d_1~3`은 서로 다른 Nox 금속 충격 두 개를 12~18 ms 어긋나게 겹친 2단 크런치, 하이 `imp_high_d_1~3`은 밝은 고철 충돌 뒤 30 ms에 3 kHz 위 잔파편 반짝임을 겹친다. 베이스 `imp_sub_deeper`(boom 0.42배·80 Hz 저역 통과, 중심 44 Hz, 60 Hz 아래 83%)·`_short`로 교체했다. 음량: `hit_metal` 미드 0.45·하이 0.32, `gun_hit` 미드 0.22·하이 0.18. 클리핑 샘플: 사건별 단독 WAV·금속 4연타·검 `contact`·총 900·1,800 RPM 모두 0. 60 Hz 아래 대역은 노트북 스피커·이어폰에서 잘 들리지 않을 수 있다.
- 풍성함 레이어(사용자 요청): 저중역 몸통 `imp_lowmid_1~3`(Nox 충격 100~450 Hz), 선명한 클릭 `imp_snap_1·2`(고철 첫 40 ms, 1.5 kHz 위), 짧은 금속 공명 `imp_ring_short`(0.3초, 600 Hz~4 kHz), 공기압 `imp_puff`(pyranostudios whoosh, 1.2 kHz 아래), 짧은 공간 반사 `imp_early`(0.15초 잔향만). `hit_metal`(14레이어): + 저중역 0.35·클릭 0.2·공명 0.12·파편 0.12·공기압 0.15·초기 반사 0.2. `hit`(8레이어): + 저중역 0.25·공기압 0.15·초기 반사 0.15. `gun_hit`(9레이어): + 저중역 0.18·클릭 0.15만(연사 동시 재생 수 때문). 클리핑 샘플: 사건별 단독·금속 4연타·검 `contact`·총 900 RPM 0, 1,800 RPM 2. 96채널에서 누락 레이어 0. 레이어 수가 늘어 동시 재생 음성과 믹서 비용이 커졌으며 실제 교전 성능은 측정하지 않았다.
- 시간·질감 디테일(사용자 요청): 첫 50 ms 저음 클릭 `imp_punch`(boom 첫 30 ms, 150 Hz 아래), 짧은 긁힘 `imp_scrape_1·2`(qubodup Short Rusty Metal Scrape·AntumDeluge scrape-4, 800 Hz 위, 15 ms 뒤), 장갑판이 자리 잡는 덜그럭 `imp_settle_1~3`(고철 작은 충격, 90~150 ms 뒤), 불꽃 지글거림 `imp_sizzle`(4 kHz 위, 50 ms 뒤). `hit_metal`(18레이어): + punch 0.5·scrape 0.15·settle 0.12·sizzle 0.1. `hit`(9레이어): + punch 0.2, boom 0.25·저중역 0.2로 낮춤. `gun_hit`(10레이어): + punch 0.25. 에너지 레벨별 `volume_by_level`: `hit_metal`의 파편·settle·sizzle·잔향·초기 반사 [0.75, 1, 1.3], 베이스 [0.8, 1, 1.15]. `hit`의 베이스·잔향·초기 반사 [0.8, 1, 1.1]. 총 피격은 에너지 레벨을 받지 않아 제외. 레벨별 WAV는 `output/audio/hit_sfx_wav/hit_metal_L1~3.wav`·`hit_L1~3.wav`·`hit_metal_combo4_L3.wav`. 클리핑 샘플: `hit_metal` 레벨 1~3·4연타 0, `hit` 레벨 2·3은 2(기존 검 타격·둔탁 1.0이 0 dBFS 근처), 검 `contact` 0, 총 900·1,800 RPM 0·2. 96채널 누락 0.
- Break Assault 강화(사용자 요청): 전용 사건 `assault_charge`(시작, 0.26초 상승음, 첫 타 직전 정점), `assault_windup`(마지막 약타와 함께, 0.2초 무음 뒤 0.42초 상승해 결정타 직전 정점), `assault_hit`(약타마다 punch·저중역·짧은 깊은 베이스·클릭·긁힘·덜그럭, 음량 0.65에서 타마다 +0.15), `assault_final`(결정타, 긴 boom·깊은 베이스·punch·고철 충돌·금속 찢김 0.7초·장갑 피격·1.4초 잔향·하이), `assault_aftermath`(두 번째 폭발, MLRS 실폭발 4·5번 + 고철 파편 + 깊은 베이스, 없으면 종전 착지·파편음). 구성음 `imp_assault_riser`·`imp_assault_windup`(jet_turbine 재생률 0.6→1.6 상승 + whoosh + boom 저역), `imp_assault_tear`(AntumDeluge scrape-4), `imp_verb_long`(잔향만). 겹침 클리핑 때문에 Break Assault 중 기본 검 피격음을 약타 0.8·결정타 0.6으로 낮추고(`play_sword_impact(gain=)`, 기본 1), `assault_final`·`assault_hit`에 `tail_mix_budgets` 1.0을 둔다. 레벨 3 연출 타임라인 녹음(`output/audio/break_assault_sfx/break_assault_before|after.wav`, 히트스톱 포함 시각): 결정타 구간 -13.0→-11.9 dB(80 Hz 아래 63→71%), 여운 폭발 -15.2→-10.8 dB, 셋째 약타 -12.5→-12.2 dB, 첫 약타 -9.7→-10.7 dB. 클리핑 샘플 180→314(변경 전에도 레벨 3 기본 피격음 겹침으로 발생). 샷건 Break Assault는 기본 피격음이 없어 전용 타격층만 더해진다. 실제 청취·직접 플레이 확인 전이다.
- 혼합 속 존재감·덕킹(사용자 “본편에서 묻힘, 먹먹하게 나옴”): bank 사건의 선택 키 `duck`(`events`·`gain`·`attack_seconds`·`hold_seconds`·`release_seconds`)은 그 사건이 재생될 때 지정 사건의 지속음·단발음을 잠시 낮췄다 되돌린다. 꼬리 음량 기준이 관리하는 소리는 제외하며 키가 없으면 종전과 같다. `hit_metal`·`hit`·`gun_hit`·`assault_hit`·`assault_final`·`break`는 `dash_jet`·`scrape`·`swing_1~4`·`step`·`pebble`을 0.45로 0.1초 유지 후 0.2초에 걸쳐 되돌린다. `hit_metal`은 crack 0.45·클릭 0.4·미드 0.6·하이 0.45·knock 0.3·긁힘 0.25로 올리고 깊은 베이스 0.65·boom 0.22·저중역 0.25·잔향 0.18·초기 반사 0.12로 낮췄다. `gun_hit`은 탄 명중 0.5·클릭 0.3·미드 0.3·하이 0.25, 깊은 베이스 0.4. 변경 전 bank는 `bank_before_presence.json`. 대시 분사·마찰 지속 + 휘두르기 + 검 4연타 + 총 10발 장면에서 피격음만/덕킹된 배경을 따로 녹음해 대역별 비율을 쟀다: 검 첫 타 1~4 kHz -6.8→+2.7 dB, 4 kHz 위 -5.8→+5.5 dB, 미드 +3.7→+9.4 dB, 총 1~4 kHz +1.4→+5.4 dB. 전체 혼합 클리핑 34→2샘플. 녹음은 `output/audio/busy_mix/`. 실제 장치 청취·본편 직접 플레이 확인 전이다.
- 찰진 타격·잔향(사용자 “더 찰지게”, “리버브 좀 더”): 첫 60 ms 금속 충격을 500 Hz~5 kHz로 자르고 `drive` 2.5로 눌러 붙인 `imp_smack_1~3`, 짧은 베이스 `imp_sub_tight`(boom 0.42배·90 Hz 저역 통과, -20 dB까지 0.21초)를 추가했다. `hit_metal`: 긴 베이스·boom을 `imp_sub_tight`·`imp_boom_short`로 바꾸고 punch·클릭·smack을 올렸으며, 잔향은 0.7초 `imp_verb_metal`에 1.4초 `imp_verb_long`(0.45, 레벨 [0.85, 1, 1.2])을 더했다. 잔향은 앞 지연 20~30 ms 뒤에 시작해 어택을 덮지 않는다. 클리핑 때문에 전체 레이어를 0.9배로 맞췄다. `gun_hit`: + smack 0.2, 잔향 0.25. `hit`: 잔향 0.3. 덕킹은 0.35로 0.07초 유지·0.15초 복귀. 변경 전 bank는 `bank_before_punch.json`. 레벨 2 단발 4개 시드 평균(`output/audio/punch_compare/`): 어택 피크 대비 몸통 +14.2→+14.8 dB(긴 잔향 추가 전 +16.3 dB, 첫 30 ms 에너지 대비 몸통 +3.9→+5.7 dB), 잔향 꼬리 0.9~1.5초 -36 dB. 위 혼잡 장면의 피격음/배경 비율: 검 첫 타 미드 +9.4→+11.9 dB, 1~4 kHz +2.7→+3.5 dB, 총 1~4 kHz +5.4→+6.4 dB, 전체 혼합 클리핑 2샘플. `enemy_landing` 레이어는 시드별 클리핑 때문에 약 0.77배로 낮췄다(5개 시드 0). 실제 청취 확인 전이다.
- Break Assault 타격음 존재감(사용자 “타격음이 잘 안 들린다”): 레벨 3 연출에서 피격음만/덕킹된 배경을 따로 녹음해 120 ms 구간을 비교하니 1~4 kHz가 약타 -0.8·+0.8·-0.0 dB, 결정타 -1.5 dB, 결정타 4 kHz 위 -7.9 dB로 배경(휘두르기·파편·부스트·상승음·counter)과 같거나 작았다. 전용 층이 대부분 저역이었고 파편·부스트·상승음·counter는 덕킹 대상이 아니었다. `assault_hit`에 smack·검 어택·미드·하이를 더하고 클릭을 올리며 베이스·저중역을 낮췄다. `assault_final`에 smack·검 어택·클릭·미드를 더하고 하이를 올렸다. 두 사건 덕킹 대상에 `debris`·`boost`·`assault_charge`·`assault_windup`·`counter`를 더했고, 클리핑 때문에 두 사건 전체를 0.85배로 맞췄다. 결과 1~4 kHz: 약타 +4.2·+8.5·+7.8 dB, 결정타 +9.2 dB, 4 kHz 위 +5.3~+10.4 dB. 전체 타임라인 클리핑 10샘플(변경 전과 같음). 변경 전 bank는 `bank_before_assault_presence.json`, 녹음은 `output/audio/break_assault_sfx/assault_now_*`·`assault_fix_*`. 실제 청취 확인 전이다.
- 메탈 고역 디테일·총 도탄(사용자 “메탈 타격음에 high pitch detail”, “총에는 피융하는 소리”): 짧은 금속 “팅” `imp_tink_1`(Anthousai 파이프 첫 0.15초, 2.5 kHz 위, -20 dB까지 12 ms), `imp_tink_2`(Nox 충격 2배 재생률, 2 kHz 위), `imp_tink_3`(BMacZero squeakyclick, 3 kHz 위), 잔파편 반짝임 `imp_shimmer`(5 kHz 위, 20 ms 뒤)를 추가했다. `hit_metal`: tink 무작위 0.7·shimmer 0.45(레벨 [0.8, 1, 1.2])를 더하고 클리핑 때문에 전체 0.92배. `gun_hit_metal`: tink 0.15와 사용자 제공 도탄 `bullet_ricochet_01·02`(0.4, 재생률 변주 ±8%, 레이어 최소 간격 0.18초)를 다시 넣었다. 저역 위주인 03·04는 제외. `assault_hit`은 0.9배. 단발 첫 150 ms 대역 에너지(4개 시드 평균): 검 금속 4~12 kHz +1.8 dB·2~4 kHz +1.1 dB, 총 금속 4~12 kHz +17.8 dB·2~4 kHz +9.2 dB. 총 900 RPM 직격 2.7초 동안 도탄 11회. 클리핑 샘플: 검 금속 4연타 5개 시드 레벨 1~3 2·2·0, 총 900·1,800 RPM 4·6, Break Assault 타임라인 18(셋째 약타·결정타). 변경 전 bank는 `bank_before_high_detail.json`. 실제 청취 확인 전이다.
- 몸통·잔향·부서짐 복원(사용자 “팅은 나오는데 베이스·리버브가 없는 느낌, 부서지는 디테일도 없어짐”): 레벨 2 단발 4개 시드에서 찰진 조정 이후 0.15~0.6초 꼬리가 첫 150 ms 대비 +5.0→+0.2 dB로 줄어 있었다(긴 깊은 베이스·boom을 짧은 것으로 바꾼 영향). `hit_metal`에서 tink를 0.35로 낮추고 boom을 `imp_boom` 0.25로 되돌렸으며, 짧은 베이스는 유지한 채 긴 `imp_sub_deeper` 0.45(레벨 [0.8, 1, 1.15])를 꼬리용으로 다시 더했다. 부서짐 층은 파편 0.3·장갑판 덜그럭 0.25·긁힘 0.3·미드 0.6으로 올리고 짧은 고철 충돌 `imp_scrap_hit` 0.3을 더했다. 긴 잔향 0.5. 클리핑 때문에 전체 0.92배(24레이어). 결과: 0.15~0.6초 꼬리 +0.2→+3.5 dB, 0.6~1.4초 -5.7→-4.3 dB, 50~400 ms 1.5~8 kHz 부서짐 대역 -9.6→-8.7 dB, 고역 비중 -8.8→-9.3 dB. 혼잡 장면 검 첫 타 1~4 kHz +3.5 dB 유지, 전체 혼합 클리핑 0. 클리핑 샘플: 단발 레벨 1~3 2·0·0, 4연타 0·0·4(5개 시드), Break Assault 타임라인 12. A/B는 `output/audio/metal_body/metal_hit_AB_before_then_after.wav`, 변경 전 bank는 `bank_before_body_restore.json`. 실제 청취 확인 전이다.
- 기존 clang 약하게 복원(사용자 “clang 소리는 있어야”, “기존 클랭 조금 약하게”): `hit_metal`에 처음 뺐던 사용자 조합본 `user_hit_metal.ogg`(2.6초)를 0.2(레벨 [0.85, 1, 1.15])로 다시 더했다. 레벨 2 단발 4개 시드: 미드 비중 -6.8→-6.4 dB, 50~400 ms 1.5~8 kHz -8.7→-7.1 dB, 0.6~1.4초 꼬리 -4.3→-3.5 dB. 혼잡 장면 검 첫 타 1~4 kHz +3.5→+4.2 dB, 전체 혼합 클리핑 0. 클리핑 샘플: 단발 2·0·0, 4연타 4·0·2(5개 시드), Break Assault 타임라인 11. 짧게 자른 clang 후보 `imp_clang_1~3`(0.46초, 300~400 Hz 위)은 만들었으나 bank에 연결하지 않았다. A/B는 `output/audio/metal_body/metal_hit_AB_clang.wav`, 변경 전 bank는 `bank_before_clang.json`. 실제 청취 확인 전이다.

## 사용자 제공 VARCO 검 음원

- 원본: `data/source/audio/sources/sword_swing/sword_swing(GEN_1).mp3`~`GEN_3`. 사용자 제공 생성 결과로 기록하며 CC0/CC BY로 재표기하지 않는다.
- 출처·원본 해시: 같은 폴더의 `source.json`. 중복 `sources/sword/` 폴더는 별도 보존한다.
- 가공 명세: `varco_swing_processing.json`. 1~3타는 짧은 본체와 시작 질감, 4타는 긴 본체와 낮은 꼬리를 조합한다. 큰 재생률 변주 대신 실제 다른 입력 구간을 사용한다.
- 출력: `data/runtime/audio/user_audio/varco_swing/`. 실행 선택은 상위 `bank.json`에서 타수별 두 파일로 연결한다. 원본은 수정하지 않는다.
- 재생성: `python automate/run.py sound-effects --recipe samples/sound_effects/varco_swing_processing.json --output data/runtime/audio/user_audio/varco_swing`.
- 청취 후보와 자동 검사·실제 믹서 연결 검증은 구분한다. 최종 음색은 사용자 청취 확인 전이다.
