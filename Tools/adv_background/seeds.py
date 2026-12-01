"""요소 ID별 고정 난수. 한 요소의 난수 소비량이 다른 요소의 결과를 바꾸지 않게 한다."""
import random


def element_rng(scene_id, element_id, salt=0):
    """(씬, 요소, salt)마다 독립인 Random.

    문자열 시드는 실행·플랫폼과 관계없이 같은 수열을 만든다(Python의 hash()와 달리 무작위화되지 않는다).
    salt를 바꾸면 같은 요소의 다른 변주를 얻는다.
    """
    if not element_id:
        raise ValueError("element_id가 비어 있다")
    return random.Random(f"{scene_id}/{element_id}/{salt}")
