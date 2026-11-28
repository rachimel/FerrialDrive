"""RenderDoc을 주입한 별도 프로세스에서 기존 교전 복원 입력을 캡처한다."""

import ctypes as ct
import io
import json
import os
from pathlib import Path
import runpy
import sys
from time import perf_counter_ns


class RenderDocApi:
    def __init__(self, output):
        kernel = ct.WinDLL('kernel32')
        kernel.GetModuleHandleW.argtypes = [ct.c_wchar_p]
        kernel.GetModuleHandleW.restype = ct.c_void_p
        handle = kernel.GetModuleHandleW('renderdoc.dll')
        if not handle:
            raise RuntimeError('renderdoccmd capture로 프로세스를 먼저 주입해야 한다.')
        self.dll = ct.CDLL('renderdoc.dll',handle=handle)
        get = self.dll.RENDERDOC_GetAPI
        get.argtypes = [ct.c_int,ct.POINTER(ct.c_void_p)]
        get.restype = ct.c_int
        pointer = ct.c_void_p()
        if get(10600,ct.byref(pointer)) != 1:
            raise RuntimeError('RenderDoc API 1.6을 얻지 못했다.')
        api = ct.cast(pointer,ct.POINTER(ct.c_void_p))
        self.start = ct.CFUNCTYPE(None,ct.c_void_p,ct.c_void_p)(api[19])
        self.active = ct.CFUNCTYPE(ct.c_uint)(api[20])
        self.end = ct.CFUNCTYPE(ct.c_uint,ct.c_void_p,ct.c_void_p)(api[21])
        self.count = ct.CFUNCTYPE(ct.c_uint)(api[13])
        ct.CFUNCTYPE(None,ct.c_uint,ct.c_uint)(api[8])(0,0)
        ct.CFUNCTYPE(None,ct.c_char_p)(api[11])(str(output.resolve()).encode('utf8'))


def main():
    root = Path(__file__).resolve().parents[2]
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True,exist_ok=False)
    export_only = len(sys.argv)>2 and sys.argv[2]=='export'
    api = None if export_only else RenderDocApi(output/'combat')
    ns = runpy.run_path(str(root/'tests/hardware_profile_benchmark.py'))
    from ferrial_drive.diagnostics import frame_benchmark
    original = frame_benchmark.benchmark_program
    report = {'frames':[], 'capture_control_cpu_ns':0, 'export_cpu_ns':0}

    def benchmark(app,canvas,**kwargs):
        from OpenGL import GL
        report.update(version=GL.glGetString(GL.GL_VERSION).decode(),
            renderer=GL.glGetString(GL.GL_RENDERER).decode(),
            profile_mask=int(GL.glGetIntegerv(GL.GL_CONTEXT_PROFILE_MASK)))
        print(json.dumps(report),flush=True)
        frame = 0
        if export_only:
            from ferrial_drive.diagnostics.mesh_target_snapshot import MeshTargetSnapshot
            snapshot = MeshTargetSnapshot(app.encounter_view.humanoid_mesh.mesh,output/'snapshot')
            from ferrial_drive.rendering.runtime_mesh_instances import RuntimeMeshInstances
            render = RuntimeMeshInstances._render
            def exporting(obj,rows,**options):
                if frame!=600 or obj.mesh is not snapshot.mesh or options.get('shadow'):
                    return render(obj,rows,**options)
                submit=obj.submit_elements
                def capture_inputs(*args):
                    started=perf_counter_ns()
                    snapshot.save_draw(obj,args)
                    report['export_cpu_ns']+=perf_counter_ns()-started
                    return submit(*args)
                obj.submit_elements=capture_inputs
                try:return render(obj,rows,**options)
                finally:obj.submit_elements=submit
            RuntimeMeshInstances._render=exporting
        step = kwargs.get('before_step')
        def before(*args):
            nonlocal frame
            frame=args[1]-kwargs['warmup']+1
            return step(*args) if step else None
        kwargs['before_step']=before
        draw=app.draw
        opengl=ct.WinDLL('opengl32')
        opengl.wglGetCurrentContext.restype=ct.c_void_p
        opengl.wglGetCurrentDC.restype=ct.c_void_p
        user=ct.WinDLL('user32')
        user.WindowFromDC.argtypes=[ct.c_void_p]
        user.WindowFromDC.restype=ct.c_void_p
        def wrapped():
            selected=api is not None and frame in (600,601)
            context=opengl.wglGetCurrentContext() if frame==601 else None
            window=user.WindowFromDC(opengl.wglGetCurrentDC()) if frame==601 else None
            if selected:
                started=perf_counter_ns()
                api.start(context,window)
                entry={'frame':frame,'explicit_handles':frame==601,'started':bool(api.active())}
                report['capture_control_cpu_ns']+=perf_counter_ns()-started
            result=draw()
            if selected:
                canvas.pico.SDL_RenderFlush(canvas.pico.renderer)
                started=perf_counter_ns()
                entry.update(saved=bool(api.end(context,window)) if entry['started'] else False,
                             capture_count=api.count())
                report['capture_control_cpu_ns']+=perf_counter_ns()-started
                report['frames'].append(entry)
                print(json.dumps(entry),flush=True)
            return result
        app.draw=wrapped
        try:return original(app,canvas,**kwargs)
        finally:
            app.draw=draw
            if export_only:RuntimeMeshInstances._render=render
    frame_benchmark.benchmark_program=benchmark
    sys.argv=[str(root/'tests/hardware_profile_benchmark.py'),'--scenario','combat','--report-replay',
        str(root/'output/performance/enemy_1000_20261127/baseline_a/combat-input.json'),
        '--enemy-count','1000','--enemy-spacing-m','24','--player-hp','100000',
        '--warmup','30','--frames','630','--target-fps','60','--unpaced','--no-resource-limits',
        '--gpu-profile','none','--mute','--replay-checkpoints','600','--worker','--output',str(output)]
    sys.stdin=io.StringIO('{"verified":true,"enabled":false}\n')
    try:return ns['main']()
    finally:
        report['capture_count']=api.count() if api else 0
        (output/'renderdoc_capture.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')


if __name__=='__main__':
    raise SystemExit(main())
