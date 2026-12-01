// 적 레코드 버퍼에서 재생 자세(동작·방향·초)를 계산한다.
// 규칙의 기준은 ferrial_drive/combat/enemy_sprites.py의 EnemySprite.playback이다.
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include "crowd_buffers.h"

namespace {
// ferrial_drive/combat/crowd_playback.py의 인자 순서와 같다.
enum Offset { FX, FY, HEALTH, DEFERRED, DEATH, PHASE, BREAK_DURATION, REMAINING, PUSH_REMAINING, PUSH_DURATION,
              WALK_X, WALK_Y, WALK, ATTACK_KIND, OFFSET_COUNT };
enum Param { STRIDE, MOVE_CYCLE, DEATH_CYCLE, BREAK_SECONDS, HIT_SECONDS, PHASE_SECONDS,
             DEATH_MOTION = PHASE_SECONDS + 3, BREAK_MOTION, HIT_MOTION, MOVE_MOTION, ATTACK_SPANS };
constexpr int SPAN_WIDTH = 7;
// 근접 예고 값은 두 공격 구간 뒤에 놓는다. 곡선의 기준은 ferrial_drive/combat/attack_telegraph.py다.
enum Telegraph { MELEE_WINDUP, CUE_LEAD, STRIKE_SECONDS, HOLD_FRACTION, TELEGRAPH_COUNT };
constexpr int TELEGRAPH = ATTACK_SPANS + SPAN_WIDTH * 2;
constexpr int PARAM_COUNT = TELEGRAPH + TELEGRAPH_COUNT;
constexpr int WINDUP = 1, RECOVERY = 3, BREAK = 5, RANGED = 1;
constexpr double PI = 3.141592653589793;

template <class T> T read(const char* record, std::int64_t offset) {
    T value;
    std::memcpy(&value, record + offset, sizeof(T));
    return value;
}
std::int8_t direction(double x, double y) {
    const int index = static_cast<int>(std::floor(std::atan2(y, x) * 4 / PI + 0.5)) % 8;
    return static_cast<std::int8_t>(index < 0 ? index + 8 : index);
}
// Python의 float % 1과 같이 결과를 [0, 1]로 만든다.
double positive_fraction(double value) {
    double result = std::fmod(value, 1.0);
    if (result == 0) return 0.0;
    return result < 0 ? result + 1.0 : result;
}
}

PyObject* crowd_playback(PyObject*, PyObject* args) {
    Buffer records, offsets, rows, slots, params, motions, directions, seconds;
    Py_ssize_t stride = 0;
    if (!PyArg_ParseTuple(args, "y*ny*y*y*y*w*w*w*", &records.view, &stride, &offsets.view, &rows.view, &slots.view,
                          &params.view, &motions.view, &directions.view, &seconds.view)) return nullptr;
    const Py_ssize_t count = rows.view.len / 8;
    if (stride <= 0 || offsets.view.len != OFFSET_COUNT * 8 || params.view.len % (PARAM_COUNT * 8) != 0
            || slots.view.len != count * 4 || motions.view.len != count || directions.view.len != count
            || seconds.view.len != count * 8) return invalid("재생 자세 버퍼 크기가 일치하지 않는다.");
    const auto* offset = static_cast<const std::int64_t*>(offsets.view.buf);
    for (int i = 0; i < OFFSET_COUNT; ++i) {
        const int width = i == DEFERRED || i == PHASE || i == ATTACK_KIND ? 1 : 8;
        if (offset[i] < 0 || offset[i] + width > stride) return invalid("적 레코드 오프셋이 범위를 벗어났다.");
    }
    const auto* row = static_cast<const std::int64_t*>(rows.view.buf);
    const auto* slot = static_cast<const std::int32_t*>(slots.view.buf);
    const auto* table = static_cast<const double*>(params.view.buf);
    const Py_ssize_t record_count = records.view.len / stride, slot_count = params.view.len / (PARAM_COUNT * 8);
    auto* out_motion = static_cast<std::int8_t*>(motions.view.buf);
    auto* out_direction = static_cast<std::int8_t*>(directions.view.buf);
    auto* out_seconds = static_cast<double*>(seconds.view.buf);

    for (Py_ssize_t i = 0; i < count; ++i) {
        if (row[i] < 0 || row[i] >= record_count || slot[i] < 0 || slot[i] >= slot_count)
            return invalid("적 행 또는 종류 번호가 범위를 벗어났다.");
        const char* record = static_cast<const char*>(records.view.buf) + row[i] * stride;
        const double* param = table + slot[i] * PARAM_COUNT;
        const double fx = read<double>(record, offset[FX]), fy = read<double>(record, offset[FY]);
        double motion, value;
        std::int8_t facing = direction(fx, fy);
        const bool alive = read<std::int64_t>(record, offset[HEALTH]) > 0 || read<std::uint8_t>(record, offset[DEFERRED]);
        const int phase = read<std::int8_t>(record, offset[PHASE]);
        const double remaining = read<double>(record, offset[REMAINING]);
        const double push = read<double>(record, offset[PUSH_REMAINING]);
        if (!alive) {
            motion = param[DEATH_MOTION];
            value = std::max(0.0, param[DEATH_CYCLE] - read<double>(record, offset[DEATH]));
        } else if (phase == BREAK) {
            const double duration = param[BREAK_SECONDS];
            double total = read<double>(record, offset[BREAK_DURATION]);
            if (total == 0) total = duration;
            motion = param[BREAK_MOTION];
            value = std::min(std::max(0.0, total - remaining), duration - 1e-8);
        } else if (push > 0) {
            const double duration = read<double>(record, offset[PUSH_DURATION]);
            if (duration == 0) return invalid("넉백 지속 시간이 0이다.");
            motion = param[HIT_MOTION];
            value = std::max(0.0, 1 - push / duration) * param[HIT_SECONDS];
        } else {
            const double mx = read<double>(record, offset[WALK_X]), my = read<double>(record, offset[WALK_Y]);
            const int attack = read<std::int8_t>(record, offset[ATTACK_KIND]);
            const bool walking_recovery = phase == RECOVERY && attack == RANGED
                && param[PHASE_SECONDS + 2] - remaining >= .12 && std::hypot(mx, my) > 1e-6;
            if (phase >= WINDUP && phase <= RECOVERY && !walking_recovery) {
                const int index = phase - WINDUP;
                const double* span = param + ATTACK_SPANS + SPAN_WIDTH * (attack == RANGED);
                const double* telegraph = param + TELEGRAPH;
                const bool melee_windup = phase == WINDUP && attack != RANGED;
                const double duration = melee_windup ? telegraph[MELEE_WINDUP] : param[PHASE_SECONDS + index];
                if (duration == 0) return invalid("공격 단계 시간이 0이다.");
                double progress = 1 - remaining / duration;
                const double cue = telegraph[CUE_LEAD];
                if (melee_windup && cue > 0) {
                    const double hold = telegraph[HOLD_FRACTION], strike = telegraph[STRIKE_SECONDS];
                    if (remaining > cue) progress = hold * (duration - remaining) / (duration - cue);
                    else if (remaining > strike) progress = hold;
                    else progress = hold + (1 - hold) * (1 - remaining / strike);
                }
                const double fraction = std::min(.999999, std::max(0.0, progress));
                motion = span[0];
                value = (span[1 + index * 2] + span[2 + index * 2] * fraction) / 12;
            } else {
                const bool backwards = mx * fx + my * fy < -1e-6;
                const double walked = read<double>(record, offset[WALK]);
                if (!backwards && std::hypot(mx, my) > 1e-6) facing = direction(mx, my);
                motion = param[MOVE_MOTION];
                value = positive_fraction((backwards ? -walked : walked) / param[STRIDE]) * param[MOVE_CYCLE];
            }
        }
        out_motion[i] = static_cast<std::int8_t>(motion);
        out_direction[i] = facing;
        out_seconds[i] = value;
    }
    Py_RETURN_NONE;
}
