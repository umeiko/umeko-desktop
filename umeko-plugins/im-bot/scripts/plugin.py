"""One IMBot Widget. Each transport has its own private JSONL pipe and reply route."""
import json
import os
import subprocess
from threading import RLock, Thread

from umeko_plugin_sdk import Plugin, PluginError


CHANNELS = ('weixin', 'feishu', 'qqbot', 'custom')


class IMBot(Plugin):
    def __init__(self, context):
        super().__init__(context)
        self.lock = RLock()
        self.transports = {}
        self.pending = {}
        self.turns = {}
        self.states = {channel: {'phase': 'idle'} for channel in CHANNELS}
        self.agents = []
        self.unavailable = False
        self.listing = None
        with self.lock:
            for channel in CHANNELS:
                if (context.state_dir / (channel + '.json')).exists():
                    self._start(channel)

    def _start(self, channel):
        if channel in self.transports:
            return
        self.context.require('process.execute')
        env = {k: v for k, v in os.environ.items() if k.upper() not in
               ('NODE_OPTIONS', 'NODE_PATH', 'NODE_TLS_REJECT_UNAUTHORIZED', 'NODE_DEBUG', 'SSLKEYLOGFILE')}
        try:
            node = self.context.runtimes['node']['executable']
            script = self.context.package_dir / 'scripts' / 'bridge.mjs'
            process = subprocess.Popen(
                [node, str(script), channel], cwd=self.context.state_dir, env=env, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (KeyError, OSError):
            self.states[channel] = {'phase': 'offline'}
            return
        self.transports[channel] = process
        Thread(target=self._read, args=(channel, process), daemon=True, name='imbot-' + channel).start()

    def _send(self, channel, frame):
        process = self.transports.get(channel)
        if process:
            try:
                process.stdin.write(json.dumps(frame, ensure_ascii=True) + '\n')
                process.stdin.flush()
            except OSError:
                self.states[channel] = {'phase': 'offline'}

    def _read(self, channel, process):
        try:
            for line in process.stdout:
                frame = json.loads(line)
                with self.lock:
                    if self.transports.get(channel) is not process:
                        break
                    if 'state' in frame:
                        self.states[channel] = frame['state']
                        self._publish()
                        continue
                    operation = frame.get('operation')
                    args = frame.get('args', {})
                    turn = args.get('id')
                    if operation == 'im.startDirect':
                        if channel in self.turns and self.turns[channel] != turn:
                            self._send(channel, {'key': frame['key'], 'result': None})
                            continue
                        self.turns[channel] = turn
                        args['channel'] = channel
                    elif operation == 'im.link' and channel == 'weixin':
                        pass
                    elif operation not in ('im.status', 'im.cancel', 'im.sent') or not turn or self.turns.get(channel) != turn:
                        self._send(channel, {'key': frame['key'], 'result': None})
                        continue
                    try:
                        request = self._host(operation, args)
                        self.pending[request] = (channel, frame['key'], operation, turn)
                    except PluginError:
                        if operation != 'im.sent':
                            self.turns.pop(channel, None)
                        self._send(channel, {'key': frame['key'], 'result': None})
                    if operation == 'im.cancel':
                        self.turns.pop(channel, None)
        finally:
            with self.lock:
                if self.transports.get(channel) is process:
                    del self.transports[channel]
                    self.pending = {key: item for key, item in self.pending.items() if item[0] != channel}
                    turn = self.turns.pop(channel, None)
                    if turn:
                        try:
                            self._host('im.cancel', {'id': turn})
                        except PluginError:
                            pass
                    self.states[channel] = {'phase': 'offline'}
                    self._publish()
            process.stdin.close()
            process.stdout.close()
            if process.poll() is None:
                process.terminate()
            process.wait()

    def _host(self, operation, arguments):
        return self.context.request_host(operation, arguments, session=self.context.capture_session())

    def _snapshot(self):
        return {'channels': self.states.copy(), 'agents': self.agents, 'unavailable': self.unavailable,
                'refreshing': bool(self.listing)}

    def _publish(self):
        self.context.publish('imbot.state', self._snapshot())

    def on_event(self, name, data):
        if name == 'imbot.reply':
            with self.lock:
                for channel, turn in self.turns.items():
                    if turn == data.get('id'):
                        self._send(channel, {'method': 'reply', 'args': data})
                        break
            return
        if name != 'host.response':
            return
        with self.lock:
            request = data.get('requestId')
            result = data.get('result') if data.get('ok') else None
            if self.listing and request == self.listing:
                self.listing = None
                self.unavailable = result is None
                self.agents = result.get('agents', []) if result else []
                self._publish()
            elif request in self.pending:
                channel, key, operation, turn = self.pending.pop(request)
                if (self.turns.get(channel) == turn and operation in ('im.startDirect', 'im.status')
                        and (not result or result.get('state') not in ('busy', 'running'))):
                    self.turns.pop(channel, None)
                self._send(channel, {'key': key, 'result': result})

    def handle(self, method, arguments):
        if self.context.call_source != 'ui':
            raise PluginError('IMBot is managed from the Widget only')
        args = dict(arguments)
        channel = args.pop('channel', 'weixin')
        if channel not in CHANNELS:
            raise PluginError('Unknown IMBot channel')
        with self.lock:
            if method == 'refresh':
                if not self.listing:
                    self.listing = self._host('im.agents', {})
            elif method in ('login', 'pin', 'cancel', 'pause', 'resume', 'disconnect', 'retry', 'pair'):
                if method in ('login', 'resume') and not any(
                        row['id'] == args.get('agent') for row in self.agents):
                    raise PluginError('Select an available Super Agent')
                self._start(channel)
                if method != 'retry':
                    self._send(channel, {'method': method, 'args': args})
            else:
                raise PluginError('Unknown IMBot operation')
            return self._snapshot()

    def close(self):
        with self.lock:
            for process in self.transports.values():
                process.terminate()
            self.transports.clear()
        super().close()


def create_plugin(context):
    return IMBot(context)
