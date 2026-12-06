"""조작 데모 수업의 데이터와 표시 순서. 목표 id와 해낸 동작만 받으며 창·그리기는 실행부가 맡는다.

수업은 훈련 설정의 `lessons`에 순서대로 적고 목표의 `lessons`가 참조한다. 목표를 조작할 수 있게 되면 아직
보지 않은 수업을 차례로 큰 팝업으로 보여 주고, 닫은 뒤에는 다 해내지 못한 첫 수업을 연습 카드로 남긴다.
"""

from dataclasses import dataclass

from ferrial_drive.json_io import read_json
from ferrial_drive.level.training_run import training_path

# 팝업이 뜬 직후의 클릭(지시 대사를 넘기던 입력)으로 닫히지 않게 기다리는 시간(초)
CONFIRM_DELAY_SECONDS = 0.6


@dataclass(frozen=True)
class LessonRow:
    action: str  # 키 배정표의 동작. `move`는 네 방향이다.
    practice: str  # 해냈는지 확인하는 동작 이름
    text: str


@dataclass(frozen=True)
class Lesson:
    lesson_id: str
    number: int
    title: str
    description: str
    rows: tuple
    clip: str
    card: bool = True  # 거짓이면 큰 팝업만 띄우고 연습 카드는 남기지 않는다(그 자리에서 해낼 수 없는 조작).

    def done(self, practiced):
        return all(row.practice in practiced for row in self.rows)


def load_lessons(map_path, language):
    """(목표 id → 수업 tuple). 설정이 없으면 빈 사전이다."""
    data = read_json(training_path(map_path))
    lessons = {}
    for number, (lesson_id, entry) in enumerate(data.get("lessons", {}).items(), 1):
        rows = tuple(LessonRow(row["action"], row.get("practice", row["action"]), row["text"][language])
                     for row in entry["rows"])
        if not rows:
            raise ValueError(f"조작 수업에 동작이 필요하다: {lesson_id}")
        lessons[lesson_id] = Lesson(lesson_id, number, entry["title"][language], entry["description"][language],
                                    rows, entry["clip"], entry.get("card", True))
    result = {}
    for objective_id, entry in data["objectives"].items():
        names = entry.get("lessons", ())
        if unknown := set(names) - set(lessons):
            raise ValueError(f"없는 조작 수업: {sorted(unknown)}")
        if names:
            result[objective_id] = tuple(lessons[name] for name in names)
    return result


class LessonBoard:
    def __init__(self, lessons_by_objective):
        self.lessons = lessons_by_objective
        self.seen = set()
        self.pages = []  # 지금 큰 팝업에 남은 수업
        self.elapsed_seconds = 0.0  # 지금 쪽 또는 카드의 재생 시간
        self.objective = ""

    @property
    def modal(self):
        return self.pages[0] if self.pages else None

    def open_objective(self, objective_id):
        """조작할 수 있는 목표가 정해질 때마다 부른다."""
        if objective_id != self.objective:
            self.objective, self.pages, self.elapsed_seconds = objective_id, [], 0.0
        if not self.pages:
            fresh = [lesson for lesson in self.lessons.get(objective_id, ()) if lesson.lesson_id not in self.seen]
            if fresh:
                self.pages, self.elapsed_seconds = fresh, 0.0

    def follow(self, objective_id):
        """조작 중에 목표가 바뀌면 연습 카드만 이어 보인다. 아직 보지 않은 수업이 있는 목표는 팝업을 열 때까지 둔다."""
        if (objective_id != self.objective and not self.pages
                and all(lesson.lesson_id in self.seen for lesson in self.lessons.get(objective_id, ()))):
            self.objective, self.elapsed_seconds = objective_id, 0.0

    def update(self, seconds):
        self.elapsed_seconds += seconds

    def confirm(self):
        """큰 팝업의 `확인`. 다음 쪽으로 넘기거나 닫았으면 참이다."""
        if not self.pages or self.elapsed_seconds < CONFIRM_DELAY_SECONDS:
            return False
        self.seen.add(self.pages.pop(0).lesson_id)
        self.elapsed_seconds = 0.0
        return True

    def card(self, objective_id, practiced):
        """연습 카드에 보일 수업. 팝업이 열려 있거나 모두 해냈으면 None이다."""
        if self.pages or objective_id != self.objective:
            return None
        return next((lesson for lesson in self.lessons.get(objective_id, ())
                     if lesson.card and not lesson.done(practiced)), None)

    def reopen(self, objective_id, practiced):
        """연습 카드의 수업을 큰 팝업으로 다시 연다."""
        lesson = self.card(objective_id, practiced)
        if lesson is None:
            return False
        self.pages, self.elapsed_seconds = [lesson], 0.0
        return True
