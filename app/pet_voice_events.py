"""Translate local state transitions to fixed event names only."""


class PetVoiceEventBridge:
    def __init__(self, pet):
        self.pet = pet
        self.previous = 'idle'
        self.completed = self.completed_ids()
        self._pending_persistent = None
        pet.changed.connect(self.sync)
        pet.timer.timeout.connect(self.sync)
        pet.restoreRequested.connect(lambda: self.event('open_main_window', auto=True))
        pet.reminderPresented.connect(self.presented)
        pet.reminders.changed.connect(self.reminders_changed)

    def event(self, name, *, auto=False):
        # Keep compatibility with test doubles and older embedders that expose
        # the original one-argument play_event callback.
        return self.pet.play_event(name, auto=True) if auto else self.pet.play_event(name)

    def sync(self):
        pet = self.pet
        activity = pet._activity
        key = activity['state']
        records = getattr(getattr(pet.b, '_pool', None), 'records', {})
        live = [r for r in (list(records.values()) or [getattr(pet.b, '_view', None)])
                if getattr(r, 'busy', False)]
        if any(getattr(r, 'approval', None) for r in live):
            key = 'waiting_approval'
        elif any(getattr(r, 'network_retry', None) for r in live):
            key = 'waiting_network_retry'
        elif activity.get('activeSubagents'):
            key = 'subagent_working'
        previous, self.previous = self.previous, key
        persistent = key if key in ('waiting_approval', 'waiting_network_retry') else None
        if self._pending_persistent and self._pending_persistent != persistent:
            self._pending_persistent = None
        if persistent:
            # Keep one actionable condition pending while the global pacing guard
            # is active. A later sync retries only while the same condition exists.
            if self._pending_persistent == persistent or key != previous:
                self._pending_persistent = persistent
                if self.event(persistent, auto=True):
                    self._pending_persistent = None
                elif getattr(self.pet, '_last_play_event_reason', '') not in {
                        'assistant', 'busy', 'cooldown'}:
                    # A missing pack/category or unavailable decoder is not a
                    # persistent user condition and must not be replayed forever.
                    self._pending_persistent = None
        elif key != previous and key in ('done', 'error'):
            # Terminal milestones are intentionally one-shot. If pacing skips one,
            # it is allowed to expire instead of being replayed after idle.
            self.event(key, auto=True)

    def presented(self, items):
        if isinstance(items, dict):
            items = [items]
        if items:
            self.event('reminder_overdue' if any(i.get('overdue') for i in items) else 'umeko_reminder')

    def completed_ids(self):
        try:
            items = self.pet.reminders.handle('listItems', {'status': 'completed'})['items']
            return {i['id'] for i in items if i.get('completed')}
        except (ValueError, OSError):
            return None

    def reminders_changed(self):
        ids = self.completed_ids()
        if ids is not None:
            previous, self.completed = self.completed, ids
            if previous is not None and ids - previous:
                self.event('reminder_completed')

    def report_work(self):
        self.event('work_report')

    def notify_file_drop(self):
        self.event('file_dropped')

    def notify_drag_return(self):
        self.event('interact_drag_return')
