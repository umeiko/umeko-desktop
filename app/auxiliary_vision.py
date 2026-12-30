"""Optional image and video interpretation through explicitly selected desktop models."""
import json
from PySide6.QtCore import Slot
from .model_capabilities import normalize_vision

DEFAULTS = {
    'providerId': '',
    'model': '',
    'videoProviderId': '',
    'videoModel': '',
}


def normalize(value):
    if not isinstance(value, dict) or value.keys() - DEFAULTS.keys() - {'autoAnalyze', 'toolEnabled', 'videoToolEnabled'}:
        raise ValueError('辅助视觉设置无效')
    # Read pre-migration settings without restoring automatic image uploads.
    result = {**DEFAULTS, **value}
    if type(result.pop('autoAnalyze', False)) is not bool:
        raise ValueError('辅助视觉开关必须为 true 或 false')
    for key in ('providerId', 'model', 'videoProviderId', 'videoModel'):
        if not isinstance(result[key], str) or len(result[key]) > 256:
            raise ValueError('辅助视觉模型无效')
    # A previously disabled selection must not start sending media after upgrade.
    for key, provider, model in (('toolEnabled', 'providerId', 'model'),
                                 ('videoToolEnabled', 'videoProviderId', 'videoModel')):
        enabled = result.pop(key, True)
        if type(enabled) is not bool:
            raise ValueError('辅助视觉开关必须为 true 或 false')
        if not enabled:
            result[provider] = result[model] = ''
    if bool(result['providerId']) != bool(result['model']):
        raise ValueError('请同时选择辅助视觉供应商和模型')
    if bool(result['videoProviderId']) != bool(result['videoModel']):
        raise ValueError('请同时选择视频理解供应商和模型')
    return result


class VisionSetup:
    """One desktop decision for all Pi processes waiting on the same setting."""

    def __init__(self, controller):
        self.controller = controller
        self.waiting = {}
        self.configuring = False

    @property
    def pending(self):
        if self.configuring or not self.waiting:
            return {}
        return next(iter(self.waiting.values()))[1]

    def request(self, record, request, side_turn=''):
        b = self.controller
        target = b._auxiliary_vision()
        entry = (record, request, side_turn, record.process)
        if target['model']:
            self._reply(entry, target)
        elif b.store.data['ui'].get('visionSetupDeclined'):
            self._reply(entry, False)
        else:
            self.waiting[request['id']] = entry
            if not side_turn and b._is_recoverable_record(record):
                b._task_recovery.update_state(record.id, session_key=record.key, awaiting_approval=True)
            b.approvalChanged.emit()

    def answer(self, allowed):
        if not self.pending:
            return
        b = self.controller
        if allowed:
            self.configuring = True
            b.approvalChanged.emit()
            b.openVisionSettingsRequested.emit()
            return
        b.store.data['ui']['visionSetupDeclined'] = True
        try:
            b.store.save()
        except (OSError, RuntimeError) as error:
            b.toast.emit(str(error))
        self.finish(False)

    def _reply(self, entry, value):
        record, request, side_turn, process = entry
        if record.process is not process:
            return
        response = {'type': 'ui_response', 'id': request['id'], 'value': value}
        if side_turn:
            self.controller._side_chat._respond(record, side_turn, response)
        else:
            self.controller._write_pi(response, record)

    def finish(self, value):
        for key, entry in list(self.waiting.items()):
            self._remove(key)
            self._reply(entry, value)

    def _remove(self, key):
        b = self.controller
        record, _, side_turn, _ = self.waiting.pop(key)
        if not side_turn and b._is_recoverable_record(record):
            b._task_recovery.update_state(record.id, session_key=record.key, awaiting_approval=False)
        if not self.waiting:
            self.configuring = False
        b.approvalChanged.emit()

    def discard(self, record, event):
        # Abort, replacement by the next Pi dialog, side turn end, or process exit.
        kind = event['type']
        for key, (owner, request, side_turn, _) in list(self.waiting.items()):
            if owner is not record:
                continue
            if kind == 'exit':
                self._remove(key)
            elif side_turn:
                if ((kind == 'side_done' and side_turn == event['id']) or
                        (kind == 'side_approval_cleared' and key == event['approval']['id'])):
                    self._remove(key)
            elif (kind == 'ui_request' or
                  (kind == 'ui_request_cleared' and key == event.get('id')) or
                  (kind == 'done' and not request.get('subagent'))):
                self._remove(key)


class AuxiliaryVisionMixin:
    @Slot()
    def cancelVisionSetup(self):
        if self._vision_setup.configuring:
            self._vision_setup.finish(None)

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
        }

    @Slot(str, result=bool)
    def saveAuxiliaryVision(self, raw):
        previous = self.store.data['auxiliaryVision']
        ui = self.store.data['ui']
        declined = ui.get('visionSetupDeclined')
        try:
            value = normalize({**self.store.data['auxiliaryVision'], **json.loads(raw)})
            if value['model'] and not any((m['providerId'], m['model']) == (value['providerId'], value['model'])
                                         for m in self.auxiliaryVisionModels):
                raise ValueError('请选择已配置且支持图片的辅助模型')
            if value['videoModel'] and not any((m['providerId'], m['model']) == (value['videoProviderId'], value['videoModel'])
                                              for m in self._auxiliaryVideoModels()):
                raise ValueError('请选择已配置且支持视频输入的模型')
            enabled = bool(value['model'])
            if enabled:
                ui.pop('visionSetupDeclined', None)
            if value != previous or (enabled and declined):
                self.store.data['auxiliaryVision'] = value
                self.store.save()
        except (ValueError, TypeError, OSError, RuntimeError) as error:
            self.store.data['auxiliaryVision'] = previous
            if declined:
                ui['visionSetupDeclined'] = True
            self.toast.emit(str(error))
            return False
        if enabled and self._vision_setup.waiting:
            self._vision_setup.finish(self._auxiliary_vision())
        restored = enabled and self._restore_vision_approvals()
        if value != previous:
            deferred = self._restart_pi()
            if restored:
                self.toast.emit('辅助视觉已配置，已为原会话添加恢复通知。')
            else:
                self._notify_deferred_apply(deferred)
            self.auxiliaryVisionSettingsChanged.emit()
        return True
