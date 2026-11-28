// 군집 입력을 재사용 저장소에 패킹하고 기존 Compute 프로그램에 제출한다.
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <new>
#include <vector>
#include "crowd_buffers.h"

#ifdef _WIN32
#define GL_CALL __stdcall
#else
#define GL_CALL
#endif

PyObject* crowd_playback(PyObject*, PyObject* args);
PyObject* crowd_select(PyObject*, PyObject* args);

namespace {
struct PythonError {};
struct Ref {
    PyObject* value;
    explicit Ref(PyObject* p) : value(p) { if (!p) throw PythonError{}; }
    ~Ref() { Py_DECREF(value); }
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
};
double number(PyObject* p) {
    double v = PyFloat_AsDouble(p);
    if (PyErr_Occurred()) throw PythonError{};
    if (!std::isfinite(v)) { PyErr_SetString(PyExc_ValueError, "군집 입력은 유한 수여야 한다."); throw PythonError{}; }
    return v;
}
double attribute(PyObject* p, const char* name) { Ref v(PyObject_GetAttrString(p, name)); return number(v.value); }
std::uint32_t checked_size(std::size_t n) {
    if (n > static_cast<std::size_t>(std::numeric_limits<std::int32_t>::max())) {
        PyErr_SetString(PyExc_OverflowError, "군집 배치 크기 초과"); throw PythonError{};
    }
    return static_cast<std::uint32_t>(n);
}
struct Seed {
    double x, foot, scale, seconds;
    std::int32_t pose[4];
    double shadow_scale;
    std::uint64_t padding = 0;
};
static_assert(sizeof(Seed) == 64 && offsetof(Seed, shadow_scale) == 48);
struct Batch {
    std::vector<Seed> seeds;
    std::vector<std::pair<double, std::uint32_t>> shadows;
    std::vector<std::array<std::uint32_t, 2>> bodies, ranges;
    std::uint32_t shadow_count = 0, span_count = 0;
};
Batch& batch(PyObject* capsule) {
    auto* p = static_cast<Batch*>(PyCapsule_GetPointer(capsule, "FDrive.CrowdBatch"));
    if (!p) throw PythonError{};
    return *p;
}
void destroy(PyObject* capsule) { delete static_cast<Batch*>(PyCapsule_GetPointer(capsule, "FDrive.CrowdBatch")); }
PyObject* create(PyObject*, PyObject*) {
    auto* p = new (std::nothrow) Batch;
    if (!p) return PyErr_NoMemory();
    PyObject* result = PyCapsule_New(p, "FDrive.CrowdBatch", destroy);
    if (!result) delete p;
    return result;
}
void finish(Batch& out, bool sort) {
    if (sort) std::sort(out.shadows.begin(), out.shadows.end());
    out.shadow_count = checked_size(out.shadows.size());
    checked_size(out.seeds.size() + out.shadow_count);
    if (out.shadow_count) out.ranges.push_back({0, out.shadow_count});
    for (auto span : out.bodies) out.ranges.push_back({out.shadow_count + span[0], span[1]});
    out.span_count = checked_size(out.ranges.size());
    for (auto shadow : out.shadows) out.ranges.push_back({shadow.second, 0});
}
void prepare(Batch& out, PyObject* runs, PyObject* streams, double zoom, bool shadows, bool sort) {
    out.seeds.clear(); out.shadows.clear(); out.bodies.clear(); out.ranges.clear();
    out.shadow_count = out.span_count = 0;
    // groupby의 하위 반복자는 다음 그룹을 읽기 전에 소비해야 한다.
    Ref sequence(PyObject_GetIter(runs));
    while (PyObject* next = PyIter_Next(sequence.value)) {
        Ref item(next);
        Ref run(PySequence_Fast(item.value, "body_run 오류"));
        auto first = checked_size(out.seeds.size());
        for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(run.value); ++i) {
            Ref row(PySequence_Fast(PySequence_Fast_GET_ITEM(run.value, i), "군집 행 오류"));
            if (PySequence_Fast_GET_SIZE(row.value) != 6) {
                PyErr_SetString(PyExc_ValueError, "군집 행은 6개 항목이어야 한다."); throw PythonError{};
            }
            auto** items = PySequence_Fast_ITEMS(row.value);
            Ref playback(PySequence_Fast(items[4], "재생 정보 오류"));
            if (PySequence_Fast_GET_SIZE(playback.value) != 3) {
                PyErr_SetString(PyExc_ValueError, "재생 정보는 3개 항목이어야 한다."); throw PythonError{};
            }
            auto** pose = PySequence_Fast_ITEMS(playback.value);
            Ref profile(PyObject_GetAttrString(items[2], "profile"));
            Ref kind(PyObject_GetAttrString(profile.value, "kind"));
            Ref key(PyTuple_Pack(3, kind.value, pose[0], pose[1]));
            Ref definition(PyObject_GetItem(streams, key.value));
            Ref stream(PySequence_Fast(definition.value, "타일 스트림 오류"));
            if (PySequence_Fast_GET_SIZE(stream.value) != 4) {
                PyErr_SetString(PyExc_ValueError, "타일 스트림은 4개 항목이어야 한다."); throw PythonError{};
            }
            Seed seed{};
            seed.x = number(items[1]); seed.foot = number(items[0]);
            seed.scale = attribute(items[3], "scale") * zoom;
            seed.seconds = number(pose[2]); seed.shadow_scale = seed.scale;
            for (int n = 0; n < 4; ++n) {
                long value = PyLong_AsLong(PySequence_Fast_GET_ITEM(stream.value, n));
                if (PyErr_Occurred()) throw PythonError{};
                if (value < INT32_MIN || value > INT32_MAX) {
                    PyErr_SetString(PyExc_OverflowError, "타일 스트림 int32 초과"); throw PythonError{};
                }
                seed.pose[n] = static_cast<std::int32_t>(value);
            }
            if (shadows) {
                Ref alive(PyObject_GetAttrString(items[2], "alive"));
                int yes = PyObject_IsTrue(alive.value);
                if (yes < 0) throw PythonError{};
                if (yes) {
                    out.shadows.emplace_back(seed.foot, checked_size(out.seeds.size()));
                    if (seed.pose[3] < 0) seed.shadow_scale = std::max(4., attribute(profile.value, "hit_radius_pixels") * .45 * zoom);
                }
            }
            out.seeds.push_back(seed);
        }
        auto count = checked_size(out.seeds.size()) - first;
        if (count) out.bodies.push_back({first, count});
    }
    if (PyErr_Occurred()) throw PythonError{};
    finish(out, sort);
}

