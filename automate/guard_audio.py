"""실녹음에서 가드의 약타·강타·돌파·재가동 효과음 층을 만든다.

사건마다 층을 한 파일로 합치지 않고 bank의 별도 레이어로 재생한다. 가공은 정렬·재생률·음량·페이드·40Hz 저역 차단이며
재가동만 역재생한다. 원본이 Sonniss GDC 2026이므로 원본과 결과는 Git에서 제외하는 data/에 둔다.
"""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import sys

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
RECIPE = ROOT / "samples/sound_effects/guard_processing.json"
SOURCES = ROOT / "data/source/audio/sources"
BANK = ROOT / "data/runtime/audio/user_audio/bank.json"
LICENSES = ("CC0-1.0", "SONNISS-GDC-2.0")
sys.path.insert(0, str(ROOT))
from ferrial_drive.audio.processing import biquad


def check_license(sources_root, relative):
    record = json.loads((sources_root / Path(relative).parts[0] / "source.json").read_text(encoding="utf-8"))
    if record.get("license") not in LICENSES:
        raise ValueError(f"지원하지 않는 라이선스 원본이다: {relative}")


def load(path, rate):
    """모노 실수 배열로 읽는다. 낮은 표본율로 옮길 때는 이동 평균으로 접힘을 줄인다."""
    import soundfile

    data, source_rate = soundfile.read(path, always_2d=True)
    mono = data.mean(1)
    if source_rate != rate:
        step = max(1, round(source_rate / rate))
        if step > 1:
            mono = np.convolve(mono, np.ones(step) / step, "same")
        positions = np.arange(int(len(mono) * rate / source_rate)) * source_rate / rate
        mono = np.interp(positions, np.arange(len(mono)), mono)
    return mono


def loudest(samples, rate):
    """가장 큰 50ms RMS."""
    width = int(.05 * rate)
    return float(np.sqrt(np.convolve(samples ** 2, np.ones(width) / width, "full").max()))


def soft(samples):
    """.7을 넘는 피크만 부드럽게 누른다."""
    result = samples.copy()
    over = np.abs(result) > .7
    result[over] = np.sign(result[over]) * (.7 + .27 * np.tanh((np.abs(result[over]) - .7) / .27))
    return result


def build_layer(source, row, rate):
    """원본의 지정 구간을 잘라 층 하나를 만든다. delay_seconds는 파일 앞 무음이다."""
    start = round(row["start_seconds"] * rate)
    speed = row["rate"]
    taken = source[start:start + int(row["length_seconds"] * speed * rate)]
    values = np.interp(np.arange(int(len(taken) / speed)) * speed, np.arange(len(taken)), taken)
    values = np.asarray(biquad(list(values), rate, "highpass", row["highpass_hz"]))
    reverse = row.get("reverse", False)
    if reverse:
        values = values[::-1]
    time = np.arange(len(values)) / rate
    envelope = np.minimum(1, time / (.03 if reverse else .001))
    fade = .012 if reverse else row["fade_seconds"]
    envelope *= np.minimum(1, (len(values) - 1 - np.arange(len(values))) / (fade * rate))
    if reverse:
        # 재가동은 모이는 느낌이 나도록 끝으로 갈수록 키운다.
        envelope *= .12 + .88 * (time / max(time[-1], 1e-9)) ** 1.6
    values = values * envelope
    values = soft(values * (row["rms"] / max(loudest(values, rate), 1e-9)))
    return np.concatenate([np.zeros(int(row["delay_seconds"] * rate)), values])


def build(recipe, sources_root, output):
    """사건별 bank 설정을 돌려준다."""
    import soundfile

    rate, cache, events = recipe["sample_rate"], {}, {}
    output.mkdir(parents=True, exist_ok=True)
    for event, settings in recipe["events"].items():
        layers = []
        for row in settings["layers"]:
            relative = row["source"]
            if relative not in cache:
                check_license(sources_root, relative)
                cache[relative] = load(sources_root / relative, rate)
            name = f"{event}_{row['name']}.wav"
            soundfile.write(output / name, np.clip(build_layer(cache[relative], row, rate), -1, 1), rate,
                            subtype="PCM_16")
            layers.append({"files": [name], "volume": row["volume"], "rate": 1, "rate_jitter": settings["rate_jitter"]})
        events[event] = {"cooldown_seconds": settings["cooldown_seconds"], "layers": layers}
    return events


def connect(bank_path, output, events):
    """bank를 history/에 백업한 뒤 가드 사건과 파일 별칭만 바꾼다."""
    bank = json.loads(bank_path.read_text(encoding="utf-8"))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = bank_path.parent / "history" / f"bank_before_guard_{stamp}.json"
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(bank_path, backup)
    for event, row in events.items():
        bank["events"][event] = row
        for name in (name for layer in row["layers"] for name in layer["files"]):
            relative = os.path.relpath((output / name).resolve(), bank_path.parent.resolve())
            bank.setdefault("files", {})[name] = Path(relative).as_posix()
    bank_path.write_text(json.dumps(bank, ensure_ascii=False, indent=2), encoding="utf-8")
    return backup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recipe", type=Path, default=RECIPE)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--connect", action="store_true", help="로컬 선택 bank의 가드 사건을 교체한다")
    args = parser.parse_args()
    recipe = json.loads(args.recipe.read_text(encoding="utf-8"))
    output = args.output or ROOT / recipe["output_directory"]
    events = build(recipe, SOURCES, output)
    (output / "processing.json").write_text(json.dumps(recipe, ensure_ascii=False, indent=2), encoding="utf-8")
    count = sum(len(row["layers"]) for row in events.values())
    print(f"가드 효과음 {count}개: {output}")
    if args.connect:
        print(f"bank 연결, 백업: {connect(BANK, output, events)}")


if __name__ == "__main__":
    main()
