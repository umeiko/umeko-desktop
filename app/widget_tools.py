"""Route manifest-declared Widget tools to their owning workers."""

import json
import re

from .im_widget_channel import DIRECT_REPLY_TOOL, DIRECT_WIDGET_ID
from .pi_capabilities import from_legacy, tool_enabled


TOOL_NAME = re.compile(r'(?:widget_|send_to_)[a-z0-9_]+')
RESERVED_TOOLS = {'send_to_user'}


class WidgetTools:
    def __init__(self, manager):
        self.manager = manager
        self.bindings = {}
        self.pending = {}
        self.warned = set()

    def declarations(self, widget):
        entry = self.manager.entries.get(widget, {})
        if widget == DIRECT_WIDGET_ID and entry.get('builtin'):
            return [DIRECT_REPLY_TOOL]
        agent = entry.get('agent', {})
        if not isinstance(agent, dict):
            return []
        bound = entry.get('lifecycle') == 'application' and 'sessions.manage' in entry.get('permissions', [])
        methods = agent.get('methods', {})
        declared = agent.get('tools', {})
        if not isinstance(methods, dict) or not isinstance(declared, dict):
            return []
        tools = []
        for name, declaration in declared.items():
            timer_tool = widget == 'scheduled-tasks' and entry.get('builtin') and name == 'scheduled_task'
            if (not isinstance(declaration, dict) or len(name) > 64
                    or not (timer_tool or TOOL_NAME.fullmatch(name)) or name in RESERVED_TOOLS):
                continue
            method, scope = declaration.get('method'), declaration.get('scope')
            if not isinstance(method, str) or method not in methods:
                continue
            if scope == 'global':
                if timer_tool or entry.get('lifecycle') != 'application':
                    continue
            elif scope != 'session' and (timer_tool or not bound or scope not in ('binding', 'channel', 'private')):
                continue
            spec = methods[method]
            if not isinstance(spec, dict) or not isinstance(spec.get('description'), str) or not isinstance(spec.get('parameters'), dict):
                continue
            tools.append({'name': name, 'widget': widget, 'method': method, 'scope': scope,
                          'description': spec['description'], 'parameters': spec['parameters']})
        return tools

    def catalog(self):
        declarations = [tool for widget in self.manager.entries for tool in self.declarations(widget)]
        counts = {}
        for tool in declarations:
            name = tool['name']
            counts[name] = counts.get(name, 0) + 1
        return [tool for tool in declarations if counts[tool['name']] == 1]

    def set_bindings(self, widget, agents, scope='binding'):
        bus = self.manager.global_agents
        key = (widget, scope)
        previous = self.bindings.get(key, set())
        changed = previous ^ agents
        if not changed:
            return
        if agents:
            self.bindings[key] = agents
        else:
            self.bindings.pop(key, None)
        for record in self.manager.b._pool.records.values():
            if getattr(record, 'global_agent', '') in changed and record.process:
                record.stale = True
        if bus.active:
            bus.changed(persist=False)

    def bind(self, widget, args):
        agents = args.get('agents')
        scope = args.get('scope', 'binding')
        if (set(args) - {'agents', 'scope'} or scope not in ('binding', 'private')
                or not isinstance(agents, list) or len(agents) > 16
                or any(not isinstance(agent, str) or not re.fullmatch(r'[a-f0-9]{32}', agent) for agent in agents)
                or not any(tool['scope'] == scope for tool in self.declarations(widget))):
            raise ValueError('Invalid Widget tool bindings')
        bus = self.manager.global_agents
        self.set_bindings(widget, set(agents) & bus.agents.keys() - {bus.pet_assistant_id}, scope)
        return {}

    def session_tools_changed(self, record=None, *, include_global=False):
        pool = self.manager.b._pool
        for current in (record,) if record is not None else tuple(pool.records.values()):
            if not getattr(current, 'process', None):
                continue
            if current.global_agent and include_global:
                current.stale = True
                continue
            if current.global_agent and current.global_agent != self.manager.global_agents.pet_assistant_id:
                continue
            if pool.protected(current):
                current.stale = True
            else:
                pool.retire(current)

    def _session_allowed(self, tool, record, *, include_pi_disabled):
        if not record:
            return False
        manager, widget = self.manager, tool['widget']
        if record.global_agent:
            return (widget == 'scheduled-tasks' and tool['name'] == 'scheduled_task'
                    and manager.pet.assistant.owns(record))
        if getattr(record, 'terminal_owned', False):
            return False
        meta = manager.b.store.data.get('sessionMeta', {}).get(record.id, {})
        if meta.get('pluginSession') or not manager.session_enabled_for(widget, record):
            return False
        if getattr(record, 'workbench', None) and tool['name'] not in record.workbench.get('tools', ()):
            return False
        if getattr(record, 'cowork', '') and not manager.b.cowork.allows_session_widget_tool(record, tool['name']):
            return False
        if include_pi_disabled:
            return True
        blocked = getattr(record, 'blocked_tools', ())
        profile = from_legacy(getattr(record, 'pi_capabilities', {}), blocked)
        return (tool['name'] not in blocked
                and tool_enabled(profile, {'name': tool['name'], 'owner': 'builtin:widget-tools'}))

    def active(self, record=None, *, agent=''):
        return self._available(record, agent=agent)

    def _enabled(self, widget):
        sandbox = getattr(self.manager.b, 'windowsSandbox', None)
        return self.manager.enabled(widget) and not (sandbox and sandbox.state['enabled']
            and 'process.execute' in self.manager.entries.get(widget, {}).get('permissions', []))

    def runtime_tools(self, record):
        tools = self.active(record)
        # Register once on the main Pi instance, even if the bot links later.
        # Pi exposes IM_reply only for a verified IM turn. call() checks the
        # actual worker, binding and turn again at delivery time.
        if record.global_agent and not getattr(record, 'im_channel', '') and not getattr(record, 'agent_task_id', None):
            if DIRECT_REPLY_TOOL not in tools:
                tools.append(DIRECT_REPLY_TOOL)
            trusted = getattr(self.manager.global_agents.im_channel, 'is_trusted_direct_widget', lambda _: False)
            for tool in self.catalog():
                widget = tool['widget']
                if (tool['scope'] == 'channel' and tool not in tools and self._enabled(widget) and trusted(widget)):
                    tools.append(tool)
        return tools

    def configurable(self, record):
        return [tool for tool in self._available(record, include_pi_disabled=True) if tool['scope'] in ('session', 'global')]

    def _available(self, record, *, agent='', include_pi_disabled=False):
        bus = self.manager.global_agents
        identifier = record.global_agent if record else agent
        run = bus.im_channel.active.get(record.key) if record else None
        group_runs = getattr(getattr(bus, 'group_chat', None), 'active', ())
        is_direct = getattr(bus.im_channel, 'is_direct', lambda _: run.widget == DIRECT_WIDGET_ID)
        private = (not run or is_direct(record)) and not (record and (getattr(record, 'im_channel', '') or record.key in group_runs
                                              or getattr(record, 'agent_task_id', None)))
        tools = []
        if (run and run.record is record and getattr(run, 'interactive', False)
                and is_direct(record) and getattr(run, 'uses_direct_reply', run.widget == DIRECT_WIDGET_ID)
                and bus.active and identifier in bus.agents and self._enabled(run.widget)
                and self.manager.workers.get(run.widget, {}).get('ready')):
            tools.append(DIRECT_REPLY_TOOL)
        for tool in self.catalog():
            widget = tool['widget']
            if tool is DIRECT_REPLY_TOOL or not self._enabled(widget):
                continue
            scope = tool['scope']
            if scope == 'global' and identifier:
                if not bus.active or identifier not in bus.agents:
                    continue
                if record and (getattr(record, 'agent_task_id', '') or getattr(record, 'terminal_owned', False)):
                    continue
                if identifier == bus.pet_assistant_id and not self.manager.pet.assistant.owns(
                        record or bus.records.get(identifier)):
                    continue
                if not record or include_pi_disabled or tool['name'] not in getattr(record, 'blocked_tools', ()):
                    tools.append(tool)
                continue
            if scope in ('session', 'global'):
                if self._session_allowed(tool, record, include_pi_disabled=include_pi_disabled):
                    tools.append(tool)
                continue
            if not bus.active or identifier not in bus.agents or not self.manager.workers.get(widget, {}).get('ready'):
                continue
            if (scope in ('binding', 'private') and (scope == 'binding' or private)
                    and identifier in self.bindings.get((widget, scope), ())):
                tools.append(tool)
            elif scope == 'channel' and run and run.record is record and run.interactive and run.widget == widget:
                tools.append(tool)
        return tools

    def call(self, record, args, reply):
        if (not isinstance(args, dict) or set(args) != {'name', 'arguments'}
                or not isinstance(args['arguments'], dict)):
            return {'ok': False, 'error': 'Invalid Widget tool arguments'}
        tool = next((item for item in self.active(record) if item['name'] == args['name']), None)
        if tool is None:
            return {'ok': False, 'error': '当前会话没有该 Widget 工具的权限。'}
        if tool is DIRECT_REPLY_TOOL:
            return self.manager.global_agents.im_channel.send_reply(record, args['arguments'], reply)
        arguments = json.dumps(args['arguments'], ensure_ascii=False)
        if len(arguments.encode('utf-8')) > 65536:
            return {'ok': False, 'error': 'Widget tool arguments exceed 64 KiB'}
        if tool['scope'] == 'session' or (tool['scope'] == 'global' and not record.global_agent):
            if not self.manager.application(tool['widget']) and record is not self.manager.b._view:
                return {'ok': False, 'error': '请切回原会话后再使用该会话级 Widget 工具。'}
            self.manager.bridge.remember(record)
            session = self.manager.bridge.snapshot(record)
        else:
            session = {'token': record.key, 'id': record.id, 'boundAgent': record.global_agent}
            if tool['scope'] == 'channel':
                session['channelTurn'] = self.manager.global_agents.im_channel.active[record.key].id
        token = self.manager.call_for(tool['widget'], tool['method'], arguments,
                                      agent=True, session=session, timeout_ms=35000)
        if not token:
            return {'ok': False, 'error': 'Widget 暂时无法处理工具请求。'}
        self.pending[token] = (record, tool, session.get('channelTurn'), reply)
        return None

    def complete(self, token, value):
        if pending := self.pending.pop(token, None):
            record, tool, turn, reply = pending
            run = self.manager.global_agents.im_channel.active.get(record.key)
            if tool not in self.active(record) or turn and (not run or run.id != turn):
                value = {'ok': False, 'error': 'Widget 工具的权限或当前回合已变化。'}
            elif len(json.dumps(value, ensure_ascii=False).encode('utf-8')) > 524288:
                value = {'ok': False, 'error': 'Widget tool result exceeds 512 KiB'}
            reply(value)

    def ready(self, widget, entry):
        from .im_widget_channel import WIDGET_ID
        version = (widget, entry.get('version', ''))
        if (widget == WIDGET_ID and version not in self.warned
                and not any(tool['scope'] == 'channel' for tool in self.declarations(widget))):
            self.warned.add(version)
            return f'“{entry["name"]}”依赖新版 Umeko 已移除的宿主工具。请卸载当前 Widget 并安装最新版。'
        return ''
