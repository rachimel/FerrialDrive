"""같은 OpenGL 장치에서 이미 링크한 프로그램의 바이너리를 재사용한다."""

from collections import Counter
import ctypes as ct
from hashlib import sha256
import os
from pathlib import Path
from struct import Struct, error as StructError
from tempfile import NamedTemporaryFile

from ferrial_drive.diagnostics.gpu_profile import bind_gl


HEADER = Struct("<4sI32s")
MAGIC = b"FDG1"
MAX_BINARY_BYTES = 64 * 1024**2


class ProgramBinaryCache:
    def __init__(self, pico, directory):
        self.directory = Path(directory)
        self.memory = {}
        self.stats = Counter()
        uint, integer, pointer = ct.c_uint, ct.c_int, ct.c_void_p
        get_string = bind_gl(pico, "glGetString", ct.c_char_p, [uint])
        strings = tuple(get_string(name) or b"" for name in (0x1F00, 0x1F01, 0x1F02, 0x8B8C))
        version = strings[2].split(b" ", 1)[0].split(b".")[:2]
        if len(version) < 2 or not all(value.isdigit() for value in version):
            raise RuntimeError("OpenGL 컨텍스트 버전을 확인할 수 없다.")
        self.version = tuple(map(int, version))
        if self.version < (4, 1):
            raise RuntimeError("OpenGL 프로그램 바이너리는 4.1 이상에서 사용한다.")
        get_int = bind_gl(pico, "glGetIntegerv", None, [uint, pointer])
        count, profile = integer(), integer()
        get_int(0x87FE, ct.byref(count))
        if count.value < 1:
            raise RuntimeError("드라이버가 프로그램 바이너리 형식을 제공하지 않는다.")
        get_int(0x9126, ct.byref(profile))
        formats = (integer * count.value)()
        get_int(0x87FF, formats)
        self.formats = frozenset(formats)
        self.driver_key = b"\0".join((*strings, bytes(formats), str(profile.value).encode(), MAGIC))
        self._get_program = bind_gl(pico, "glGetProgramiv", None, [uint, uint, pointer])
        self._binary = bind_gl(pico, "glProgramBinary", None, [uint, uint, pointer, integer])
        self._get_binary = bind_gl(pico, "glGetProgramBinary", None, [uint, integer, pointer, pointer, pointer])
        self._hint = bind_gl(pico, "glProgramParameteri", None, [uint, uint, integer])

    def key(self, stages):
        digest = sha256(self.driver_key)
        for stage, source in stages:
            digest.update(stage.to_bytes(4, "little"))
            digest.update(len(source).to_bytes(8, "little"))
            digest.update(source)
        return digest.hexdigest()

    def restore(self, key, program):
        entry = self.memory.get(key)
        origin = "memory_hits" if entry is not None else "disk_hits"
        if entry is None:
            try:
                with (self.directory / f"{key}.bin").open("rb") as stream:
                    header = stream.read(HEADER.size)
                    payload = stream.read(MAX_BINARY_BYTES + 1)
                magic, format_, checksum = HEADER.unpack(header)
                if (magic == MAGIC and format_ in self.formats and 0 < len(payload) <= MAX_BINARY_BYTES
                        and checksum == sha256(payload).digest()):
                    entry = format_, payload
                else:
                    self.stats["rejected"] += 1
            except OSError:
                pass
            except StructError:
                self.stats["rejected"] += 1
        if entry is not None:
            format_, payload = entry
            self._binary(program, format_, payload, len(payload))
            linked = ct.c_int()
            self._get_program(program, 0x8B82, ct.byref(linked))
            if linked.value:
                self.stats[origin] += 1
                self.memory[key] = entry
                return True
            self.memory.pop(key, None)
            self.stats["rejected"] += 1
        return False

    def prepare_link(self, program):
        self._hint(program, 0x8257, 1)

    def save(self, key, program):
        self.stats["source_links"] += 1
        size = ct.c_int()
        self._get_program(program, 0x8741, ct.byref(size))
        if not 0 < size.value <= MAX_BINARY_BYTES:
            return
        data = ct.create_string_buffer(size.value)
        written, format_ = ct.c_int(), ct.c_uint()
        self._get_binary(program, size.value, ct.byref(written), ct.byref(format_), data)
        if not 0 < written.value <= size.value or format_.value not in self.formats:
            return
        payload = data.raw[:written.value]
        self.memory[key] = format_.value, payload
        temporary = None
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=self.directory, suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(HEADER.pack(MAGIC, format_.value, sha256(payload).digest()))
                stream.write(payload)
            os.replace(temporary, self.directory / f"{key}.bin")
            self.stats["disk_writes"] += 1
        except OSError:
            self.stats["disk_write_failures"] += 1
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass


def enable_program_cache(pico):
    cache = getattr(pico, "fdrive_program_cache", None)
    if cache is None:
        default = Path(__file__).resolve().parents[2] / "output" / "shader_cache"
        try:
            cache = ProgramBinaryCache(pico, os.getenv("FDRIVE_SHADER_CACHE_DIR") or default)
        except RuntimeError:
            return None
        pico.fdrive_program_cache = cache
    return cache
