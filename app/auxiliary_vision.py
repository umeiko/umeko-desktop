"""Optional image and video interpretation through explicitly selected desktop models."""
import json
from PySide6.QtCore import Slot
from .model_capabilities import normalize_vision

DEFAULTS = {
    'providerId': '',
    'model': '',
    'autoAnalyze': True,
    'toolEnabled': True,
    'videoProviderId': '',
    'videoModel': '',
    'videoToolEnabled': True,
}


def normalize(value):
    if not isinstance(value, dict) or value.keys() - DEFAULTS.keys():
        raise ValueError('辅助视觉设置无效')
    result = {**DEFAULTS, **value}
    for key in ('providerId', 'model', 'videoProviderId', 'videoModel'):
        if not isinstance(result[key], str) or len(result[key]) > 256:
            raise ValueError('辅助视觉模型无效')
    for key in ('autoAnalyze', 'toolEnabled', 'videoToolEnabled'):
        if type(result[key]) is not bool:
            raise ValueError('辅助视觉开关必须为 true 或 false')
    if bool(result['providerId']) != bool(result['model']):
        raise ValueError('请同时选择辅助视觉供应商和模型')
    if bool(result['videoProviderId']) != bool(result['videoModel']):
        raise ValueError('请同时选择视频理解供应商和模型')
    return result


class AuxiliaryVisionMixin:
    def _auxiliaryVisionModels(self):
        return [{'providerId': p['id'], 'model': m['alias'], 'modelName': m.get('upstream') or m['alias'],
                 'providerName': p['name'], 'label': p['name'] + ' / ' + m['alias']}
                for p in self.store.data['providers'] for m in p['models'] if normalize_vision(m)['vision']]

    def _auxiliaryVideoModels(self):
        from .model_capabilities import normalize_video_input
        return [{'providerId': p['id'], 'model': m['alias'], 'modelName': m.get('upstream') or m['alias'],
                 'providerName': p['name'], 'label': p['name'] + ' / ' + m['alias']}
                for p in self.store.data['providers'] for m in p['models'] if normalize_video_input(m)['videoInput']]

    def _auxiliaryAudioModels(self):
        from .model_capabilities import normalize_audio_input
        return [{'providerId': p['id'], 'model': m['alias'], 'modelName': m.get('upstream') or m['alias'],
                 'providerName': p['name'], 'label': p['name'] + ' / ' + m['alias']}
                for p in self.store.data['providers'] for m in p['models'] if normalize_audio_input(m)['audioInput']]

    def _auxiliary_vision(self):
        config = self.store.data['auxiliaryVision']
        model = next((m for m in self.auxiliaryVisionModels
                      if (m['providerId'], m['model']) == (config['providerId'], config['model'])), None)
        return {**config, **model} if model else {**config, 'model': '', 'providerId': ''}

    def _auxiliary_video(self):
        config = self.store.data['auxiliaryVision']
        video_models = self._auxiliaryVideoModels()
        vid_pid, vid_model = config.get('videoProviderId', ''), config.get('videoModel', '')
        chosen = next((m for m in video_models if (m['providerId'], m['model']) == (vid_pid, vid_model)), None)
        return {
            'providerId': chosen['providerId'] if chosen else '',
            'model': chosen['model'] if chosen else '',
            'modelName': chosen['modelName'] if chosen else '',
            'providerName': chosen['providerName'] if chosen else '',
            'toolEnabled': bool(config.get('videoToolEnabled', True)),
        }

    def _can_analyze_attachments(self, model, provider):
        config = self._auxiliary_vision()
        return bool(config['model'] and config['autoAnalyze'] and not self.gateway.supports_vision(model, provider))

    @Slot(str, result=bool)
    def saveAuxiliaryVision(self, raw):
        previous = self.store.data['auxiliaryVision']
        try:
            value = normalize({**self.store.data['auxiliaryVision'], **json.loads(raw)})
            if value['model'] and not any((m['providerId'], m['model']) == (value['providerId'], value['model'])
                                         for m in self.auxiliaryVisionModels):
                raise ValueError('请选择已配置且支持图片的辅助模型')
            if value['videoModel'] and not any((m['providerId'], m['model']) == (value['videoProviderId'], value['videoModel'])
                                              for m in self._auxiliaryVideoModels()):
                raise ValueError('请选择已配置且支持视频输入的模型')
            if value == previous:
                return True
            self.store.data['auxiliaryVision'] = value
            self.store.save()
            self._notify_deferred_apply(self._restart_pi())
            self.auxiliaryVisionSettingsChanged.emit()
            return True
        except (ValueError, TypeError, OSError, RuntimeError) as error:
            self.store.data['auxiliaryVision'] = previous
            self.toast.emit(str(error))
            return False
