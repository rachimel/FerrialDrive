"""MOC3 물리 비교 미리보기의 재사용 부분.

import만으로 창을 만들거나 Live2D를 초기화하지 않는다.
창, 입력, 시간 갱신, live2d.init()/glInit()/dispose()는 실행하는 쪽에서 관리한다.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

ANGLE_ID = 'ParamAngleZ'


class SwayInput:
    """ParamAngleZ 입력. 단위는 각도(도), 시간은 초."""

    def __init__(self, amplitude_deg=20.0, frequency_hz=0.8, limit_deg=30.0):
        self.amplitude_deg = amplitude_deg
        self.frequency_hz = frequency_hz
        self.limit_deg = limit_deg
        self.auto = True
        self.manual_deg = 0.0
        self.phase = 0.0
        self.angle_deg = 0.0

    def set_manual(self, angle_deg):
        self.auto = False
        self.manual_deg = max(-self.limit_deg, min(self.limit_deg, angle_deg))

    def step(self, delta_sec):
        if self.auto:
            self.phase += 2.0 * math.pi * self.frequency_hz * delta_sec
            self.angle_deg = self.amplitude_deg * math.sin(self.phase)
        else:
            self.angle_deg = self.manual_deg
        return self.angle_deg


def model_json_variant(model_path, with_physics):
    """모션을 제외한 모델 설정 문자열. 원본 파일은 수정하지 않는다."""
    data = json.loads(Path(model_path).read_text(encoding='utf-8'))
    references = data['FileReferences']
    references.pop('Motions', None)
    if not with_physics:
        references.pop('Physics', None)
    elif 'Physics' not in references:
        raise ValueError('모델 설정에 Physics 참조가 없다.')
    return json.dumps(data, indent=2, ensure_ascii=False)


class PhysicsPair:
    """같은 모델의 물리 미연결본과 연결본. 같은 입력으로 갱신한다."""

    def __init__(self, live2d_module, model_path):
        model_path = Path(model_path).resolve()
        root = model_path.parent.as_posix() + '/'
        self.models = []
        for with_physics in (False, True):
            model = live2d_module.Model()
            model.LoadFromJsonString(model_json_variant(model_path, with_physics), True, root)
            model.SetAutoBlink(False)
            model.SetAutoBreath(False)
            self.models.append(model)
        self.without_physics, self.with_physics = self.models
        ids = self.with_physics.GetParamIds()
        if ANGLE_ID not in ids:
            raise ValueError(f'{ANGLE_ID} 파라미터가 없다.')
        self.swing_ids = [name for name in ids if 'Swing' in name]
        self.expression_ids = list(self.with_physics.GetExpressions())

    def step(self, angle_deg, delta_sec):
        for model in self.models:
            model.SetSaveParamById(ANGLE_ID, angle_deg)
            model.Update(delta_sec)

    def swing_values(self, model):
        return {name: model.GetParamValueById(name) for name in self.swing_ids}

    def set_expression(self, expression_id):
        for model in self.models:
            if expression_id is None:
                model.ResetExpressions()
                model.ResetExpression()
            else:
                model.SetExpression(expression_id)

    def close(self):
        for model in self.models:
            model.DestroyRenderer()
        self.models = []
