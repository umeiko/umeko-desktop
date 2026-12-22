"""Data-only clip manifests and per-appearance line selection."""

import json
import math
import random
import re
import wave
from pathlib import Path

from .pet_packs import MAX_BYTES, _safe_pack_path, relative


def number(value, low, high):
    return type(value) in (int, float) and low <= value <= high and math.isfinite(value)


class VoicePack:
    def __init__(self, folder, spec):
        if (not isinstance(spec, dict) or spec.get('format') != 'umeko-pet-voice'
                or type(spec.get('version')) is not int or spec['version'] != 1
                or spec.get('fallback', 'default') != 'default'):
            raise ValueError('无效的语音包声明')
        folder = Path(folder).resolve()
        self.manifest = _safe_pack_path(folder, spec.get('manifest'))
        if self.manifest.suffix.lower() != '.json' or self.manifest.stat().st_size > MAX_BYTES:
            raise ValueError('无效的语音清单')
        data = json.loads(self.manifest.read_text(encoding='utf-8-sig'))
        items = data.get('items') if isinstance(data, dict) else None
        if not isinstance(items, list) or not 1 <= len(items) <= 254:
            raise ValueError('语音清单需要有效的 items')
        self.files = {self.manifest.relative_to(folder).as_posix()}
        self.items, self.pools, self.lines, self.last = {}, {}, {}, {}
        seen = set()
        for item in items:
            if not isinstance(item, dict) or any(
                not isinstance(item.get(k), str) or not item[k].strip()
                for k in ('id', 'category', 'file', 'cn', 'jp')
            ):
                raise ValueError('语音条目字段缺失')
            path = _safe_pack_path(folder, (self.manifest.parent / relative(item['file'])).relative_to(folder).as_posix())
            key = str(path.resolve()).casefold()
            if key in seen or item['id'] in self.items:
                raise ValueError('语音文件或 id 重复')
            seen.add(key)
            validate_clip(path, item)
            self.files.add(path.relative_to(folder).as_posix())
            item['path'] = path
            self.items[item['id']] = item
            self.pools.setdefault(item['category'], []).append(item)
            self.lines[item['cn']] = self.lines[item['jp']] = item

    def verify_opus(self, progress=None, cancel=None):
        """Decode every declared Ogg/Opus clip before an import is committed.

        Verification is deliberately bounded and reports completed clips rather
        than submission order.  ``progress`` receives ``(stage_text, percent)``
        and ``cancel`` may be a callable or an object exposing ``is_set``.
        """
        # Only during installation, never during startup or on the GUI thread.
        from concurrent.futures import ThreadPoolExecutor, as_completed
        from .pet_voice import decode_audio, decoder_available

        def cancelled():
            if cancel is None:
                return False
            if callable(cancel):
                return bool(cancel())
            checker = getattr(cancel, 'is_set', None)
            return bool(checker()) if callable(checker) else bool(cancel)

        def check_cancelled():
            if cancelled():
                raise ValueError('已取消')

        paths = [item['path'] for item in self.items.values() if item['path'].suffix.lower() == '.ogg']
        check_cancelled()
        if not paths or not decoder_available():
            return

        def valid(path):
            # Retain only the result, not a pack's worth of decoded samples.
            return bool(decode_audio(path.read_bytes()))

        workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix='pet-import-opus')
        futures = []
        try:
            for path in paths:
                check_cancelled()
                futures.append(workers.submit(valid, path))
            total = len(futures)
            done = 0
            for future in as_completed(futures):
                check_cancelled()
                if not future.result():
                    raise ValueError('无法解码 Ogg/Opus 语音文件')
                done += 1
                if progress is not None:
                    progress(f'正在校验语音 ({done} / {total})', int(done * 100 / total))
        finally:
            # Running decoders cannot be forcefully interrupted, but queued
            # futures are cancelled and the executor is always released.
            for future in futures:
                future.cancel()
            workers.shutdown(wait=True)

    def select(self, content='', *, item_id='', category='', style=''):
        explicit = item_id or category or style
        item = self.items.get(explicit)
        pool = explicit if explicit in self.pools else ALIASES.get(explicit)
        if not item and not pool and not item_id:
            key = content.strip()
            item = self.lines.get(key) or self.items.get(key)
            pool = key if key in self.pools else ALIASES.get(key)
            if not item and not pool:
                pool = next((p for p, rx in REACTIONS if p in self.pools and re.search(rx, key, re.I)), None)
        if not item and not item_id and pool in self.pools:
            choices = self.pools[pool]
            item = random.choice([i for i in choices if i is not self.last.get(pool)] or choices)
        if item:
            self.last[item['category']] = item
        return item


