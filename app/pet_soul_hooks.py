"""Persistent Time Hooks and Daily Sleep Consolidation state for Desktop Pet Soul."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import uuid
from typing import Any


TIME_RE = re.compile(r'^(?:[01]\d|2[0-3]):[0-5]\d$')
VALID_MODES = ('first_open_after', 'at_time')
VALID_KINDS = ('chat_prompt', 'sleep_consolidation')
AT_TIME_WINDOW_MINUTES = 30
MAX_CHAT_ATTEMPTS = 3
CHAT_RETRY_DELAY = timedelta(minutes=1)
MAX_TIME_HOOKS = 32

BUILTIN_TIME_HOOKS: tuple[dict[str, Any], ...] = (
    {
        'id': 'daily_sleep_consolidation',
        'builtin': True,
        'defaultHook': True,
        'kind': 'sleep_consolidation',
        'enabled': True,
        'name': '每日睡眠记忆整理',
        'mode': 'first_open_after',
        'time': '03:00',
        'prompt': '安静回顾今天的相处：提炼不重复的长期记忆、更新 USER.md 人物画像（含称呼与偏好），并写一篇简短手账。',
        'lastTriggeredDay': '',
    },
    {
        'id': 'daily_first_greeting',
        'builtin': True,
        'defaultHook': False,
        'kind': 'chat_prompt',
        'enabled': True,
        'name': '新的一天首次相遇问候',
        'mode': 'first_open_after',
        'time': '06:00',
        'prompt': '今天过了 6 点后，你和眼前这个人新的一天第一次碰面。按你平时的口吻自然打个招呼，不要像机器人报时。',
        'lastTriggeredDay': '',
    },
    {
        'id': 'lunch_reminder',
        'builtin': True,
        'defaultHook': False,
        'kind': 'chat_prompt',
        'enabled': True,
        'name': '午饭提醒',
        'mode': 'at_time',
        'time': '11:55',
        'prompt': '现在到中午 11:55 快吃午饭了，提醒对方该去吃饭了。用你平时的语气随口提醒，别说教。',
        'lastTriggeredDay': '',
    },
    {
        'id': 'evening_rest_supper',
        'builtin': True,
        'defaultHook': False,
        'kind': 'chat_prompt',
        'enabled': True,
        'name': '晚间休息与宵夜提醒',
        'mode': 'at_time',
        'time': '20:30',
        'prompt': '忙了一天到晚上八点半了，跟对方说声辛苦了、该休息歇会儿了，顺口问问要不要去吃点宵夜。',
        'lastTriggeredDay': '',
    },
)


def validate_hhmm(value: str) -> str:
    text = str(value or '').strip()
    if not TIME_RE.fullmatch(text):
        raise ValueError('时间格式需为 HH:MM（例如 06:00、11:55、20:30）')
    return text


def _minutes_of_day(hhmm: str) -> int:
    h, m = hhmm.split(':')
    return int(h) * 60 + int(m)


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


class TimeHookStore:
    """File-backed store for built-in and user-defined Pet Soul Time Hooks."""

    def __init__(self, soul_dir: Path):
        self.path = Path(soul_dir) / 'time_hooks.json'
        self._hooks: list[dict[str, Any]] = []
        self._attempt_day = ''
        self._attempts: dict[str, tuple[int, datetime]] = {}
        self._load()

    def _load(self) -> None:
        loaded: list[dict[str, Any]] = []
        if self.path.is_file():
            try:
                raw = json.loads(self.path.read_text(encoding='utf-8'))
                if isinstance(raw, list):
                    for row in raw[:MAX_TIME_HOOKS]:
                        norm = self._normalize_row(row)
                        if norm:
                            loaded.append(norm)
            except (OSError, ValueError, TypeError):
                loaded = []

        by_id = {row['id']: row for row in loaded}
        changed = not self.path.is_file()
        for preset in BUILTIN_TIME_HOOKS:
            if preset['id'] not in by_id:
                row = copy.deepcopy(preset)
                loaded.append(row)
                by_id[row['id']] = row
                changed = True
            else:
                by_id[preset['id']]['builtin'] = True
                by_id[preset['id']]['defaultHook'] = bool(preset.get('defaultHook', False))
                by_id[preset['id']]['kind'] = preset['kind']

        # Preserve built-ins in canonical order first, then user hooks.
        builtin_ids = [p['id'] for p in BUILTIN_TIME_HOOKS]
        ordered = [by_id[bid] for bid in builtin_ids if bid in by_id]
        ordered.extend(row for row in loaded if row['id'] not in builtin_ids)
        self._hooks = ordered
        if changed:
            self._save()

    def _normalize_row(self, row: Any) -> dict[str, Any] | None:
        if not isinstance(row, dict):
            return None
        hid = str(row.get('id') or '').strip()
        name = str(row.get('name') or '').strip()
        prompt = str(row.get('prompt') or '').strip()
        mode = str(row.get('mode') or 'at_time').strip()
        kind = str(row.get('kind') or 'chat_prompt').strip()
        time_str = str(row.get('time') or '').strip()
        if not hid or not name or not prompt or mode not in VALID_MODES or kind not in VALID_KINDS or not TIME_RE.fullmatch(time_str):
            return None
        return {
            'id': hid[:64],
            'builtin': bool(row.get('builtin', False)),
            'defaultHook': bool(row.get('defaultHook', False)),
            'kind': kind,
            'enabled': bool(row.get('enabled', True)),
            'name': name[:60],
            'mode': mode,
            'time': time_str,
            'prompt': prompt[:400],
            'lastTriggeredDay': str(row.get('lastTriggeredDay') or '')[:16],
        }

    def _save(self) -> None:
        try:
            _atomic_write_json(self.path, self._hooks)
        except OSError:
            pass

    def list_hooks(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._hooks)

    def get(self, hook_id: str) -> dict[str, Any] | None:
        for row in self._hooks:
            if row['id'] == hook_id:
                return copy.deepcopy(row)
        return None

    def upsert(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError('无效的 Hook 数据')
        name = str(payload.get('name') or '').strip()
        prompt = str(payload.get('prompt') or '').strip()
        mode = str(payload.get('mode') or 'at_time').strip()
        kind = str(payload.get('kind') or 'chat_prompt').strip()
        time_str = validate_hhmm(str(payload.get('time') or ''))
        if not name or len(name) > 60:
            raise ValueError('Hook 名称需为 1–60 个字符')
        if not prompt or len(prompt) > 400:
            raise ValueError('触发内容需为 1–400 个字符')
        if mode not in VALID_MODES:
            raise ValueError('触发方式无效')
        if kind not in VALID_KINDS:
            raise ValueError('Hook 类型无效')

        hid = str(payload.get('id') or '').strip()
        enabled = bool(payload.get('enabled', True))
        for row in self._hooks:
            if hid and row['id'] == hid:
                row['name'] = name
                row['mode'] = mode
                if not row.get('builtin'):
                    row['kind'] = kind
                row['time'] = time_str
                row['prompt'] = prompt
                row['enabled'] = enabled
                self._save()
                return copy.deepcopy(row)

        if len(self._hooks) >= MAX_TIME_HOOKS:
            raise ValueError(f'最多可创建 {MAX_TIME_HOOKS} 条时间 Hook')
        new_row = {
            'id': f'custom_{uuid.uuid4().hex[:10]}',
            'builtin': False,
            'defaultHook': False,
            'kind': kind,
            'enabled': enabled,
            'name': name,
            'mode': mode,
            'time': time_str,
            'prompt': prompt,
            'lastTriggeredDay': '',
        }
        self._hooks.append(new_row)
        self._save()
        return copy.deepcopy(new_row)

    def set_enabled(self, hook_id: str, enabled: bool) -> dict[str, Any]:
        for row in self._hooks:
            if row['id'] == hook_id:
                row['enabled'] = bool(enabled)
                self._save()
                return copy.deepcopy(row)
        raise ValueError('未找到对应的时间 Hook')

    def delete(self, hook_id: str) -> bool:
        for idx, row in enumerate(self._hooks):
            if row['id'] == hook_id:
                if row.get('builtin'):
                    raise ValueError('内置时间 Hook 不可删除，你可以将其关闭或编辑')
                self._hooks.pop(idx)
                self._save()
                return True
        raise ValueError('未找到对应的时间 Hook')

    def reset_builtins(self) -> list[dict[str, Any]]:
        customs = [row for row in self._hooks if not row.get('builtin')]
        self._hooks = [copy.deepcopy(p) for p in BUILTIN_TIME_HOOKS] + customs
        self._save()
        return self.list_hooks()

    def record_chat_attempt(self, hook_id: str, now: datetime) -> None:
        """Count accepted scheduled wakes separately from confirmed deliveries."""
        today = now.date().isoformat()
        if self._attempt_day != today:
            self._attempt_day = today
            self._attempts.clear()
        count, _ = self._attempts.get(hook_id, (0, now))
        self._attempts[hook_id] = (count + 1, now + CHAT_RETRY_DELAY)

    def due_hook(self, now: datetime | None = None, *, kind: str | None = 'chat_prompt', exclude=()) -> dict[str, Any] | None:
        """Return at most one enabled hook of the requested kind that is due now and hasn't fired today."""
        current = now or datetime.now()
        today = current.strftime('%Y-%m-%d')
        now_min = current.hour * 60 + current.minute
        attempts = self._attempts if self._attempt_day == today else {}

        # Give untried reminders priority over retries, preserving order on ties.
        for row in sorted(self._hooks, key=lambda h: attempts.get(h['id'], (0, current))[0]):
            if not row.get('enabled'):
                continue
            if kind is not None and row.get('kind', 'chat_prompt') != kind:
                continue
            if row['id'] in exclude or row.get('lastTriggeredDay') == today:
                continue
            count, eligible = attempts.get(row['id'], (0, current))
            if count >= MAX_CHAT_ATTEMPTS or current < eligible:
                continue
            target_min = _minutes_of_day(row['time'])
            mode = row.get('mode')
            if mode == 'first_open_after':
                if now_min >= target_min:
                    return copy.deepcopy(row)
            elif mode == 'at_time':
                if target_min <= now_min < target_min + AT_TIME_WINDOW_MINUTES:
                    return copy.deepcopy(row)
        return None

    def due_sleep_hook(self, now: datetime | None = None) -> dict[str, Any] | None:
        return self.due_hook(now, kind='sleep_consolidation')

    def mark_triggered(self, hook_id: str, day_key: str) -> None:
        for row in self._hooks:
            if row['id'] == hook_id:
                row['lastTriggeredDay'] = day_key
                self._save()
                return


