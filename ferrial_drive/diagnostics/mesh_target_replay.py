"""저장한 인간형 제출 입력을 독립 Core 컨텍스트에서 재생한다. 본편 전환이 아니다."""
import argparse
import ctypes as ct
import json
from pathlib import Path
from time import perf_counter_ns
import numpy as np
from OpenGL import GL
from OpenGL.GL.shaders import compileProgram,compileShader
from pico2d import pico2d as p
from .renderdoc_capture import RenderDocApi


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('snapshot',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--capture',action='store_true')
    parser.add_argument('--flush',action='store_true')
    parser.add_argument('--flush-position', choices=('before_clear', 'after_clear', 'after_draw'))
    parser.add_argument('--skip-composite', action='store_true')
    args=parser.parse_args()
    flush_position = args.flush_position or ('after_clear' if args.flush else None)
    args.output.mkdir(parents=True,exist_ok=False)
    data=json.loads((args.snapshot/'snapshot.json').read_bytes())
    assert p.SDL_Init(p.SDL_INIT_VIDEO)==0
    for key,val in ((p.SDL_GL_CONTEXT_MAJOR_VERSION,4),(p.SDL_GL_CONTEXT_MINOR_VERSION,3),
                    (p.SDL_GL_CONTEXT_PROFILE_MASK,p.SDL_GL_CONTEXT_PROFILE_CORE)):
        assert p.SDL_GL_SetAttribute(key,val)==0
    window=p.SDL_CreateWindow(b'Human target Core diagnostic',50,50,512,512,p.SDL_WINDOW_OPENGL|p.SDL_WINDOW_HIDDEN)
    if not window:raise RuntimeError(p.SDL_GetError())
    context=p.SDL_GL_CreateContext(window)
    if not context:raise RuntimeError(p.SDL_GetError())
    result={'profile_mask':int(GL.glGetIntegerv(GL.GL_CONTEXT_PROFILE_MASK)),
            'version':GL.glGetString(GL.GL_VERSION).decode(),'renderer':GL.glGetString(GL.GL_RENDERER).decode(),
            'capture_control_cpu_ns':0,'capture_saved':False,'flush':args.flush,
            'flush_position':flush_position,'skip_composite':args.skip_composite,
            'scope':'실제 mesh/bones/materials/uniform/텍스처 입력. Core shader 문법과 독립 타깃 상태 관리, 시트 전체 bicubic 복사로 제한한 재현.'}
    try:
        assert result['profile_mask']==1
        api=RenderDocApi(args.output/'human') if args.capture else None
        def program(v,f):
            # sampler 유닛은 draw 전에 복원한다. 링크 직후의 기본 유닛 0 상태로 검증하지 않는다.
            return compileProgram(compileShader(v,GL.GL_VERTEX_SHADER),compileShader(f,GL.GL_FRAGMENT_SHADER),validate=False)
        vertex=(args.snapshot/'vertex.glsl').read_bytes().replace(b'430 compatibility',b'430 core')
        fragment=(args.snapshot/'fragment.glsl').read_bytes().replace(b'430 compatibility',b'430 core').replace(b'texture2D(',b'texture(')
        mesh_program=program(vertex,fragment)
        from ferrial_drive.rendering.pico_runtime_mesh import VERTEX_LAYOUT,VERTEX_DTYPE
        from ferrial_drive.rendering.bicubic import FRAGMENT_SHADER
        composite=program(b'''#version 430 core
out vec2 texel;
uniform vec2 atlasSize;
void main() {vec2 uv=vec2((gl_VertexID<<1)&2,gl_VertexID&2);texel=uv*atlasSize;gl_Position=vec4(uv*2.0-1.0,0,1);}
''',FRAGMENT_SHADER.replace(b'#version 120',b'#version 430 core').replace(b'varying vec2 texel;',b'in vec2 texel;\nout vec4 color;').replace(b'gl_FragColor',b'color').replace(b'texture2D(',b'texture('))
        vao=GL.glGenVertexArrays(1);GL.glBindVertexArray(vao)
        def buffer(target,path):
            handle=GL.glGenBuffers(1);GL.glBindBuffer(target,handle)
            value=np.load(path);GL.glBufferData(target,value.nbytes,value,GL.GL_STATIC_DRAW)
            return handle
        buffer(GL.GL_ARRAY_BUFFER,args.snapshot/'vertices.npy')
        buffer(GL.GL_ELEMENT_ARRAY_BUFFER,args.snapshot/'indices.npy')
        for loc,(name,_,width,kind) in enumerate(VERTEX_LAYOUT):
            GL.glEnableVertexAttribArray(loc)
            GL.glVertexAttribPointer(loc,width,kind,False,VERTEX_DTYPE.itemsize,ct.c_void_p(VERTEX_DTYPE.fields[name][1]))
        material=buffer(GL.GL_SHADER_STORAGE_BUFFER,args.snapshot/'materials.npy')
        bones=[buffer(GL.GL_SHADER_STORAGE_BUFFER,args.snapshot/f'bones_{i}.npy') for i in range(len(data['draws']))]
        textures=[]
        for item in data['textures']:
            unit,target=item['unit'],item['target'];w,h,d=item['size']
            handle=GL.glGenTextures(1);GL.glActiveTexture(GL.GL_TEXTURE0+unit);GL.glBindTexture(target,handle)
            levels=w.bit_length() if unit<2 else 1
            values=np.load(args.snapshot/f'texture_{unit}.npy')
            if unit<2:
                GL.glTexStorage3D(target,levels,item['format'],w,h,d)
                GL.glTexSubImage3D(target,0,0,0,0,w,h,d,GL.GL_RGBA,GL.GL_UNSIGNED_BYTE,values)
                GL.glGenerateMipmap(target)
            else:
                GL.glTexStorage2D(target,1,item['format'],w,h)
                GL.glTexSubImage2D(target,0,0,0,w,h,GL.GL_RGBA,GL.GL_UNSIGNED_BYTE,values)
            for key,val in item['params'].items():GL.glTexParameteri(target,int(key),val)
            textures.append((unit,target,handle))
        width,height=data['color_size']
        def target(depth):
            fbo=GL.glGenFramebuffers(1);GL.glBindFramebuffer(GL.GL_FRAMEBUFFER,fbo)
            tex=GL.glGenTextures(1);GL.glBindTexture(GL.GL_TEXTURE_2D,tex)
            GL.glTexStorage2D(GL.GL_TEXTURE_2D,1,GL.GL_RGBA8,width,height)
            GL.glTexParameteri(GL.GL_TEXTURE_2D,GL.GL_TEXTURE_MIN_FILTER,GL.GL_LINEAR)
            GL.glTexParameteri(GL.GL_TEXTURE_2D,GL.GL_TEXTURE_MAG_FILTER,GL.GL_LINEAR)
            GL.glFramebufferTexture2D(GL.GL_FRAMEBUFFER,GL.GL_COLOR_ATTACHMENT0,GL.GL_TEXTURE_2D,tex,0)
            if depth:
                rb=GL.glGenRenderbuffers(1);GL.glBindRenderbuffer(GL.GL_RENDERBUFFER,rb)
                GL.glRenderbufferStorage(GL.GL_RENDERBUFFER,GL.GL_DEPTH_COMPONENT24,width,height)
                GL.glFramebufferRenderbuffer(GL.GL_FRAMEBUFFER,GL.GL_DEPTH_ATTACHMENT,GL.GL_RENDERBUFFER,rb)
            assert GL.glCheckFramebufferStatus(GL.GL_FRAMEBUFFER)==GL.GL_FRAMEBUFFER_COMPLETE
            return fbo,tex
        color_fbo,color_tex=target(True)
        sink_fbo,_=target(False)
        dummy=GL.glGenVertexArrays(1)
        for cycle in range(8):
            capturing=api is not None and cycle==7
            if capturing:
                started=perf_counter_ns();api.start(None,None)
                result['capture_started']=bool(api.active());result['capture_control_cpu_ns']+=perf_counter_ns()-started
            for index,draw in enumerate(data['draws']):
                GL.glPushDebugGroup(GL.GL_DEBUG_SOURCE_APPLICATION,index,-1,f'Human batch {index}'.encode())
                GL.glBindFramebuffer(GL.GL_FRAMEBUFFER,color_fbo);GL.glViewport(0,0,width,height)
                for state in (GL.GL_BLEND,GL.GL_SCISSOR_TEST,GL.GL_CULL_FACE):GL.glDisable(state)
                GL.glEnable(GL.GL_DEPTH_TEST);GL.glDepthFunc(GL.GL_LESS);GL.glDepthMask(True)
                if flush_position == 'before_clear':GL.glFlush()
                GL.glClearBufferfv(GL.GL_DEPTH,0,(1.,));GL.glColorMask(True,True,True,True)
                GL.glClearBufferfv(GL.GL_COLOR,0,(0.,0.,0.,0.))
                if flush_position == 'after_clear':GL.glFlush()
                GL.glUseProgram(mesh_program)
                for name,u in draw['uniforms'].items():
                    loc=GL.glGetUniformLocation(mesh_program,name)
                    if u['float']:getattr(GL,'glUniform%df'%len(u['value']))(loc,*u['value'])
                    else:GL.glUniform1i(loc,u['value'][0])
                for unit,kind,handle in textures:
                    GL.glActiveTexture(GL.GL_TEXTURE0+unit);GL.glBindTexture(kind,handle)
                GL.glBindBufferBase(GL.GL_SHADER_STORAGE_BUFFER,0,bones[index])
                GL.glBindBufferBase(GL.GL_SHADER_STORAGE_BUFFER,1,material)
                GL.glBindVertexArray(vao)
                for i in range(4):GL.glEnable(GL.GL_CLIP_DISTANCE0+i)
                mode,count,kind,offset,instances=draw['args']
                GL.glDrawElementsInstanced(mode,count,kind,ct.c_void_p(offset),instances)
                if flush_position == 'after_draw':GL.glFlush()
                for i in range(4):GL.glDisable(GL.GL_CLIP_DISTANCE0+i)
                GL.glBindFramebuffer(GL.GL_FRAMEBUFFER,sink_fbo);GL.glDisable(GL.GL_DEPTH_TEST)
                GL.glUseProgram(composite);GL.glBindVertexArray(dummy)
                GL.glActiveTexture(GL.GL_TEXTURE0);GL.glBindTexture(GL.GL_TEXTURE_2D,color_tex)
                for name,values in (('atlasSize',(width,height)),('frameBounds',(0,0,width,height)),('modulation',(1,1,1,1))):
                    getattr(GL,'glUniform%df'%len(values))(GL.glGetUniformLocation(composite,name),*values)
                GL.glUniform1i(GL.glGetUniformLocation(composite,'artwork'),0)
                GL.glUniform1f(GL.glGetUniformLocation(composite,'premultipliedSource'),1.)
                if not args.skip_composite:GL.glDrawArrays(GL.GL_TRIANGLES,0,3)
                GL.glPopDebugGroup()
            GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER,sink_fbo);GL.glBindFramebuffer(GL.GL_DRAW_FRAMEBUFFER,0)
            if not args.skip_composite:
                GL.glBlitFramebuffer(0,0,width,height,0,0,512,512,GL.GL_COLOR_BUFFER_BIT,GL.GL_NEAREST)
            p.SDL_GL_SwapWindow(window)
            if capturing:
                started=perf_counter_ns();result['capture_saved']=bool(api.end(None,None));result['capture_control_cpu_ns']+=perf_counter_ns()-started
        GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER,color_fbo)
        color=np.empty((height,width,4),dtype=np.uint8);depth=np.empty((height,width),dtype=np.float32)
        GL.glReadPixels(0,0,width,height,GL.GL_RGBA,GL.GL_UNSIGNED_BYTE,color)
        GL.glReadPixels(0,0,width,height,GL.GL_DEPTH_COMPONENT,GL.GL_FLOAT,depth)
        np.save(args.output/'color.npy',color);np.save(args.output/'depth.npy',depth)
        result['opaque_at_clear_depth']=int(((color[:,:,3]>0)&(depth==1)).sum())
        result['capture_count']=api.count() if api else 0
    finally:
        (args.output/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
        p.SDL_GL_DeleteContext(context);p.SDL_DestroyWindow(window);p.SDL_Quit()
    print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__=='__main__':main()
