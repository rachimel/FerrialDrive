# 본편 ADV 스크립트

타이틀에서 **시작 → 새 게임**을 누르면 2초 동안 검게 페이드아웃한다. 검은 화면에 ADV 하단 메뉴가 1초 동안 멈춰 있고, 이어서 1초 동안 세로로 떨린다. 그다음 3초의 도입 대기 후 첫 뉴스 대사와 메뉴 조작이 시작된다. 처음 6개 뉴스 대사는 파괴된 거리의 정적 배경에 표시한다. 배경은 첫 뉴스 대사와 함께 3초 동안 페이드인한다.

SCENE 05에서 기존 훈련 교전을 열고 승리하면 결과 대사와 SCENE 06으로 진행한다. 패배하면 전용 대사를 거쳐 SCENE 05부터 재시도한다. 마지막 씬을 마치면 타이틀로 돌아간다.

- **공통** 탭에서 언어·해상도·효과음 음량을 설정한다.
- **전투** 탭에서 텍스처 품질·기체 확대 안티앨리어싱·사용키 표시를 설정한다.
- **ADV** 탭에서 스킵·텍스트·AUTO·글꼴·글꼴 크기·투명도를 설정한다. `이것은 테스트 문장입니다.` 미리보기가 반복되며 편집 중인 값을 바로 확인할 수 있다. 저장을 누르면 본편에 적용한다.

SCENE 00은 뉴스 6개 항목 뒤부터 채택된 거리 미리보기를 정적 배경으로 표시한다. `backdrop.art`는 `data/runtime/adv/` 아래 PNG 또는 JPG 파일명, `backdrop.start_beat`는 0부터 세는 시작 항목 번호다. 도입부가 있으면 그 범위 뒤부터 시작한다. 파일이 없으면 기존 단색 배경으로 표시한다. 원본 후보와 로컬 런타임 사본은 Git에서 제외된다.

## 씬 추가

1. UTF-8 JSON으로 씬 파일을 만든다. `id`는 목록 안에서 유일한 영문 소문자·숫자·밑줄 조합으로 정한다. `revision`에는 1 이상의 정수를 적는다.
2. `scripts.ko`와 `scripts.en`에 대사를 표시할 순서대로 적는다. 양쪽 재생 항목의 의미와 순서를 맞추면 재생 중 언어를 바꿀 때 같은 위치가 이어진다. 대사 순서를 바꾸거나 삭제해 이전 저장 위치가 달라지면 `revision`을 올린다.
3. [campaign.json](campaign.json)의 `scenes`에 `source`와 `next`를 적어 씬을 연결한다. 마지막은 `next`를 생략한다. `start`로 새 게임 시작점을 지정한다.

```json
{
  "id": "scene_example",
  "revision": 1,
  "scripts": {
    "ko": [{"kind": "dialogue", "speaker": "교관", "text": "준비됐나?"}],
    "en": [{"kind": "dialogue", "speaker": "Instructor", "text": "Are you ready?"}]
  }
}
```

`narration`은 내레이션, `quote`는 인용, `cue`는 장면 지시, `dialogue`는 화자명과 본문이다. `dialogue`에 `speaker`를 적는다. `when`에 조건 이름을 적으면 게임이 해당 조건을 전달할 때 그 항목을 표시한다.

선택 필드 `opening.art`는 `data/runtime/adv/` 아래 PNG 파일명 또는 `null`이며 `opening.beats`는 배경을 유지할 첫 재생 항목 수다. 배경은 OpenGL에서는 Bicubic, 다른 렌더러에서는 Linear로 표시한다. `opening.art`가 `null`이거나 파일이 빠져 있으면 검은 배경을 표시한다. SCENE 00은 `scene00_attack_v21.png`와 `beats: 6`을 사용한다. 이 로컬 이미지는 Git에서 제외된다.

판본을 올릴 때 양쪽 언어의 같은 선두 항목만 삭제했다면 `removed_leading_beats`에 삭제 수를 적는다. 바로 앞 판본의 저장 위치와 읽은 수에서 이 값을 빼고, 삭제된 구간은 첫 대사 위치로 옮긴다.

목록에서 `encounter: "training"`을 지정하면 씬 마지막에 훈련 교전으로 진입한다. `next`는 승리 후 씬, `on_defeat`는 패배 후 씬이다. 현재 이동·무기·방어 훈련 판정, 전투 중 웨이브와 피격 횟수별 대사는 데이터에 보존하며 해당 게임 조건을 연결하면 재생한다. Live2D와 전투 중 팝업 명령은 연동 예정이다.

다른 목록을 시험할 때 `python main.py --demo --adv-script 경로/campaign.json`을 사용한다. 목록의 씬 파일 경로는 목록 파일이 있는 폴더 기준이다. 본편 ADV 저장은 `data/local/adv/campaign/`에 생성된다. 다른 목록으로 실행한 슬롯은 같은 폴더의 `scripts/` 하위에 목록 경로별로 저장한다. 독립 Unit Test는 `data/local/adv/scene_00/`을 사용한다.
