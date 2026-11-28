"""독립 GPU 재현용으로 제출 직전의 인간형 버퍼·텍스처·uniform을 저장한다."""
import ctypes as ct
import json
from pathlib import Path
import numpy as np
from OpenGL import GL


class MeshTargetSnapshot:
    def __init__(self,mesh,output):
        self.mesh,self.output=mesh,Path(output)
        self.output.mkdir(parents=True,exist_ok=False)
        self.data={'draws':[],'textures':[]}

    def buffer(self,name,handle):
        previous=int(GL.glGetIntegerv(GL.GL_COPY_READ_BUFFER_BINDING))
        try:
            GL.glBindBuffer(GL.GL_COPY_READ_BUFFER,handle)
            size=int(GL.glGetBufferParameteriv(GL.GL_COPY_READ_BUFFER,GL.GL_BUFFER_SIZE))
            result=np.empty(size,dtype=np.uint8)
            GL.glGetBufferSubData(GL.GL_COPY_READ_BUFFER,0,size,result)
            np.save(self.output/(name+'.npy'),result)
        finally:GL.glBindBuffer(GL.GL_COPY_READ_BUFFER,previous)

    def save_draw(self,batch,args):
        mesh=self.mesh
        if not self.data['draws']:
            from ferrial_drive.rendering.pico_runtime_mesh import VERTEX,FRAGMENT
            (self.output/'vertex.glsl').write_bytes(VERTEX)
            (self.output/'fragment.glsl').write_bytes(FRAGMENT)
            self.buffer('vertices',mesh.geometry.vbo)
            self.buffer('indices',mesh.geometry.ibo)
            self.buffer('materials',mesh.buffers[1])
            active=int(GL.glGetIntegerv(GL.GL_ACTIVE_TEXTURE))
            try:
                for unit,handle in enumerate((*mesh.maps,mesh.environment)):
                    target=GL.GL_TEXTURE_2D_ARRAY if unit<2 else GL.GL_TEXTURE_2D
                    GL.glActiveTexture(GL.GL_TEXTURE0+unit)
                    binding=GL.GL_TEXTURE_BINDING_2D_ARRAY if unit<2 else GL.GL_TEXTURE_BINDING_2D
                    previous=int(GL.glGetIntegerv(binding))
                    GL.glBindTexture(target,handle)
                    try:
                        w=int(GL.glGetTexLevelParameteriv(target,0,GL.GL_TEXTURE_WIDTH))
                        h=int(GL.glGetTexLevelParameteriv(target,0,GL.GL_TEXTURE_HEIGHT))
                        d=int(GL.glGetTexLevelParameteriv(target,0,GL.GL_TEXTURE_DEPTH)) if unit<2 else 1
                        fmt=int(GL.glGetTexLevelParameteriv(target,0,GL.GL_TEXTURE_INTERNAL_FORMAT))
                        texels=np.empty((d,h,w,4),dtype=np.uint8)
                        GL.glGetTexImage(target,0,GL.GL_RGBA,GL.GL_UNSIGNED_BYTE,texels)
                        np.save(self.output/f'texture_{unit}.npy',texels)
                        params={str(int(p)):int(GL.glGetTexParameteriv(target,p)) for p in
                            (GL.GL_TEXTURE_MIN_FILTER,GL.GL_TEXTURE_MAG_FILTER,GL.GL_TEXTURE_WRAP_S,GL.GL_TEXTURE_WRAP_T)}
                        self.data['textures'].append({'unit':unit,'target':int(target),'size':[w,h,d],'format':fmt,'params':params})
                    finally:GL.glBindTexture(target,previous)
            finally:GL.glActiveTexture(active)
            self.data['color_size']=list(batch.color_size)
        index=len(self.data['draws'])
        self.buffer(f'bones_{index}',int(GL.glGetIntegeri_v(GL.GL_SHADER_STORAGE_BUFFER_BINDING,0)))
        program=int(GL.glGetIntegerv(GL.GL_CURRENT_PROGRAM))
        uniforms={}
        float_sizes={GL.GL_FLOAT:1,GL.GL_FLOAT_VEC2:2,GL.GL_FLOAT_VEC3:3,GL.GL_FLOAT_VEC4:4}
        for i in range(int(GL.glGetProgramiv(program,GL.GL_ACTIVE_UNIFORMS))):
            name,size,kind=GL.glGetActiveUniform(program,i)
            name=name.decode() if isinstance(name,bytes) else name
            loc=GL.glGetUniformLocation(program,name)
            if loc<0:continue
            if kind in float_sizes:
                value=(ct.c_float*16)();GL.glGetUniformfv(program,loc,value)
                uniforms[name]={'float':True,'value':list(value)[:float_sizes[kind]]}
            elif kind in (GL.GL_INT,GL.GL_BOOL,GL.GL_SAMPLER_2D,GL.GL_SAMPLER_2D_ARRAY):
                value=(ct.c_int*16)();GL.glGetUniformiv(program,loc,value)
                uniforms[name]={'float':False,'value':[value[0]]}
            else:raise ValueError(f'재현에서 지원하지 않는 uniform {name}: {kind}')
        self.data['draws'].append({'args':[int(x) for x in args], 'uniforms':uniforms})
        (self.output/'snapshot.json').write_text(json.dumps(self.data,indent=2),encoding='utf8')
