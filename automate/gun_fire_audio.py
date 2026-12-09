"""실총 녹음에서 기관단총 연사 끝발 변주와 샷건 발사음, Overdrive 에너지 폭발음을 만든다.

기관단총은 저음·중저음 EQ 뒤 순간 피크를 누르고, 샷건은 세 녹음을 겹쳐 피크를 눌러
몸통을 올린다. 타격·몸통·노리쇠·탄피·울림 층은 한 파일로 굽지 않고
bank의 별도 레이어로 함께 재생한다. 원본과 결과는 Git에서 제외하는 data/에 둔다.
"""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import wave

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
RECIPE = ROOT / "samples/sound_effects/gun_fire_processing.json"
BANK = ROOT / "data/runtime/audio/user_audio/bank.json"
RATE = 48000
sys.path.insert(0, str(ROOT))
from ferrial_drive.audio.processing import biquad, peaking_eq


def read_wav(path):
    """16·24비트 PCM WAV를 (프레임, 채널) 실수 배열과 샘플레이트로 읽는다."""
    data = Path(path).read_bytes()
    position, form, body = 12, None, None
    while position + 8 <= len(data):
        tag, size = data[position:position + 4], struct.unpack_from("<I", data, position + 4)[0]
        chunk = data[position + 8:position + 8 + size]
        if tag == b"fmt ":
            form = struct.unpack_from("<HHIIHH", chunk)
        elif tag == b"data":
            body = chunk
        position += 8 + size + (size & 1)
    if form is None or body is None:
        raise ValueError(f"WAV 형식이 아니다: {path}")
    _, channels, rate, _, _, bits = form
    if bits == 24:
        raw = np.frombuffer(body[:len(body) // 3 * 3], np.uint8).reshape(-1, 3).astype(np.int32)
        values = ((raw[:, 0] | raw[:, 1] << 8 | raw[:, 2] << 16) << 8) / 2 ** 31
    elif bits == 16:
        values = np.frombuffer(body, "<i2") / 32768
    else:
        raise ValueError(f"지원하지 않는 비트 깊이다: {bits}")
    return values.reshape(-1, channels), rate


def load(path):
    if Path(path).suffix.lower() == ".wav":
        audio, rate = read_wav(path)
    else:
        import soundfile
        audio, rate = soundfile.read(path, always_2d=True)
    if audio.shape[1] == 1:
        audio = np.repeat(audio, 2, 1)
    if rate != RATE:
        length = round(len(audio) * RATE / rate)
        spectrum = np.fft.rfft(audio, axis=0)
        resized = np.zeros((length // 2 + 1, 2), complex)
        keep = min(len(spectrum), len(resized))
        resized[:keep] = spectrum[:keep]
        audio = np.fft.irfft(resized, length, axis=0) * length / len(audio)
    return audio


def onsets(audio):
    """발사 시작 시각(초). 5ms 피크가 급히 오르는 지점을 40ms 이상 간격으로 찾는다."""
    mono, hop = audio.mean(1), RATE // 200
    envelope = np.array([np.abs(mono[i:i + hop]).max() for i in range(0, len(mono), hop)])
    threshold, found = envelope.max() * .25, []
    for index, value in enumerate(envelope):
        time = index * hop / RATE
        if (value >= threshold and (not found or time - found[-1] > .04)
                and (index < 3 or value > envelope[index - 3] * 2)):
            found.append(time)
    return found


def fade_out(piece, seconds):
    result = piece.copy()
    count = min(len(result), int(seconds * RATE))
    result[len(result) - count:] *= np.linspace(1, 0, count)[:, None] ** 2
    return result


def cut(audio, time, seconds, fade_seconds):
    """time 근처의 실제 발사 시작 2ms 앞부터 seconds만큼 자른다."""
    begin = max(0, int((time - .015) * RATE))
    window = np.abs(audio[begin:begin + int(.04 * RATE)]).max(1)
    begin += max(0, int(np.argmax(window > window.max() * .08)) - int(.002 * RATE))
    piece = fade_out(audio[begin:begin + int(seconds * RATE)], fade_seconds)
    piece[:48] *= np.linspace(0, 1, 48)[:, None]
    return piece


def level(piece, target=.16):
    return piece * target / np.sqrt((piece[:int(.15 * RATE)] ** 2).mean())


def limit(piece, drive_db, release_seconds, ceiling):
    """파형을 찌그러뜨리지 않고 순간 피크만 눌러 뒤의 몸통을 끌어올린다."""
    driven = piece / np.abs(piece).max() * ceiling * 10 ** (drive_db / 20)
    need = np.minimum(1, ceiling / np.maximum(np.abs(driven).max(1), 1e-9))
    ahead = int(.003 * RATE)
    held = np.array([need[i:i + ahead + 1].min() for i in range(len(need))])
    gain, value, step = np.empty_like(held), 1.0, np.exp(-1 / (release_seconds * RATE))
    for index, target in enumerate(held):
        value = target if target < value else target + (value - target) * step
        gain[index] = value
    smooth = np.convolve(np.pad(gain, (ahead, 0), constant_values=1), np.ones(ahead + 1) / (ahead + 1), "valid")
    return driven * np.minimum(smooth, need)[:, None]


def low_shelf(samples, frequency, gain_db):
    """RBJ/W3C Audio EQ Cookbook의 lowShelf(S=1). 발사 앞에 번짐이 없는 인과 필터다."""
    amplitude = 10 ** (gain_db / 40)
    omega = 2 * np.pi * frequency / RATE
    c, alpha = np.cos(omega), np.sin(omega) / 2 * np.sqrt(2)
    edge = 2 * np.sqrt(amplitude) * alpha
    a0 = (amplitude + 1) + (amplitude - 1) * c + edge
    b0 = amplitude * ((amplitude + 1) - (amplitude - 1) * c + edge) / a0
    b1 = 2 * amplitude * ((amplitude - 1) - (amplitude + 1) * c) / a0
    b2 = amplitude * ((amplitude + 1) - (amplitude - 1) * c - edge) / a0
    a1 = -2 * ((amplitude - 1) + (amplitude + 1) * c) / a0
    a2 = ((amplitude + 1) + (amplitude - 1) * c - edge) / a0
    z1 = z2 = 0.0
    output = []
    for value in samples:
        y = b0 * value + z1
        z1, z2 = b1 * value - a1 * y + z2, b2 * value - a2 * y
        output.append(y)
    return output


def equalize(piece, bands):
    channels = []
    for channel in piece.T:
        samples = channel.tolist()
        for band in bands:
            if band["type"] == "low_shelf":
                samples = low_shelf(samples, band["frequency_hz"], band["gain_db"])
            elif band["type"] == "peak":
                samples = peaking_eq(samples, RATE, band["frequency_hz"], band["gain_db"], band["q"])
            else:
                raise ValueError(f"지원하지 않는 EQ 종류다: {band['type']}")
        channels.append(samples)
    return np.array(channels).T


def bursts(audio, gap_seconds=.4):
    groups = []
    for time in onsets(audio):
        if groups and time - groups[-1][-1] <= gap_seconds:
            groups[-1].append(time)
        else:
            groups.append([time])
    return groups


def build_smg(sources, settings, corner_hz):
    """연사마다 울림이 온전한 마지막 발을 골라 변주로 만들고 EQ와 피크 누르기를 적용한다."""
    ends = [cut(audio, group[-1], settings["seconds"], settings["fade_seconds"])
            for audio in sources for group in bursts(audio) if len(group) >= 2]
    if len(ends) < 3:
        raise ValueError("기관단총 원본에서 연사 끝발을 충분히 찾지 못했다.")
    shots = []
    for piece in ends:
        shaped = fade_out(equalize(highpass(piece, corner_hz), settings["eq"]), settings["fade_seconds"])
        shots.append(limit(shaped, settings["limiter_drive_db"], settings["limiter_release_seconds"],
                           settings["limiter_ceiling"]))
    return shots


def build_shotgun(sources, settings):
    shots = []
    for variant in range(settings["variants"]):
        total = np.zeros((int(2.0 * RATE), 2))
        for audio, layer in zip(sources, settings["layers"]):
            piece = level(cut(audio, onsets(audio)[variant], 2.0, .5)) * layer["gain"]
            begin = int(layer["delay_seconds"] * RATE)
            count = min(len(piece), len(total) - begin)
            total[begin:begin + count] += piece[:count]
        shortened = fade_out(total[:int(settings["seconds"] * RATE)], settings["fade_seconds"])
        shots.append(limit(shortened, settings["limiter_drive_db"], settings["limiter_release_seconds"],
                           settings["limiter_ceiling"]))
    return shots


def highpass(audio, corner_hz):
    padded = np.concatenate([audio, np.zeros((RATE, 2))])
    frequency = np.fft.rfftfreq(len(padded), 1 / RATE)
    gain = 1 / (1 + (corner_hz / np.maximum(frequency, 1)) ** 4)
    return np.fft.irfft(np.fft.rfft(padded, axis=0) * gain[:, None], len(padded), axis=0)[:len(audio)]


def strongest(audio, times, gap_seconds=1.0):
    """서로 gap_seconds 넘게 떨어진 발생 지점을 센 순서로 고른다."""
    ranked = sorted(times, key=lambda t: -np.abs(audio[int(t * RATE):int((t + .05) * RATE)]).max())
    found = []
    for time in ranked:
        if all(abs(time - other) > gap_seconds for other in found):
            found.append(time)
    return found


def resample(piece, ratio):
    """재생 속도를 ratio배로 바꾼다. 1보다 작으면 음높이가 내려가고 길어진다."""
    position = np.arange(int(len(piece) / ratio)) * ratio
    return np.stack([np.interp(position, np.arange(len(piece)), channel) for channel in piece.T], 1)


def lowpass(piece, frequency_hz, passes):
    channels = []
    for channel in piece.T:
        samples = channel.tolist()
        for _ in range(passes):
            samples = biquad(samples, RATE, "lowpass", frequency_hz)
        channels.append(samples)
    return np.array(channels).T


def shaped_hit(audio, time, settings, corner_hz):
    """킥·폭발 층 하나를 만든다. 음높이와 대역을 정한 뒤 끝을 닫고 필요하면 피크를 1로 맞춘다."""
    ratio = settings.get("pitch_ratio", 1)
    whole = cut(audio, time, settings["seconds"] * ratio + .01, .01)
    piece = resample(highpass(whole, settings.get("highpass_hz", corner_hz)), ratio)[:int(settings["seconds"] * RATE)]
    if "lowpass_hz" in settings:
        piece = lowpass(piece, settings["lowpass_hz"], settings.get("lowpass_passes", 1))
    piece = fade_out(piece, settings["fade_seconds"])
    piece[:48] *= np.linspace(0, 1, 48)[:, None]
    if "limiter_drive_db" in settings:
        # 층마다 순간 피크만 눌러 폭발 몸통을 올린다. 긴 꼬리는 누른 뒤 다시 닫는다.
        piece = limit(piece, settings["limiter_drive_db"], settings.get("limiter_release_seconds", .05), 1.0)
        if "refade_seconds" in settings:
            piece = fade_out(piece, settings["refade_seconds"])
    return piece / np.abs(piece).max() if settings.get("peak_each") else piece


def build_layer(audio, settings, corner_hz):
    """한 녹음의 발생 지점마다 변주 하나를 만든다. delay_seconds는 파일 앞 무음이다."""
    hits = onsets(audio)
    if settings.get("select") == "strongest":
        hits = strongest(audio, hits)
    if len(hits) < settings["count"]:
        raise ValueError(f"층의 발생 지점이 부족하다: {settings['name']} {len(hits)}개")
    offset = settings.get("offset_seconds", 0)
    pieces = []
    for time in hits[:settings["count"]]:
        if "pitch_ratio" in settings or settings.get("peak_each") or "limiter_drive_db" in settings:
            piece = shaped_hit(audio, time, settings, corner_hz)
        else:
            whole = cut(audio, time, offset + settings["seconds"], settings["fade_seconds"])
            piece = whole[int(offset * RATE):].copy()
            piece[:96] *= np.linspace(0, 1, 96)[:, None]
            piece = highpass(piece, corner_hz)
            if "lowpass_hz" in settings:
                # 저음 층은 중저음·고음을 덮지 않도록 위를 덜어낸 뒤 줄어든 길이를 다시 닫는다.
                piece = lowpass(piece, settings["lowpass_hz"], 1)
                piece = fade_out(piece, settings["fade_seconds"])
        silence = np.zeros((int(settings.get("delay_seconds", 0) * RATE), 2))
        pieces.append(np.concatenate([silence, piece]))
    return pieces


def build_ricochets(audio, settings, corner_hz):
    """모음 녹음에서 지정한 구간을 잘라 도탄 변주를 만든다. 앞 무음은 탄이 날아간 시간이다."""
    silence = np.zeros((int(settings["delay_seconds"] * RATE), 2))
    pieces = []
    for start, end in settings["regions_seconds"]:
        if not 0 <= start < end <= len(audio) / RATE + .01:
            raise ValueError(f"도탄 구간이 원본 범위를 벗어났다: {start}~{end}")
        piece = fade_out(highpass(audio[int(start * RATE):int(end * RATE)], corner_hz), settings["fade_seconds"])
        piece[:96] *= np.linspace(0, 1, 96)[:, None]
        pieces.append(np.concatenate([silence, piece]))
    return pieces


def build_blast_layer(audio, settings, corner_hz, peak):
    """Overdrive 에너지 폭발의 층 하나를 만든다. 원본 구간을 직접 지정하고 delay_seconds는 파일 앞 무음이다."""
    ratio = settings.get("pitch_ratio", 1)
    start = settings["start_seconds"]
    piece = highpass(audio[int(start * RATE):int((start + settings["seconds"] * ratio) * RATE)],
                     settings.get("highpass_hz", corner_hz))
    if ratio != 1:
        piece = resample(piece, ratio)
    if "lowpass_hz" in settings:
        piece = lowpass(piece, settings["lowpass_hz"], 2)
    piece = fade_out(piece, settings["fade_seconds"])
    count = int(settings.get("fadein_seconds", .002) * RATE)
    piece[:count] *= np.linspace(0, 1, count)[:, None] ** 2
    piece = piece / np.abs(piece).max()
    if "limiter_drive_db" in settings:
        piece = limit(piece, settings["limiter_drive_db"], .08, 1.0)
        piece = fade_out(piece, settings["fade_seconds"] * .6)
    silence = np.zeros((int(settings.get("delay_seconds", 0) * RATE), 2))
    return np.concatenate([silence, piece * peak / np.abs(piece).max()])


def check_license(sources_root, relative):
    group = sources_root / Path(relative).parts[0]
    record = json.loads((group / "source.json").read_text(encoding="utf-8"))
    if record.get("license") not in ("CC0-1.0", "SONNISS-GDC-2.0"):
        raise ValueError(f"지원하지 않는 라이선스 원본이다: {relative}")


def write_wav(path, audio):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as output:
        output.setparams((2, 2, RATE, 0, "NONE", ""))
        output.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())


def scaled(group, peak):
    """같은 총의 파일끼리 상대 음량을 유지하며 가장 큰 피크를 peak에 맞춘다."""
    factor = peak / max(np.abs(piece).max() for piece in group)
    return [piece * factor for piece in group]


def build(recipe, sources_root, output):
    source_root = sources_root / recipe["source_group"]
    check_license(sources_root, recipe["source_group"])
    smg = recipe["smg"]
    smg_shots = scaled(build_smg([load(source_root / name) for name in smg["sources"]], smg, recipe["highpass_hz"]),
                       recipe["peak"])
    shotgun = recipe["shotgun"]
    shots = scaled(build_shotgun([load(source_root / row["source"]) for row in shotgun["layers"]], shotgun),
                   recipe["peak"])
    if "final_limiter_drive_db" in smg:
        # 폭발 층을 올릴 여유를 만들도록 총성 본체의 순간 피크를 한 번 더 누른다.
        smg_shots = [limit(piece, smg["final_limiter_drive_db"], .04, recipe["peak"]) for piece in smg_shots]
    files = {"gun_fire": [f"smg_shot_{i + 1:02}.wav" for i in range(len(smg_shots))],
             "shotgun_fire": [f"shotgun_shot_{i + 1}.wav" for i in range(len(shots))]}
    for names, pieces in zip(files.values(), (smg_shots, shots)):
        for name, piece in zip(names, pieces):
            write_wav(output / name, piece)
    events = {name: [{"files": names, "volume": recipe["events"][name]["volume"]}] for name, names in files.items()}
    events["gun_fire_tail"] = []
    ricochet = recipe["ricochet"]
    check_license(sources_root, ricochet["source"])
    pieces = scaled(build_ricochets(load(sources_root / ricochet["source"]), ricochet, recipe["highpass_hz"]),
                    recipe["peak"])
    names = [f"ricochet_{i + 1}.wav" for i in range(len(pieces))]
    for name, piece in zip(names, pieces):
        write_wav(output / name, piece)
    events["gun_ricochet"] = [{"files": names, "volume": recipe["events"]["gun_ricochet"]["volume"]}]
    for event, rows in recipe.get("layers", {}).items():
        for row in rows:
            check_license(sources_root, row["source"])
            pieces = scaled(build_layer(load(sources_root / row["source"]), row, recipe["highpass_hz"]),
                            recipe["peak"])
            names = [f"{row['name']}_{i + 1}.wav" for i in range(len(pieces))]
            for name, piece in zip(names, pieces):
                write_wav(output / name, piece)
            entry = {"files": names, "volume": row["volume"]}
            if "cooldown_seconds" in row:
                entry["cooldown_seconds"] = row["cooldown_seconds"]
            events[event].append(entry)
    for event, settings in recipe["events"].items():
        # 층을 모두 합친 뒤의 크기를 맞추는 사건 전체 배율이다.
        for layer in events.get(event, []):
            layer["volume"] = round(layer["volume"] * settings.get("master_gain", 1), 4)
    blast = recipe["energy_blast"]
    events["gun_explosion"] = []
    for row in blast["layers"]:
        check_license(sources_root, row["source"])
        name = f"energy_blast_{row['name']}.wav"
        write_wav(output / name, build_blast_layer(load(sources_root / row["source"]), row,
                                                   recipe["highpass_hz"], recipe["peak"]))
        events["gun_explosion"].append({"files": [name], "volume": round(row["volume"] * blast.get("master_gain", 1), 4),
                                        "rate_jitter": blast["rate_jitter"]})
    return events


def connect(bank_path, output, events, settings):
    """bank를 history/에 백업한 뒤 발사 사건과 파일 별칭만 바꾼다."""
    bank = json.loads(bank_path.read_text(encoding="utf-8"))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = bank_path.parent / "history" / f"bank_before_gun_fire_{stamp}.json"
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(bank_path, backup)
    for event, layers in events.items():
        # 재생 간격·덕킹처럼 사건 전체에 거는 값은 settings에서 가져온다.
        bank["events"][event] = {"cooldown_seconds": 0, **settings.get(event, {}), "layers": layers}
        for name in (name for layer in layers for name in layer["files"]):
            relative = os.path.relpath((output / name).resolve(), bank_path.parent.resolve())
            bank.setdefault("files", {})[name] = Path(relative).as_posix()
    bank_path.write_text(json.dumps(bank, ensure_ascii=False, indent=2), encoding="utf-8")
    return backup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recipe", type=Path, default=RECIPE)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--connect", action="store_true", help="로컬 선택 bank의 발사 사건을 교체한다")
    args = parser.parse_args()
    recipe = json.loads(args.recipe.read_text(encoding="utf-8"))
    output = args.output or ROOT / recipe["output_directory"]
    events = build(recipe, ROOT / "data/source/audio/sources", output)
    (output / "processing.json").write_text(json.dumps(recipe, ensure_ascii=False, indent=2), encoding="utf-8")
    count = sum(len(layer["files"]) for layers in events.values() for layer in layers)
    print(f"발사음 {count}개: {output}")
    if args.connect:
        print(f"bank 연결, 백업: {connect(BANK, output, events, {'gun_explosion': recipe['energy_blast']['bank']})}")


if __name__ == "__main__":
    main()