def validate_clip(path, item):
    rate, duration, frames = (item.get(k) for k in ('sample_rate', 'duration_sec', 'envelope'))
    if (type(rate) is not int or not 8000 <= rate <= 192000
            or not number(duration, 0, 120) or not duration
            or not isinstance(frames, list) or not frames or abs(len(frames) - duration * 60) > 1.01
            or any(not isinstance(f, dict) or not number(f.get('open'), 0, 1)
                   or not number(f.get('form'), -1, 1) for f in frames)):
        raise ValueError('语音采样率、时长或口型数据无效')
    if path.suffix.lower() == '.ogg':
        with path.open('rb') as stream:
            header = stream.read(65536)
        if header.startswith(b'OggS') and b'OpusHead' in header:
            return
    elif path.suffix.lower() == '.wav':
        try:
            with wave.open(str(path)) as wav:
                count = wav.getnframes()
                if (wav.getcomptype() == 'NONE' and wav.getframerate() == rate and count
                        and abs(count / rate - duration) <= .02):
                    wav.setpos(count - 1)
                    if len(wav.readframes(1)) == wav.getsampwidth() * wav.getnchannels():
                        return
        except (EOFError, wave.Error):
            pass
    raise ValueError('需要 Ogg/Opus 或 PCM WAV 语音文件')


ALIASES = {s: "state_"+s for s in ("idle","thinking","working","waiting","done","error","rare")}
ALIASES.update(boot="greet_boot",reminder="umeko_reminder",long_idle="umeko_long_idle",
               tap="poke_mild",hover="pet_hover",drag="interact_drag",rareIdle="state_rare",
               drag_return="interact_drag_return",reminder_due="umeko_reminder")
REACTIONS = [
    ("work_report",r"汇报|进展报告|工作报告|\b(?:progress|work) report\b"),
    ("waiting_approval",r"待审批|批准|审批|\bapproval\b"),
    ("waiting_network_retry",r"重新连接|网络重试|\breconnect\w*\b"),
    ("subagent_working",r"子智能体|\bsubagents?\b"),
    ("reminder_completed",r"待办.*(?:完成|划掉)"),
    ("reminder_overdue",r"(?:提醒|待办).*(?:过期|逾期|超时)|\boverdue\b"),
    ("state_error", r"报错|出错|错误|失败|异常|故障|中断|未通过|エラー|失敗|\b(?:error|failed|failure|exception|crash|broken)\b"),
    ("umeko_reminder", r"提醒|会议|日程|闹钟|倒计时|开会|リマイン|\b(?:remind\w*|meeting|alarm|calendar)\b"),
    ("state_waiting", r"等待|待确认|需要确认|请确认|待审核|审批|\b(?:waiting|approval|pending)\b"),
    ("state_done", r"搞定|完成|成功|结束|通过|完毕|弄好|完了|終わり|\b(?:done|finished|success\w*|completed?|passed)\b"),
    ("state_thinking", r"思考|分析|整理|计划|\b(?:thinking|planning|analyzing)\b"),
    ("state_working", r"构建|编译|运行中|工作中|正在|处理中|\b(?:building|working|running|compiling)\b"),
    ("pet_hover", r"摸头|揉头|撸头|撫で"),
    ("time_late_night", r"深夜|熬夜|夜深|睡觉|\blate night\b"),
    ("time_morning", r"早上好|早安|おはよう|good morning"),
    ("time_evening", r"傍晚|晚上好|good evening"),
    ("time_afternoon", r"下午好|good afternoon"),
    ("farewell", r"再见|晚安|拜拜|さようなら|\b(?:bye|goodbye|good night)\b"),
    ("greet_boot", r"你好|贵安|欢迎回来|\b(?:hello|welcome)\b"),
    ("state_idle", r"空闲|待机|\bidle\b"),
]
