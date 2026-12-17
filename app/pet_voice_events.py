"""Translate local state transitions to fixed event names only."""


class PetVoiceEventBridge:
    def __init__(self, pet):
        self.pet = pet
        self.previous = 'idle'
        self.rare = False
        self.completed = self.completed_ids()
        pet.changed.connect(self.sync)
        pet.timer.timeout.connect(self.sync)
        pet.reaction.connect(self.reaction)
        pet.restoreRequested.connect(lambda: self.event('open_main_window'))
        pet.reminderPresented.connect(self.presented)
        pet.reminders.changed.connect(self.reminders_changed)

    def event(self, name):
        self.pet.play_event(name)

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
        rare, self.rare = self.rare, pet._rare_idle
        if pet._rare_idle and not rare:
            self.event('rareIdle')
        elif key != previous and not pet._rare_idle:
            self.event(key)

    def reaction(self, line):
        if line and self.pet._rare_idle:
            # The synchronous QML reaction handler first stops the previous line.
            # Let the following changed signal start the new clip.
            self.rare = False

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
