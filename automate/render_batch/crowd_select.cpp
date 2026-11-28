// 화면 후보를 거르고 군집 대상을 정한 뒤 (종류 층, 발 위치) 순서로 안정 정렬한다.
// 규칙의 기준은 ferrial_drive/combat/encounter_view.py의 EncounterView._draw다.
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <new>
#include <vector>
#include "crowd_buffers.h"

namespace {
constexpr int ACTIVE = 2;
constexpr int DIRECTIONS = 8;
}

PyObject* crowd_select(PyObject*, PyObject* args) {
    Buffer records, offsets, rows, slots, layers, xs, foots, motions, directions, streams, order, flags;
    Py_ssize_t stride = 0, locked_row = -1;
    int motion_count = 0, shared = 0;
    double width, height, candidate_margin, margin, px, py, distance;
    if (!PyArg_ParseTuple(args, "y*ny*y*y*y*y*y*y*y*y*iddddpdddnw*w*", &records.view, &stride, &offsets.view,
                          &rows.view, &slots.view, &layers.view, &xs.view, &foots.view, &motions.view,
                          &directions.view, &streams.view, &motion_count, &width, &height, &candidate_margin, &margin,
                          &shared, &px, &py, &distance, &locked_row, &order.view, &flags.view)) return nullptr;
    const Py_ssize_t count = rows.view.len / 8;
    if (stride <= 0 || motion_count <= 0 || offsets.view.len != 3 * 8 || slots.view.len != count * 4
            || layers.view.len != count * 4 || xs.view.len != count * 8 || foots.view.len != count * 8
            || motions.view.len != count || directions.view.len != count || order.view.len != count * 4
            || flags.view.len != count || streams.view.len % (motion_count * DIRECTIONS * 16) != 0)
        return invalid("군집 선별 버퍼 크기가 일치하지 않는다.");
    const auto* offset = data<std::int64_t>(offsets);  // x, y, phase
    for (int i = 0; i < 3; ++i)
        if (offset[i] < 0 || offset[i] + (i == 2 ? 1 : 8) > stride) return invalid("적 레코드 오프셋이 범위를 벗어났다.");
    const Py_ssize_t record_count = records.view.len / stride;
    const Py_ssize_t slot_count = streams.view.len / (motion_count * DIRECTIONS * 16);
    const auto* row = data<std::int64_t>(rows);
    const auto* slot = data<std::int32_t>(slots);
    const auto* layer = data<std::int32_t>(layers);
    const auto* x = data<double>(xs);
    const auto* foot = data<double>(foots);
    const auto* motion = data<std::int8_t>(motions);
    const auto* direction = data<std::int8_t>(directions);
    const auto* stream = data<std::int32_t>(streams);

    const auto inside = [&](Py_ssize_t i, double pad) {
        return -pad <= x[i] && x[i] <= width + pad && -pad <= foot[i] && foot[i] <= height + pad;
    };
    try {
        std::vector<std::int32_t> placed;
        std::vector<std::uint8_t> crowd(static_cast<std::size_t>(count), 0);
        placed.reserve(static_cast<std::size_t>(count));
        for (Py_ssize_t i = 0; i < count; ++i) {
            if (row[i] < 0 || row[i] >= record_count || slot[i] < -1 || slot[i] >= slot_count)
                return invalid("적 행 또는 종류 번호가 범위를 벗어났다.");
            if (!inside(i, candidate_margin)) continue;
            const char* record = static_cast<const char*>(records.view.buf) + row[i] * stride;
            if (shared && slot[i] >= 0 && row[i] != locked_row) {
                double ex, ey;
                std::memcpy(&ex, record + offset[0], 8);
                std::memcpy(&ey, record + offset[1], 8);
                const double dx = ex - px, dy = ey - py;
                if (dx * dx + dy * dy > distance * distance) {
                    if (motion[i] < 0 || motion[i] >= motion_count || direction[i] < 0 || direction[i] >= DIRECTIONS)
                        return invalid("동작 또는 방향 번호가 범위를 벗어났다.");
                    // 스트림의 두 번째 값은 자세 수다. 0이면 군집 아틀라스에 없는 자세다.
                    crowd[i] = stream[((slot[i] * motion_count + motion[i]) * DIRECTIONS + direction[i]) * 4 + 1] > 0;
                }
            }
            const bool active = static_cast<std::int8_t>(record[offset[2]]) == ACTIVE;
            if ((!crowd[i] || active) && !inside(i, margin)) continue;
            placed.push_back(static_cast<std::int32_t>(i));
        }
        std::stable_sort(placed.begin(), placed.end(), [&](std::int32_t a, std::int32_t b) {
            return layer[a] != layer[b] ? layer[a] < layer[b] : foot[a] < foot[b];
        });
        auto* out_order = data<std::int32_t>(order);
        auto* out_flags = data<std::uint8_t>(flags);
        for (std::size_t k = 0; k < placed.size(); ++k) {
            out_order[k] = placed[k];
            out_flags[k] = crowd[static_cast<std::size_t>(placed[k])];
        }
        return PyLong_FromSize_t(placed.size());
    } catch (const std::bad_alloc&) { return PyErr_NoMemory(); }
}
