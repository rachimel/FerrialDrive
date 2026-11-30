"""DXGI가 제공하는 현재 프로세스의 어댑터별 메모리 사용량."""

import ctypes as ct
import os
from uuid import UUID


class AdapterDescription(ct.Structure):
    _fields_ = [("name", ct.c_wchar * 128), ("vendor", ct.c_uint), ("device", ct.c_uint),
                ("subsystem", ct.c_uint), ("revision", ct.c_uint), ("dedicated", ct.c_size_t),
                ("dedicated_system", ct.c_size_t), ("shared", ct.c_size_t),
                ("luid", ct.c_uint * 2), ("flags", ct.c_uint)]


class VideoMemoryInfo(ct.Structure):
    _fields_ = [(name, ct.c_uint64) for name in ("budget", "usage", "available", "reservation")]


def guid(value):
    return (ct.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le)


def method(obj, index, result, *arguments):
    table = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p)))[0]
    return ct.WINFUNCTYPE(result, ct.c_void_p, *arguments)(table[index])


def release(obj):
    method(obj, 2, ct.c_ulong)(obj)


def sample_if_pdh_missing(dxgi_memory, vram, *, always=False):
    """조회가 메인 스레드를 막을 수 있어 PDH 값이 없을 때만 부른다. always는 프레임 밖의 표본에 쓴다."""
    missing = vram.get("dedicated_bytes") is None and vram.get("shared_bytes") is None
    return dxgi_memory.sample() if always or missing else {}


class DxgiProcessMemory:
    def __init__(self, gl_vendor):
        self.adapters = []
        self.vendor = next((value for name, value in (("intel", 0x8086), ("nvidia", 0x10de), ("amd", 0x1002),
                            ("ati", 0x1002)) if name in gl_vendor.lower()), None)
        if os.name != "nt":
            return
        factory = ct.c_void_p()
        create = ct.WinDLL("dxgi").CreateDXGIFactory1
        create.argtypes = (ct.c_void_p, ct.c_void_p)
        if create(guid("770aae78-f26f-4dba-a829-253c83d1b387"), ct.byref(factory)):
            return
        try:
            enum_adapter = method(factory, 12, ct.c_long, ct.c_uint, ct.c_void_p)
            for index in range(32):
                adapter, adapter3 = ct.c_void_p(), ct.c_void_p()
                if enum_adapter(factory, index, ct.byref(adapter)):
                    break
                try:
                    desc = AdapterDescription()
                    if method(adapter, 10, ct.c_long, ct.c_void_p)(adapter, ct.byref(desc)) or desc.flags & 2:
                        continue
                    query_interface = method(adapter, 0, ct.c_long, ct.c_void_p, ct.c_void_p)
                    if not query_interface(adapter, guid("645967a4-1392-4310-a798-8053ce3e93fd"), ct.byref(adapter3)):
                        self.adapters.append((desc, adapter3))
                finally:
                    release(adapter)
        finally:
            release(factory)

    def sample(self):
        rows = []
        for desc, adapter in self.adapters:
            query = method(adapter, 14, ct.c_long, ct.c_uint, ct.c_uint, ct.c_void_p)
            row = {"adapter": desc.name, "vendor_id": desc.vendor, "dedicated_capacity_bytes": desc.dedicated}
            for group, name in enumerate(("local", "nonlocal")):
                info = VideoMemoryInfo()
                row[name + "_bytes"] = info.usage if not query(adapter, 0, group, ct.byref(info)) else None
            rows.append(row)
        matches = [row for row in rows if row["vendor_id"] == self.vendor and row["local_bytes"] is not None]
        selected = matches[0] if len(matches) == 1 else {}
        return {"available": bool(selected), "source": "DXGI QueryVideoMemoryInfo", "adapters": rows,
                "local_bytes": selected.get("local_bytes"), "nonlocal_bytes": selected.get("nonlocal_bytes"),
                "selected_adapter": selected.get("adapter"),
                "semantics": "GPU 어댑터의 로컬·비로컬 세그먼트 사용량이다. 통합 GPU의 로컬 값은 전용 VRAM으로 해석하지 않는다."}

    def close(self):
        for _, adapter in self.adapters:
            release(adapter)
        self.adapters.clear()