// 바인딩한 컨텍스트의 함수 포인터만 사용한다. GL 객체 수명은 Python 소유자에게 남긴다.
template<typename T> T function(PyObject* values, Py_ssize_t i) {
    void* pointer = PyLong_AsVoidPtr(PyTuple_GET_ITEM(values, i));
    if (PyErr_Occurred()) throw PythonError{};
    if (!pointer) { PyErr_SetString(PyExc_ValueError, "GL 함수 포인터가 없다."); throw PythonError{}; }
    return reinterpret_cast<T>(pointer);
}
void dispatch(const Batch& b, PyObject* functions, PyObject* config, PyObject* bounds) {
    if (!PyTuple_Check(functions) || PyTuple_GET_SIZE(functions) != 13 ||
        !PyTuple_Check(config) || PyTuple_GET_SIZE(config) != 8 ||
        !PyTuple_Check(bounds) || PyTuple_GET_SIZE(bounds) != 4) {
        PyErr_SetString(PyExc_ValueError, "GL 제출 설정 길이 오류"); throw PythonError{};
    }
    auto get = function<void(GL_CALL*)(unsigned, int*)>(functions, 0);
    auto bind = function<void(GL_CALL*)(unsigned, unsigned)>(functions, 1);
    auto data = function<void(GL_CALL*)(unsigned, std::intptr_t, const void*, unsigned)>(functions, 2);
    auto geti = function<void(GL_CALL*)(unsigned, unsigned, int*)>(functions, 3);
    auto get64 = function<void(GL_CALL*)(unsigned, unsigned, std::int64_t*)>(functions, 4);
    auto base = function<void(GL_CALL*)(unsigned, unsigned, unsigned)>(functions, 5);
    auto range = function<void(GL_CALL*)(unsigned, unsigned, unsigned, std::intptr_t, std::intptr_t)>(functions, 6);
    auto use = function<void(GL_CALL*)(unsigned)>(functions, 7);
    auto uniform4 = function<void(GL_CALL*)(int, double, double, double, double)>(functions, 8);
    auto uniform1 = function<void(GL_CALL*)(int, int)>(functions, 9);
    auto compute = function<void(GL_CALL*)(unsigned, unsigned, unsigned)>(functions, 10);
    auto barrier = function<void(GL_CALL*)(unsigned)>(functions, 11);
    auto flush = function<void(GL_CALL*)()>(functions, 12);
    long cfg[8]; double area[4];
    for (int i = 0; i < 8; ++i) { cfg[i] = PyLong_AsLong(PyTuple_GET_ITEM(config, i)); if (PyErr_Occurred()) throw PythonError{}; }
    for (int i = 0; i < 4; ++i) area[i] = number(PyTuple_GET_ITEM(bounds, i));
    constexpr unsigned COPY = 0x8F37, STORAGE = 0x90D2, BINDING = 0x90D3, STREAM = 0x88E0;
    int old_copy, old_storage, old_program;
    get(COPY, &old_copy);
    bind(COPY, cfg[0]); data(COPY, b.seeds.size() * sizeof(Seed), b.seeds.data(), STREAM);
    bind(COPY, cfg[2]); data(COPY, b.ranges.size() * 8, b.ranges.data(), STREAM);
    bind(COPY, cfg[3]); data(COPY, (b.seeds.size() + b.shadow_count) * 32, nullptr, STREAM);
    bind(COPY, cfg[4]); data(COPY, b.span_count * 16, nullptr, STREAM);
    bind(COPY, old_copy);
    get(0x8B8D, &old_program); get(BINDING, &old_storage);
    int old[5]; std::int64_t start[5]{}, size[5]{};
    for (unsigned i = 0; i < 5; ++i) {
        geti(BINDING, i, &old[i]);
        if (old[i]) { get64(0x90D4, i, &start[i]); get64(0x90D5, i, &size[i]); }
        base(STORAGE, i, cfg[i]);
    }
    bind(STORAGE, old_storage);
    use(cfg[5]); uniform4(cfg[6], area[0], area[1], area[2], area[3]);
    uniform1(cfg[7], b.shadow_count);
    compute(b.span_count, 1, 1); barrier(0x2000 | 0x40);
    use(old_program);
    for (unsigned i = 0; i < 5; ++i) {
        if (size[i]) range(STORAGE, i, old[i], start[i], size[i]);
        else base(STORAGE, i, old[i]);
    }
    bind(STORAGE, old_storage); flush();
}
// 결과 구간 표를 만들고, 함수 포인터가 있으면 제출한다.
PyObject* publish(Batch& b, PyObject* functions, PyObject* config, PyObject* bounds) {
    Ref slots(PyDict_New());
    for (std::uint32_t i = 0; i < b.span_count; ++i) {
        Ref key(PyLong_FromUnsignedLong(b.ranges[i][0])), value(PyLong_FromUnsignedLong(i));
        if (PyDict_SetItem(slots.value, key.value, value.value) < 0) throw PythonError{};
    }
    // 결과 객체까지 준비한 뒤 GL을 변경하여 Python 오류가 반쪽 제출을 남기지 않게 한다.
    Ref result(Py_BuildValue("IIOK", b.shadow_count, checked_size(b.seeds.size()), slots.value,
                            static_cast<unsigned long long>(b.seeds.size() * 64 + b.ranges.size() * 8)));
    if (b.span_count && functions != Py_None) dispatch(b, functions, config, bounds);
    return Py_NewRef(result.value);
}
// 정렬된 배열 입력에서 prepare와 같은 Seed를 만든다. 구간은 계층 렌더처럼 종류와 개별 렌더 적에서 끊는다.
void pack(Batch& b, PyObject* args, PyObject*& functions, PyObject*& config, PyObject*& bounds) {
    Buffer records, rows, slots, layers, xs, foots, motions, directions, seconds, flags, streams, scales, radii;
    PyObject* capsule = nullptr;
    Py_ssize_t stride = 0, health = 0, deferred = 0;
    int motion_count = 0, shadows = 0, sort = 0;
    if (!PyArg_ParseTuple(args, "Oy*nnny*y*y*y*y*y*y*y*y*y*iy*y*ppOOO", &capsule, &records.view, &stride, &health,
            &deferred, &rows.view, &slots.view, &layers.view, &xs.view, &foots.view, &motions.view,
            &directions.view, &seconds.view, &flags.view, &streams.view, &motion_count, &scales.view, &radii.view,
            &shadows, &sort, &functions, &config, &bounds)) throw PythonError{};
    const auto fail = [](const char* message) { PyErr_SetString(PyExc_ValueError, message); throw PythonError{}; };
    const Py_ssize_t count = rows.view.len / 8, slot_count = scales.view.len / 8;
    if (stride <= 0 || motion_count <= 0 || health < 0 || health + 8 > stride || deferred < 0 || deferred >= stride
            || slots.view.len != count * 4 || layers.view.len != count * 4 || xs.view.len != count * 8
            || foots.view.len != count * 8 || motions.view.len != count || directions.view.len != count
            || seconds.view.len != count * 8 || flags.view.len != count || radii.view.len != slot_count * 8
            || streams.view.len != slot_count * motion_count * 8 * 16)
        fail("군집 배열 패킹 버퍼 크기가 일치하지 않는다.");
    b.seeds.clear(); b.shadows.clear(); b.bodies.clear(); b.ranges.clear();
    b.shadow_count = b.span_count = 0;
    const Py_ssize_t record_count = records.view.len / stride;
    std::uint32_t first = 0;
    std::int32_t run_layer = 0;
    const auto close_run = [&]() {
        const auto length = checked_size(b.seeds.size()) - first;
        if (length) b.bodies.push_back({first, length});
        first = checked_size(b.seeds.size());
    };
    for (Py_ssize_t i = 0; i < count; ++i) {
        if (!data<std::uint8_t>(flags)[i]) { close_run(); continue; }
        const auto row = data<std::int64_t>(rows)[i];
        const auto slot = data<std::int32_t>(slots)[i];
        const auto layer = data<std::int32_t>(layers)[i];
        const int motion = data<std::int8_t>(motions)[i], direction = data<std::int8_t>(directions)[i];
        if (row < 0 || row >= record_count || slot < 0 || slot >= slot_count || motion < 0 || motion >= motion_count
                || direction < 0 || direction >= 8) fail("군집 행의 번호가 범위를 벗어났다.");
        if (b.seeds.size() != first && layer != run_layer) close_run();
        run_layer = layer;
        const auto* stream = data<std::int32_t>(streams) + ((slot * motion_count + motion) * 8 + direction) * 4;
        if (stream[1] <= 0) fail("군집 아틀라스에 없는 자세다.");
        Seed seed{};
        seed.x = data<double>(xs)[i]; seed.foot = data<double>(foots)[i];
        seed.scale = data<double>(scales)[slot]; seed.seconds = data<double>(seconds)[i];
        seed.shadow_scale = seed.scale;
        if (!std::isfinite(seed.x) || !std::isfinite(seed.foot) || !std::isfinite(seed.scale)
                || !std::isfinite(seed.seconds)) fail("군집 입력은 유한 수여야 한다.");
        std::copy(stream, stream + 4, seed.pose);
        const char* record = data<const char>(records) + row * stride;
        std::int64_t hp;
        std::memcpy(&hp, record + health, 8);
        if (shadows && (hp > 0 || record[deferred])) {
            b.shadows.emplace_back(seed.foot, checked_size(b.seeds.size()));
            if (seed.pose[3] < 0) seed.shadow_scale = data<double>(radii)[slot];
        }
        b.seeds.push_back(seed);
    }
    close_run();
    finish(b, sort != 0);
}
PyObject* pack_submit(PyObject*, PyObject* args) {
    try {
        if (PyTuple_GET_SIZE(args) < 1) { PyErr_SetString(PyExc_TypeError, "배치 저장소가 필요하다."); return nullptr; }
        Batch& b = batch(PyTuple_GET_ITEM(args, 0));
        PyObject *functions = nullptr, *config = nullptr, *bounds = nullptr;
        pack(b, args, functions, config, bounds);
        return publish(b, functions, config, bounds);
    } catch (const PythonError&) { return nullptr; }
      catch (const std::bad_alloc&) { return PyErr_NoMemory(); }
      catch (...) { PyErr_SetString(PyExc_RuntimeError, "C++ 군집 배열 배치 실패"); return nullptr; }
}
PyObject* prepare_submit(PyObject*, PyObject* args) {
    PyObject *capsule, *runs, *streams, *functions, *config, *bounds;
    double zoom; int shadows, sort;
    if (!PyArg_ParseTuple(args, "OOOdppOOO", &capsule, &runs, &streams, &zoom, &shadows, &sort, &functions, &config, &bounds)) return nullptr;
    try {
        if (!std::isfinite(zoom)) { PyErr_SetString(PyExc_ValueError, "zoom은 유한 수여야 한다."); throw PythonError{}; }
        Batch& b = batch(capsule);
        prepare(b, runs, streams, zoom, shadows != 0, sort != 0);
        return publish(b, functions, config, bounds);
    } catch (const PythonError&) { return nullptr; }
      catch (const std::bad_alloc&) { return PyErr_NoMemory(); }
      catch (...) { PyErr_SetString(PyExc_RuntimeError, "C++ 군집 배치 실패"); return nullptr; }
}
PyObject* snapshot(PyObject*, PyObject* capsule) {
    try {
        Batch& b = batch(capsule);
        return Py_BuildValue("y#y#", b.seeds.empty() ? "" : reinterpret_cast<const char*>(b.seeds.data()),
                             static_cast<Py_ssize_t>(b.seeds.size() * 64),
                             b.ranges.empty() ? "" : reinterpret_cast<const char*>(b.ranges.data()),
                             static_cast<Py_ssize_t>(b.ranges.size() * 8));
    } catch (const PythonError&) { return nullptr; }
}
PyMethodDef methods[] = {
    {"create", create, METH_NOARGS, "재사용 CPU 배치 저장소 생성"},
    {"prepare_submit", prepare_submit, METH_VARARGS, "군집 패킹·업로드·Compute 제출"},
    {"snapshot", snapshot, METH_O, "검증용 패킹 바이트 복사"},
    {"playback", crowd_playback, METH_VARARGS, "적 레코드의 재생 자세 계산"},
    {"select", crowd_select, METH_VARARGS, "군집 후보 선별·정렬"},
    {"pack_submit", pack_submit, METH_VARARGS, "배열 입력 패킹·제출"},
    {nullptr, nullptr, 0, nullptr}
};
PyModuleDef module = {PyModuleDef_HEAD_INIT, "_fdrive_render_batch", nullptr, -1, methods};
}
PyMODINIT_FUNC PyInit__fdrive_render_batch() { return PyModule_Create(&module); }
