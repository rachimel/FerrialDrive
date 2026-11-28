// 배열 입력 함수가 함께 쓰는 버퍼 수명·오류 도우미.
#pragma once
#include <Python.h>

struct Buffer {
    Py_buffer view{};
    Buffer() = default;
    Buffer(const Buffer&) = delete;
    Buffer& operator=(const Buffer&) = delete;
    ~Buffer() { if (view.obj) PyBuffer_Release(&view); }
};
template <class T> T* data(const Buffer& buffer) { return static_cast<T*>(buffer.view.buf); }
inline PyObject* invalid(const char* message) {
    PyErr_SetString(PyExc_ValueError, message);
    return nullptr;
}
