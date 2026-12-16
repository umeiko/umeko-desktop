"""Idle-only data-driven reactions. Never turns status text into actions."""
import random
import time


class IdleCues:
    def __init__(self, clock=time.monotonic, rng=None):
        self.clock = clock
        self.rng = rng or random.Random()
        self.cue = self.action = self.last_id = None
        self.serial = 0
        self.next_at = 0.

    def interrupt(self):
        changed = self.cue is not None or self.action is not None
        self.cue = self.action = None
        self.next_at = self.clock() + self.rng.uniform(105, 180)
        return changed

    def step(self, rows, eligible):
        if not eligible or not rows:
            return self.interrupt()
        now = self.clock()
        if self.cue or self.action:
            return self.interrupt() if now >= (self.cue or self.action)['until'] else False
        if not self.next_at:
            self.interrupt()
        if now < self.next_at:
            return False
        choices = [r for r in rows if r['id'] != self.last_id] or rows
        selected = self.rng.choices(choices, weights=[r.get('weight', 1) for r in choices], k=1)[0]
        self.last_id = selected['id']
        self.serial += 1
        cue = {**selected, 'token': str(self.serial)}
        if selected['kind'] == 'motion':
            self.action = {**cue, 'until': now + cue['durationMs'] / 1000}
        else:
            self.cue = {**cue, 'until': now + 9}
        return True

    def accept(self, token):
        c = self.cue
        now = self.clock()
        if not c or token != c['token'] or c['kind'] != 'invite' or now >= c['until']:
            return False
        self.cue = None
        self.action = {**c, 'until': now + c['durationMs'] / 1000}
        return True
