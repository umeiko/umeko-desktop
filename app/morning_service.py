"""Native lifetime and UI boundary for Umeko Morning."""
from datetime import datetime, datetime as WallTime, time, timedelta
from hashlib import sha256
import json
from threading import Event, Thread
from time import monotonic

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from . import morning, morning_ritual


# Delay after each failed attempt, not a polling interval (seconds).
_FEED_RETRY_DELAYS = (120, 300, 900)
_PREBUILD_AT = time(16)
_REFRESH_LEAD = timedelta(hours=2)
# Feed collection is capped at 14s and normal optional curation at 45s.
_PREPARE_LIMIT = 90
_MAX_PREPARE_WORKERS = 2


def issue_slots(day, hhmm):
    """Use system local zone for each date (not today's fixed offset across DST)."""
    hour, minute = map(int, hhmm.split(':'))
    due = WallTime.combine(day, time(hour, minute))
    prebuild = WallTime.combine(day - timedelta(days=1), _PREBUILD_AT)
    return (prebuild.astimezone().timestamp(), (due - _REFRESH_LEAD).astimezone().timestamp(), due.astimezone().timestamp())


class MorningService(QObject):
    ready = Signal(str)
    updated = Signal()
    finished = Signal(int, object, str)
    prepared = Signal(int, object)
    published = Signal(int, object, str)

    def __init__(self, manager):
        super().__init__(manager)
        self.manager = manager
        self.folder = manager.root / 'state' / 'umeko-morning'
        self.config_path = self.folder / 'preferences.json'
        self.notice_path = self.folder / 'last-notice.json'
        self.drafts = self.folder / 'news-drafts'
        self.ritual_path = self.folder / 'editorial-cards.json'
        self.notified = ''
        self.pet_accepted = False
        self.timer = QTimer(self, interval=30000)
        self.timer.timeout.connect(self.check)
        self.finished.connect(self.complete, Qt.QueuedConnection)
        self.prepared.connect(self.complete_prepare, Qt.QueuedConnection)
        self.published.connect(self.complete_publish, Qt.QueuedConnection)
        self.plan_serial = 0
        # A logical timeout cannot kill a blocking provider call. Keep it in
        # the worker budget until its callback, even after settings reset/stop.
        self.prepare_workers = set()
        self.prep_job = None
        self.publish_job = None
        self.plan_attempts = {}
        self.last_pending = ''
        self.publish_retry_at = 0.0
        self.serial = 0
        self.cancel = Event()
        self.running = self.busy = False
        self.error = ''
        self.cfg = morning.settings({})
        self.dates = []
        self.attempt = ''
        self.reset_feed_retry()

    def start(self):
        self.running = True
        try:
            self.cfg = morning.settings(morning.read_json(self.config_path, {}))
            self.dates = [day for day in morning.editions(self.folder)
                          if morning.read_edition(self.folder, day)][:morning.DAYS]
            receipt = morning.read_json(self.notice_path, {})
            self.notified = receipt.get('date', '') if isinstance(receipt, dict) else ''
            self.error = ''
        except (OSError, ValueError) as exc:
            self.error = str(exc)
            return
        self.arm()

    def arm(self):
        self.timer.stop()
        if self.cfg['automatic']:
            self.timer.start()
            QTimer.singleShot(1000, self, self.check)

    def stop(self):
        self.cancel.set()
        self.serial += 1
        self.running = self.busy = False
        self.timer.stop()
        self.attempt = ''
        self.reset_feed_retry()
        self.reset_plan()
        self.updated.emit()

    def reset_feed_retry(self, day=''):
        self.feed_retry_day = day
        self.feed_retry_count = 0
        self.feed_retry_at = None

    def reset_plan(self):
        """Discard callbacks started under an old schedule or stopped application."""
        self.plan_serial += 1
        for running in (self.prep_job, self.publish_job):
            if running is not None:
                running['cancel'].set()
        self.prep_job = self.publish_job = None
        self.plan_attempts.clear()
        self.last_pending = ''
        self.publish_retry_at = 0.0

    def english(self):
        return getattr(self.manager.b, 'language', 'zh') == 'en'

    def news_context(self, cfg, cancel):
        context = {'cancel': cancel}
        if cfg['ai']:
            backend = self.manager.b
            data = backend.store.data
            identity = {}
            if cfg['commentary']:
                from .morning_editor import voice
                identity = voice(self.manager.pet)
            context.update(model=data.get('selectedModel'), provider=data.get('selectedProvider'),
                           gateway=backend.gateway, voice=identity)
        return context

    def run_fingerprint(self, cfg, english, context):
        extra = json.dumps([context.get(key) for key in ('provider', 'model', 'voice')],
                           sort_keys=True, ensure_ascii=False)
        basis = morning.news_fingerprint(cfg, english) + extra
        return sha256(basis.encode('utf-8')).hexdigest()

    def current_fingerprint(self):
        # A model switch does not make the user's same-source saved news unusable.
        return morning.news_fingerprint(self.cfg, self.english())

    def current_run_fingerprint(self):
        return self.run_fingerprint(self.cfg, self.english(),
                                    self.news_context(self.cfg, Event()))

    def load_draft(self, day, fingerprint):
        try:
            path = self.drafts / f'{day.isoformat()}.json'
            row = morning.read_json(path, {})
            draft = row.get('edition') if isinstance(row, dict) else None
            if (isinstance(draft, dict) and row.get('fingerprint') == fingerprint
                    and draft.get('date') == day.isoformat()
                    and isinstance(draft.get('news'), list)
                    and isinstance(draft.get('newsAsOf'), str)):
                stamp = WallTime.fromisoformat(draft['newsAsOf'])
                if stamp.tzinfo is not None:
                    return row
        except (OSError, ValueError):
            pass
        return {}

    def clear_old_drafts(self, today):
        for day in morning.editions(self.drafts):
            if day < today.isoformat():
                try:
                    (self.drafts / f'{day}.json').unlink(missing_ok=True)
                except OSError:
                    continue

    def pending_date(self, now):
        day = now.date().isoformat()
        return day if day not in self.dates and morning.is_due(self.cfg, now, '') else ''

    def check(self):
        if not self.running or not self.cfg['automatic']:
            return
        now = datetime.now().astimezone()
        today = now.date()
        day = today.isoformat()
        if self.feed_retry_day and self.feed_retry_day != day:
            self.reset_feed_retry()
        self.plan_attempts = {slot: state for slot, state in self.plan_attempts.items()
                              if slot[0] >= today}
        self.expire_prepare(now)
        pending = self.pending_date(now)
        if pending != self.last_pending:
            self.last_pending = pending
            self.changed()

        if day in self.dates:
            self.notify_today(now)
            if (not self.busy and self.feed_retry_day == day and self.feed_retry_at is not None
                    and morning.is_due(self.cfg, now, '') and monotonic() >= self.feed_retry_at):
                self.feed_retry_at = None
                self.begin(now)
        elif pending:
            row = self.load_draft(today, self.current_fingerprint())
            if row:
                # Publication uses only local data and never waits on prepare/refresh.
                self.publish_cached(today, now, row)
            else:
                # Waking just before the deadline can start a fresh refresh.
                # With no local draft, hand off to bounded catch-up at the
                # deadline instead of waiting out that refresh's watchdog.
                if self.prep_job and self.prep_job['day'] == today:
                    self.expire_prepare(now, at_deadline=True)
            if not row and not self.busy and not self.publish_job:
                # If the app was closed during both windows, recover with the
                # previous bounded generate/retry behavior, without claiming success.
                if self.feed_retry_day == day:
                    if self.feed_retry_at is not None and monotonic() >= self.feed_retry_at:
                        self.feed_retry_at = None
                        self.begin(now)
                elif self.attempt != day:
                    self.attempt = day
                    self.begin(now)

        if self.prep_job or self.busy:
            return
        for target in (today, today + timedelta(days=1)):
            if self.cfg['weekdays'] and target.weekday() >= 5:
                continue
            if target.isoformat() in self.dates:
                continue
            prebuild, refresh, due = issue_slots(target, self.cfg['time'])
            stamp = now.timestamp()
            if stamp >= due or stamp < min(prebuild, refresh):
                continue
            phase = 'refresh' if stamp >= refresh else 'prebuild'
            if self.prepare(target, now, phase):
                break

    def expire_prepare(self, now, *, at_deadline=False):
        job = self.prep_job
        if job is None:
            return
        age = max(now.timestamp() - job['started'], monotonic() - job['started_mono'])
        if not at_deadline and age < _PREPARE_LIMIT and job['day'] >= now.date():
            return
        job['cancel'].set()
        self.prep_job = None
        self.defer_prepare(job, now)
        self.changed()

    def defer_prepare(self, job, now):
        slot = (job['day'], job['phase'], job['run'])
        state = self.plan_attempts.get(slot)
        if state is None:
            return
        attempt, _ = state
        if attempt <= len(_FEED_RETRY_DELAYS):
            delay = _FEED_RETRY_DELAYS[attempt - 1]
            self.plan_attempts[slot] = (attempt, now.timestamp() + delay)

    def prepare(self, day, now, phase):
        if len(self.prepare_workers) >= _MAX_PREPARE_WORKERS:
            return False
        cfg = self.cfg
        english = self.english()
        cancel = Event()
        context = self.news_context(cfg, cancel)
        fingerprint = morning.news_fingerprint(cfg, english)
        run = self.run_fingerprint(cfg, english, context)
        slot = (day, phase, run)
        attempts_so_far, retry_at = self.plan_attempts.get(slot, (0, 0))
        if retry_at is None or now.timestamp() < retry_at:
            return False
        saved = self.load_draft(day, fingerprint)
        prebuild, refresh, _ = issue_slots(day, cfg['time'])
        cutoff = refresh if phase == 'refresh' else prebuild
        attempts = saved.get('phases', {})
        saved_at = attempts.get(phase, 0) if isinstance(attempts, dict) else 0
        if isinstance(saved_at, (int, float)) and saved_at >= cutoff:
            return False
        self.plan_attempts[slot] = (attempts_so_far + 1, None)
        self.plan_serial += 1
        serial = self.plan_serial
        self.prep_job = dict(serial=serial, day=day, phase=phase,
                             fingerprint=fingerprint, run=run, cancel=cancel,
                             started=now.timestamp(), started_mono=monotonic())

        def work():
            try:
                draft = morning.prepare_news(self.folder, cfg, now, day, english, context=context)
            except Exception:
                draft = None  # Do not put network/model exceptions into the UI.
            try:
                self.prepared.emit(serial, draft)
            except RuntimeError:
                pass

        self.prepare_workers.add(serial)
        try:
            Thread(target=work, name='morning-prebuild', daemon=True).start()
        except RuntimeError:
            self.prepare_workers.discard(serial)
            job, self.prep_job = self.prep_job, None
            self.defer_prepare(job, now)
            return False
        self.changed()
        return True

    @Slot(int, object)
    def complete_prepare(self, serial, draft):
        self.prepare_workers.discard(serial)
        job = self.prep_job
        if not self.running or not job or job['serial'] != serial:
            return
        self.prep_job = None
        day = job['day']
        fingerprint = job['fingerprint']
        now = datetime.now().astimezone()
        if (day >= now.date() and day.isoformat() not in self.dates
                and fingerprint == self.current_fingerprint()
                and job['run'] == self.current_run_fingerprint()):
            if draft is None or draft.get('date') != day.isoformat():
                self.defer_prepare(job, now)
                self.changed()
                self.check()
                return
            existing = self.load_draft(day, fingerprint)
            fails = len(draft.get('failed', ()))
            full_outage = draft.get('sourceCount', 0) and fails == draft['sourceCount']
            chosen = existing.get('edition')
            source_phases = existing.get('phases', {})
            phases = dict(source_phases) if isinstance(source_phases, dict) else {}
            if full_outage:
                self.defer_prepare(job, now)
            else:
                phases[job['phase']] = job['started']
                # Never trade useful coverage for an empty partial response.
                weaker_empty = chosen and chosen.get('news') and fails and not draft.get('news')
                if not weaker_empty and (not chosen or fails <= len(chosen.get('failed', ()))):
                    chosen = draft
                    existing['selectedPhase'] = job['phase']
            if chosen:
                row = dict(edition=chosen, fingerprint=fingerprint, phases=phases,
                           selectedPhase=existing.get('selectedPhase', 'prebuild'))
                try:
                    morning.write_json(self.drafts / f'{day.isoformat()}.json', row)
                    self.clear_old_drafts(now.date())
                except OSError:
                    self.defer_prepare(job, now)  # Preserve the last valid draft.
        # A winning late result (no cache at deadline) can release immediately.
        self.changed()
        self.check()

    def publish_cached(self, day, now, row):
        if self.publish_job is not None or monotonic() < self.publish_retry_at:
            return
        cfg = self.cfg
        try:
            items = self.local_todos(cfg)
            sessions = self.local_sessions(cfg)
        except (ValueError, OSError) as exc:
            self.error = str(exc)
            self.publish_retry_at = monotonic() + _FEED_RETRY_DELAYS[0]
            self.changed()
            return
        draft = row['edition']
        _, refresh, _ = issue_slots(day, cfg['time'])
        data_stamp = WallTime.fromisoformat(draft['newsAsOf']).timestamp()
        cached = bool(draft.get('sourceCount') and
                      (row.get('selectedPhase') != 'refresh' or data_stamp < refresh))
        self.plan_serial += 1
        serial = self.plan_serial
        cancel = Event()
        self.publish_job = dict(serial=serial, cancel=cancel, day=day,
                                fingerprint=row['fingerprint'])

        def work():
            try:
                result = morning.publish_draft(draft, cfg, now, items,
                                               sessions=sessions, cancel=cancel, cached=cached)
                error = ''
            except Exception as exc:
                result, error = None, str(exc)
            try:
                self.published.emit(serial, result, error)
            except RuntimeError:
                pass

        Thread(target=work, name='morning-publish-local', daemon=True).start()

    @Slot(int, object, str)
    def complete_publish(self, serial, result, error):
        job = self.publish_job
        if not self.running or not job or job['serial'] != serial:
            return
        self.publish_job = None
        now = datetime.now().astimezone()
        day = job['day'].isoformat()
        if day != now.date().isoformat() or day in self.dates:
            return
        if job['fingerprint'] != self.current_fingerprint():
            self.publish_retry_at = 0.0
            self.check()
            return
        self.error = error
        if result is not None and self.save_edition(result):
            self.notify_today(now)
        else:
            self.publish_retry_at = monotonic() + _FEED_RETRY_DELAYS[0]
        self.changed()

    def local_todos(self, cfg):
        return (self.manager.reminders.handle('listItems', {'status': 'open'})['items']
                if cfg['todos'] else [])

    def local_sessions(self, cfg):
        if cfg['recap']:
            from .morning_recap import snapshot
            return snapshot(self.manager.b)
        return ()

    @Slot()
    def petNoticeAccepted(self):
        # Direct same-thread receipt from the pet window, only if it displayed the bubble.
        self.pet_accepted = True

    def notify_today(self, now):
        day = now.date().isoformat()
        if (day not in self.dates or self.error or not self.cfg['notify']
                or not morning.is_due(self.cfg, now, self.notified)
                or self.manager.pet.config.get('soulDnd')):
            return
        try:
            morning.write_json(self.notice_path, {'date': day})
        except OSError as exc:
            self.error = str(exc)
            return
        self.notified = day
        en = getattr(self.manager.b, 'language', 'zh') == 'en'
        text = ('Your morning edition is ready. Want a quick look?' if en
                else '今天的早刊准备好了。要看看今天最值得读什么吗？')
        try:
            issue = morning.read_json(self.folder / f'{day}.json', {})
            if issue.get('newsFromCache'):
                cutoff = WallTime.fromisoformat(issue['newsAsOf']).astimezone()
                stamp = cutoff.strftime('%m-%d %H:%M')
                text = (f'The cached morning edition is ready (news as of {stamp}).' if en
                        else f'早报备稿已就绪（资讯截至 {stamp}）。要看看吗？')
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            pass
        self.pet_accepted = False
        if self.manager.pet.visible:
            self.manager.pet.morningReady.emit(text)
        if not self.pet_accepted:
            self.ready.emit(text)

    def begin(self, now):
        if self.busy:
            return
        cfg = self.cfg
        try:
            items = self.local_todos(cfg)
        except (ValueError, OSError) as exc:
            self.error = str(exc)
            self.changed()
            return
        self.busy = True
        self.error = ''
        self.serial += 1
        serial, folder = self.serial, self.folder
        english = self.english()
        self.cancel = Event()
        context = self.news_context(cfg, self.cancel)
        if cfg['recap']:
            context['sessions'] = self.local_sessions(cfg)

        def run():
            try:
                result = morning.generate(folder, cfg, now, items, english, context=context)
                error = ''
            except Exception as exc:
                result, error = None, str(exc)
            try:
                self.finished.emit(serial, result, error)
            except RuntimeError:
                pass  # Desktop was closed during a fetch.

        Thread(target=run, name='umeko-morning', daemon=True).start()
        self.updated.emit()

    def changed(self):
        self.updated.emit()
        if self.manager._page == 'umeko-morning':
            self.manager.event.emit('morning.changed', {})

    @Slot(int, object, str)
    def complete(self, serial, result, error):
        if not self.running or serial != self.serial:
            return
        self.busy = False
        self.error = error
        if result is not None:
            day = result['date']
            sources = result.get('sourceCount', 0)
            if sources and len(result.get('failed', ())) == sources:
                # Keep the latest good issue (including a cached issue for today).
                # A successful feed returning no articles is not a failure.
                self.defer_failed_feeds(day)
                self.changed()
                return
            if self.feed_retry_day == day:
                self.reset_feed_retry()
            self.save_edition(result)
            self.notify_today(datetime.now().astimezone())
        self.changed()

    def save_edition(self, result):
        day = result['date']
        try:
            morning.write_json(self.folder / f'{day}.json', result)
            dates = sorted(set(self.dates + [day]), reverse=True)
            self.dates = dates[:morning.DAYS]
            for old in dates[morning.DAYS:]:
                try:
                    (self.folder / f'{old}.json').unlink(missing_ok=True)
                except OSError:
                    continue
            return True
        except OSError as exc:
            self.error = str(exc)
            return False

    def defer_failed_feeds(self, day):
        now = datetime.now().astimezone()
        if self.feed_retry_day != day:
            self.reset_feed_retry(day)
        can_retry = (day == now.date().isoformat() and self.cfg['automatic']
                     and (not self.cfg['weekdays'] or now.weekday() < 5)
                     and self.feed_retry_count < len(_FEED_RETRY_DELAYS))
        self.feed_retry_at = None
        if can_retry:
            self.feed_retry_at = monotonic() + _FEED_RETRY_DELAYS[self.feed_retry_count]
            self.feed_retry_count += 1
        english = getattr(self.manager.b, 'language', 'zh') == 'en'
        if english:
            self.error = ('All sources are unavailable. Kept the last edition. '
                          + ('Will retry automatically.' if can_retry else 'Try again when back online.'))
        else:
            self.error = ('所有订阅源暂不可用，未覆盖原有早报。'
                          + ('稍后自动重试。' if can_retry else '网络恢复后可手动重试。'))

    def handle(self, method, args):
        if self.manager._page != 'umeko-morning':
            raise ValueError('Open Umeko Morning first')
        if method == 'reader':
            self.manager.showMorning()
            method = 'read'
        return self._dispatch(method, args)

    @Slot(str, 'QVariantMap', result='QVariantMap')
    def reader(self, method, args):
        if not self.running:
            return {'disabled': True}
        try:
            return self._dispatch(method, args)
        except (OSError, ValueError, TypeError) as exc:
            return {'error': str(exc)}

    def _dispatch(self, method, args):
        day = args.get('date', '')
        if method == 'save':
            if self.busy:
                raise ValueError('正在生成早报 / Generation in progress')
            cfg = morning.settings(args)
            morning.write_json(self.config_path, cfg)
            self.cfg, self.error, self.attempt = cfg, '', ''
            self.reset_feed_retry()
            self.reset_plan()
            self.arm()
            self.updated.emit()
        elif method == 'generate':
            self.begin(datetime.now().astimezone())
            day = ''
        elif method == 'reveal':
            today = datetime.now().astimezone().date().isoformat()
            saved = self.read_cards(today)
            kind = args.get('kind')
            if not isinstance(kind, str):
                raise ValueError('Unknown card')
            if morning_ritual.reveal(kind, today, self.cfg['sign'], saved) is None:
                return {'needsSign': True}
            morning.write_json(self.ritual_path, {'date': today, 'cards': saved})
            return {'face': morning_ritual.face(kind, saved[kind], today, self.cfg['sign'])}
        elif method == 'reminders':
            self.manager.pet.openReminders('', False)
        elif method == 'research':
            return self.research(args)
        elif method == 'resume':
            sid = args.get('id')
            if day in self.dates:
                issue = morning.read_json(self.folder / f'{day}.json', {})
                if (any(row['id'] == sid for row in issue.get('recap', []))
                        and any(s.get('id') == sid for s in self.manager.b._sessions)):
                    self.manager.b.openSession(sid)
                    return {'opened': True}
            raise ValueError('该会话已不可用 / Conversation no longer available')
        elif method != 'read':
            raise ValueError('Unknown Morning action')
        if not day and self.dates:
            day = self.dates[0]
        edition = morning.read_json(self.folder / f'{day}.json', {}) if day in self.dates else {}
        now = datetime.now().astimezone()
        today = now.date().isoformat()
        cards = {kind: morning_ritual.face(kind, index, today, self.cfg['sign'])
                 for kind, index in self.read_cards(today).items()}
        return dict(config=self.cfg, presets=list(morning.PRESETS), dates=self.dates,
                    edition=edition, busy=self.busy, error=self.error,
                    pendingDate=self.pending_date(now), preparing=bool(self.prep_job),
                    cards={kind: face for kind, face in cards.items() if face},
                    signs=morning_ritual.SIGNLIST)

    def read_cards(self, today):
        try:
            packet = morning.read_json(self.ritual_path, {})
            if isinstance(packet, dict) and packet.get('date') == today:
                cards = packet.get('cards')
                if isinstance(cards, dict):
                    return cards
        except (ValueError, OSError):
            pass
        return {}

    def research(self, args):
        manager = self.manager
        manager.synchronize()
        cowork = getattr(manager.b, 'cowork', None)
        if cowork and cowork.active and not cowork.activeRole:
            raise ValueError('请先打开一个 CoWork 会话 / Open a CoWork conversation first')
        token = args.get('token')
        day, url = args.get('date'), args.get('url')
        if not token or token != manager.session.get('token'):
            raise ValueError('会话已切换，请重试 / The conversation changed. Try again.')
        if day not in self.dates or not isinstance(url, str) or not morning.web_url(url):
            raise ValueError('无效的文章 / Invalid article')
        issue = morning.read_json(self.folder / f'{day}.json', {})
        if not any(row['url'] == url for row in issue.get('news', [])):
            raise ValueError('早报已更新，请重试 / The edition has changed.')
        prefix = ('Research this article. Verify the key claims and cite the original sources.'
                  if getattr(manager.b, 'language', 'zh') == 'en'
                  else '请深入调研这条早报资讯，核对关键事实，说明影响并附上原始来源。')
        manager.host_event('umeko-morning', {'event': 'session.draft', 'arguments': {
            'session': {'token': token}, 'text': prefix + '\n' + url}})
        manager.inputRequested.emit()
        return {'url': url}