class SleepStateStore:
    """Tracks daily Sleep-Time consolidation schedule & last run summary."""

    def __init__(self, soul_dir: Path):
        self.path = Path(soul_dir) / 'sleep_state.json'
        self.data: dict[str, Any] = {
            'lastSleepDay': '',
            'lastSleepAt': '',
            'lastStatus': '',
            'lastError': '',
            'addedMemories': 0,
            'userMdUpdated': False,
        }
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(raw, dict):
                self.data.update({k: raw[k] for k in self.data if k in raw})
        except (OSError, ValueError, TypeError):
            pass

    def _save(self) -> None:
        try:
            _atomic_write_json(self.path, self.data)
        except OSError:
            pass

    def snapshot(self, *, enabled: bool, sleep_time: str, running: bool) -> dict[str, Any]:
        return {
            **self.data,
            'enabled': bool(enabled),
            'time': sleep_time,
            'running': bool(running),
        }

    def is_due(self, *, enabled: bool, sleep_time: str, now: datetime | None = None) -> bool:
        if not enabled or not TIME_RE.fullmatch(sleep_time or ''):
            return False
        current = now or datetime.now()
        today = current.strftime('%Y-%m-%d')
        if self.data.get('lastSleepDay') == today:
            return False
        return (current.hour * 60 + current.minute) >= _minutes_of_day(sleep_time)

    def record_success(self, *, day_key: str, at_iso: str, added_memories: int, user_md_updated: bool, diary_title: str = '') -> None:
        parts = []
        if added_memories > 0:
            parts.append(f'新增 {added_memories} 条长期记忆')
        if user_md_updated:
            parts.append('已更新 USER.md')
        if diary_title:
            parts.append(f'记录手账「{diary_title}」')
        summary = '，'.join(parts) if parts else '已完成今日整理（无新增重复记忆）'
        self.data.update({
            'lastSleepDay': day_key,
            'lastSleepAt': at_iso,
            'lastStatus': summary,
            'lastError': '',
            'addedMemories': int(added_memories),
            'userMdUpdated': bool(user_md_updated),
        })
        self._save()

    def record_error(self, error_text: str) -> None:
        self.data['lastError'] = str(error_text or '')[:300]
        self._save()

    def reset(self) -> None:
        self.data = {
            'lastSleepDay': '',
            'lastSleepAt': '',
            'lastStatus': '',
            'lastError': '',
            'addedMemories': 0,
            'userMdUpdated': False,
        }
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass
