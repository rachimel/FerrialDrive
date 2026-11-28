"""qrenderdoc --python에서 실행해 RDC의 동작과 타깃 원시 값을 내보낸다."""
import json
import os
from pathlib import Path
import sys
import traceback
from time import perf_counter
import renderdoc as rd

output=Path(os.environ['FDRIVE_RDC_OUTPUT'])
output.mkdir(parents=True,exist_ok=False)
started = perf_counter()
final_only = os.environ.get('FDRIVE_RDC_FINAL_ONLY') == '1'
result={'final_only': final_only}
capture=controller=None
try:
    capture=rd.OpenCaptureFile()
    status=capture.OpenFile(os.environ['FDRIVE_RDC_INPUT'],'',None)
    result['open_file']=str(status)
    if status != rd.ResultCode.Succeeded:raise RuntimeError(str(status))
    status,controller=capture.OpenCapture(rd.ReplayOptions(),None)
    result['open_capture']=str(status)
    if status != rd.ResultCode.Succeeded:raise RuntimeError(str(status))
    result['api']=str(controller.GetAPIProperties().pipelineType)
    result['resources']=[{'id':str(r.resourceId),'name':r.name} for r in controller.GetResources()]
    result['textures']=[{'id':str(t.resourceId),'width':t.width,'height':t.height,'format':t.format.Name()}
                        for t in controller.GetTextures()]
    actions=[]
    def visit(items):
        for action in items:
            actions.append(action)
            visit(action.children)
    visit(controller.GetRootActions())
    final_draw = max(a.eventId for a in actions if a.flags & rd.ActionFlags.Indexed)
    result['actions']=[]
    structured=controller.GetStructuredFile()
    for action in actions:
        row={'event':action.eventId,'name':action.GetName(structured),'flags':str(action.flags)}
        if action.flags & (rd.ActionFlags.Drawcall|rd.ActionFlags.Clear) and (not final_only or action.eventId == final_draw):
            controller.SetFrameEvent(action.eventId,True)
            pipe=controller.GetPipelineState()
            row['colors']=[str(t.resource) for t in pipe.GetOutputTargets()]
            row['depth']=str(pipe.GetDepthTarget().resource)
            for label,resource in [('color',t.resource) for t in pipe.GetOutputTargets()[:1]]+ [('depth',pipe.GetDepthTarget().resource)]:
                if resource!=rd.ResourceId.Null():
                    blob=controller.GetTextureData(resource,rd.Subresource())
                    filename='%04d_%s.bin'%(action.eventId,label)
                    (output/filename).write_bytes(bytes(blob))
                    row[label+'_file']=filename
        result['actions'].append(row)
    result['messages']=[{'event':m.eventId,'message':m.description,'severity':str(m.severity)} for m in controller.GetDebugMessages()]
except BaseException:
    result['error']=traceback.format_exc()
finally:
    result['offline_analysis_wall_ms'] = (perf_counter() - started) * 1000
    (output/'inspection.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    if controller:controller.Shutdown()
    if capture:capture.Shutdown()
if os.environ.get('FDRIVE_RDC_KEEP_UI') != '1':
    sys.exit(0 if 'error' not in result else 1)
