"""실녹음에서 명중·피격음의 저음 몸통·금속 파열·파편 층을 만든다.

역할마다 세 재료 묶음을 겹쳐 변주 세 개를 만들고, 한 파일로 합치지 않은 채 bank의 별도 레이어로 재생한다.
일부 재료는 CC BY이므로 출처를 게임 크레딧에 표기한다. 원본과 결과는 Git에서 제외하는 data/에 둔다.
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
RECIPE = ROOT / "samples/sound_effects/gun_hit_processing.json"
SOURCES = ROOT / "data/source/audio/sources"
BANK = ROOT / "data/runtime/audio/user_audio/bank.json"
LICENSES = ("CC0-1.0", "CC-BY-3.0", "CC-BY-4.0")
sys.path.insert(0, str(ROOT))
from ferrial_drive.audio.processing import biquad


def check_license(sources_root, relative):
    record = json.loads((sources_root / Path(relative).parts[0] / "source.json").read_text(encoding="utf-8"))
    if record.get("license") not in LICENSES or (
            record["license"].startswith("CC-BY") and not record.get("attribution")):
        raise ValueError(f"지원 라이선스·출처 문구가 없는 원본이다: {relative}")


def load(path, rate):
    """모노 실수 배열로 읽고 필요하면 rate로 선형 보간한다."""
    import soundfile

    data, source_rate = soundfile.read(path, always_2d=True)
    mono = data.mean(1)
    if source_rate != rate:
        positions = np.arange(round(len(mono) * rate / source_rate)) * source_rate / rate
        mono = np.interp(positions, np.arange(len(mono)), mono)
    return mono


def attack_at(samples, near_seconds, rate, window_seconds=.6):
    """near_seconds 근처에서 처음 크게 솟는 지점."""
    start = max(0, int((near_seconds - .05) * rate))
    part = np.abs(samples[start:start + int(window_seconds * rate)])
    return start + int(np.argmax(part > part.max() * .22))


def piece(source, spec, rate, semitones=0):
    """어택(또는 그 뒤 skip_seconds)부터 잘라 재생률·필터·감쇠를 적용한다."""
    speed = spec["rate"] * 2 ** (semitones / 12)
    skip, length = spec["skip_seconds"], spec["length_seconds"]
    begin = max(0, attack_at(source, spec["near_seconds"], rate) + int((skip - .002) * rate))
    taken = source[begin:begin + int(length * speed * rate)]
    values = list(np.interp(np.arange(int(len(taken) / speed)) * speed, np.arange(len(taken)), taken))
    for kind in ("highpass", "lowpass"):
        if spec[f"{kind}_hz"]:
            values = biquad(values, rate, kind, spec[f"{kind}_hz"])
    values = np.asarray(values)
    time = np.arange(len(values)) / rate
    # 어택을 건너뛴 파편은 시작 딸깍임을 막도록 조금 느리게 연다.
    envelope = np.minimum(1, time / (.008 if skip else .001))
    envelope *= np.exp(-np.maximum(0, time - .02) / spec["decay_seconds"])
    envelope *= np.minimum(1, (len(values) - 1 - np.arange(len(values))) / (.025 * rate))
    return values * envelope


def level(samples, target_rms, rate, ceiling):
    """가장 큰 50ms RMS를 target_rms에 맞추되 피크는 ceiling을 넘기지 않는다."""
    width = int(.05 * rate)
    loudest = np.sqrt(np.convolve(samples ** 2, np.ones(width) / width, "full").max())
    scaled = samples * (target_rms / max(loudest, 1e-9))
    peak = np.abs(scaled).max()
    return scaled * ceiling / peak if peak > ceiling else scaled


def build_role(role, sources, rate, ceiling):
    """sources는 상대 경로를 모노 배열로 바꾸는 함수다. 변주마다 모든 묶음의 같은 순번을 겹친다."""
    counts = {len(group["variants"]) for group in role["sets"]}
    if len(counts) != 1:
        raise ValueError("재료 묶음의 변주 수가 서로 다르다.")
    rows = []
    for index in range(counts.pop()):
        parts = []
        for group in role["sets"]:
            spec = group["variants"][index]
            parts.append(level(piece(sources(spec["source"]), spec, rate, group["semitones"]),
                               group["target_rms"], rate, ceiling))
        mixed = np.zeros(max(map(len, parts)))
        for part in parts:
            mixed[:len(part)] += part
        rows.append(level(mixed, role["target_rms"], rate, ceiling))
    return rows


def build(recipe, sources_root, output):
    """역할별 레이어 명세 목록을 돌려준다."""
    import soundfile

    rate, cache = recipe["sample_rate"], {}

    def sources(relative):
        if relative not in cache:
            check_license(sources_root, relative)
            cache[relative] = load(sources_root / relative, rate)
        return cache[relative]

    output.mkdir(parents=True, exist_ok=True)
    layers = []
    for name, role in recipe["roles"].items():
        names = []
        for index, samples in enumerate(build_role(role, sources, rate, recipe["peak_ceiling"]), 1):
            names.append(f"{recipe.get('file_prefix', 'gun_hit')}_{name}_{index}.wav")
            soundfile.write(output / names[-1], samples, rate, subtype="PCM_16")
        entry = {"files": names, "volume": 1.0, "rate": 1, "rate_jitter": recipe["rate_jitter"]}
        if "cooldown_seconds" in role:
            entry["cooldown_seconds"] = role["cooldown_seconds"]
        layers.append(entry)
    return layers


def connect(bank_path, output, recipe, layers):
    """bank를 history/에 백업한 뒤 recipe의 사건 층(없으면 사건 생성)과 겹치는 금속 층만 바꾼다."""
    bank = json.loads(bank_path.read_text(encoding="utf-8"))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = bank_path.parent / "history" / f"bank_before_{recipe['event']}_{stamp}.json"
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(bank_path, backup)
    events = bank["events"]
    if recipe["event"] not in events:
        events[recipe["event"]] = {"cooldown_seconds": recipe.get("cooldown_seconds", 0)}
        if "duck" in recipe:
            events[recipe["event"]]["duck"] = recipe["duck"]
    events[recipe["event"]]["layers"] = layers
    for name in (name for layer in layers for name in layer["files"]):
        relative = os.path.relpath((output / name).resolve(), bank_path.parent.resolve())
        bank.setdefault("files", {})[name] = Path(relative).as_posix()
    removed = tuple(recipe.get("removed_metal_layer_prefixes", ()))
    if removed:
        metal = bank["events"]["gun_hit_metal"]
        metal["layers"] = [layer for layer in metal["layers"]
                           if not all(name.startswith(removed) for name in layer["files"])]
    bank_path.write_text(json.dumps(bank, ensure_ascii=False, indent=2), encoding="utf-8")
    return backup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recipe", type=Path, default=RECIPE)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--connect", action="store_true", help="로컬 선택 bank의 명중 사건을 교체한다")
    args = parser.parse_args()
    recipe = json.loads(args.recipe.read_text(encoding="utf-8"))
    output = args.output or ROOT / recipe["output_directory"]
    layers = build(recipe, SOURCES, output)
    (output / "processing.json").write_text(json.dumps(recipe, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"명중음 {sum(len(layer['files']) for layer in layers)}개: {output}")
    if args.connect:
        print(f"bank 연결, 백업: {connect(BANK, output, recipe, layers)}")


if __name__ == "__main__":
    main()
