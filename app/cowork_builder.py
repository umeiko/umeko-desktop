"""Data-only Coworker sidebars. Never interpret widget settings as QML or code."""
import json
import re

KEY = re.compile(r'[a-zA-Z][a-zA-Z0-9_-]{0,39}')
ICONS = ('report', 'research', 'map', 'word', 'excel', 'html', 'slides', 'quiz', 'translate', 'video')
OUTPUTS = ('md', 'reference', 'chat', 'txt', 'csv', 'json', 'html', 'docx', 'xlsx', 'pptx', 'pdf')
TITLES = ('actionsTitle', 'sourcesTitle', 'artifactsTitle')


def default_widget(zh=True):
    def label(cn, en):
        return cn if zh else en

    return {'actions': [
        {'id': 'collect', 'label': label('获取数据源', 'Collect data'), 'icon': 'research',
         'prompt': label('根据用户指定的来源收集数据，注明出处与获取时间，整理为可复用的参考资料。',
                         'Collect data from the requested sources. Include origins and retrieval dates.'),
         'output': 'reference', 'fields': [
             {'id': 'source', 'label': label('数据来源', 'Data source'), 'type': 'textarea',
              'placeholder': label('输入网址、文件位置或要查找的内容', 'Enter a URL, file path or research topic'),
              'required': True}]},
        {'id': 'report', 'label': label('生成报告', 'Create report'), 'icon': 'report',
         'prompt': label('根据选中的资料和用户的要求撰写报告，概括关键发现、证据与建议，注明来源。',
                         'Write a report using the selected sources and requirements. Cite evidence and give recommendations.'),
         'output': 'md', 'fields': [
             {'id': 'topic', 'label': label('报告要求', 'Requirements'), 'type': 'textarea',
              'placeholder': label('例如，汇总本周变化，列出需要跟进的事项', 'Summarize changes and follow-up items')},
             {'id': 'detail', 'label': label('详略程度', 'Detail'), 'type': 'select',
              'options': [label('简明摘要', 'Summary'), label('完整报告', 'Full report')]}]}
    ]}


def _check(obj, keys):
    if not isinstance(obj, dict) or set(obj) - set(keys):
        raise ValueError('Expected an object with only these keys: ' + ', '.join(keys))


def _text(obj, key, limit, *, required=False):
    text = obj.get(key, '')
    if (not isinstance(text, str) or len(text) > limit or '\0' in text
            or (required and not text.strip())):
        raise ValueError(f'Invalid {key} (up to {limit} characters)')
    return text.strip()


def _items(obj, key, limit, parse):
    items = obj.get(key, [])
    if not isinstance(items, list) or len(items) > limit:
        raise ValueError(f'Expected up to {limit} {key}')
    ids = set()
    result = []
    for item in items:
        if not isinstance(item, dict) or not KEY.fullmatch(_text(item, 'id', 40)) or item['id'] != item['id'].strip():
            raise ValueError(f'Invalid {key} id')
        if item['id'] in ids or item['id'] in ('constructor', 'prototype', 'toString', 'valueOf'):
            raise ValueError(f'Duplicate or reserved id in {key}')
        ids.add(item['id'])
        result.append({'id': item['id'], **parse(item)})
    return result


def _field(item):
    _check(item, ('id', 'type', 'label', 'placeholder', 'required', 'default', 'options'))
    kind = item.get('type', 'text')
    required = item.get('required', False)
    if kind not in ('text', 'textarea', 'select', 'boolean') or not isinstance(required, bool):
        raise ValueError('Expected text, textarea, select or boolean and a boolean required flag')
    field = {'type': kind, 'label': _text(item, 'label', 64, required=True), 'required': required,
             'placeholder': _text(item, 'placeholder', 180)}
    if kind == 'select':
        options = item.get('options')
        if (not isinstance(options, list) or not 1 <= len(options) <= 24 or
                any(not isinstance(v, str) or not v.strip() or len(v) > 80 or '\0' in v for v in options)
                or len(set(options)) != len(options) or item.get('default', options[0]) not in options):
            raise ValueError('Expected 1–24 distinct options and a matching default')
        field.update(options=options, default=item.get('default', options[0]))
    elif 'options' in item:
        raise ValueError('Only select fields support options')
    elif kind == 'boolean':
        if not isinstance(item.get('default', False), bool):
            raise ValueError('Expected a boolean default')
        field['default'] = item.get('default', False)
    else:
        field['default'] = _text(item, 'default', 2000 if kind == 'textarea' else 300)
    return field


def _action(item):
    _check(item, ('id', 'label', 'description', 'prompt', 'icon', 'output', 'fields'))
    icon, output = item.get('icon', 'report'), item.get('output', 'md')
    if icon not in ICONS or output not in OUTPUTS:
        raise ValueError('Unknown action icon or output. See help topic cowork.')
    return {'label': _text(item, 'label', 32, required=True), 'description': _text(item, 'description', 240),
            'prompt': _text(item, 'prompt', 4000, required=True), 'icon': icon, 'output': output,
            'fields': _items(item, 'fields', 10, _field)}


def validate_widget(widget):
    _check(widget, (*TITLES, 'actions'))
    if len(json.dumps(widget, ensure_ascii=False)) > 96000:
        raise ValueError('Widget configuration too large')
    return {**{key: _text(widget, key, 16) for key in TITLES}, 'actions': _items(widget, 'actions', 16, _action)}


def action_inputs(action, values):
    _check(values, [f['id'] for f in action['fields']])
    result = []
    for field in action['fields']:
        key, kind = field['id'], field['type']
        value = values.get(key, field['default'])
        if kind == 'boolean':
            if not isinstance(value, bool) or (field['required'] and not value):
                raise ValueError(key)
        elif kind == 'select':
            if value not in field['options']:
                raise ValueError(key)
        else:
            value = _text({key: value}, key, 8000 if kind == 'textarea' else 500, required=field['required'])
        result.append({'id': key, 'label': field['label'], 'value': value})
    return result


def builder_guidance(identifier):
    return (
        '\n\nCoworker builder mode is ON for type ' + identifier + '. Treat user messages as design requests. '
        'Use umeko_desktop help with topic cowork, then cowork.get with this type id. '
        'Use cowork.actions.upsert/remove for individual action cards and cowork.update for role instructions '
        'or section titles. You have ordinary Coding tools and approval rules while building. '
        'Create and edit requested MCP servers and Skills using Coding tools, then register them on this role '
        'with cowork.mcp.add and cowork.skills.save or cowork.skills.import. Use cowork.tools.list and '
        'cowork.update to change the tools and skills for normal runs. Preserve unrelated settings. '
        'Verify results. Do not execute sample tasks or edit Umeko settings files directly. '
        'Changes affect all instances of this type. The user can turn off builder mode to run a card.')


def _save_skill(cowork, identifier, config):
    from PySide6.QtCore import QIODevice, QSaveFile
    from .global_agent_skills_worker import skill_document

    _check(config, ('name', 'description', 'content', 'replace'))
    name = _text(config, 'name', 64, required=True)
    data = skill_document(name, _text(config, 'description', 1024, required=True),
                          _text(config, 'content', 65536, required=True))
    role = cowork.categories[identifier]
    root = cowork.skill_roots(identifier, for_type=True)['project']
    path = root / identifier / name / 'SKILL.md'
    if path.resolve() != path or path.is_symlink():
        raise ValueError('Redirected Skill path')
    if path.exists() and config.get('replace') is not True:
        raise ValueError('Skill 已存在。修改前先读取内容，再传 replace=true')
    if not path.exists() and config.get('replace'):
        raise ValueError('Skill not found for replacement')
    selected = list(dict.fromkeys([*role['skills'], str(path)]))
    if len(selected) > 32:
        raise ValueError('最多启用 32 个 Skill')
    path.parent.mkdir(parents=True, exist_ok=True)
    target = QSaveFile(str(path))
    if not target.open(QIODevice.WriteOnly) or target.write(data) != len(data):
        target.cancelWriting()
        raise OSError(target.errorString())
    # Keep the previous file until the role change has been durably recorded.
    try:
        cowork._save_category({**role, 'skills': selected})
    except OSError:
        target.cancelWriting()
        raise
    if not target.commit():
        cowork._save_category(role)
        raise OSError(target.errorString())
    cowork.changed.emit()
    cowork.resourcesChanged.emit()
    return {'id': identifier, 'skill': str(path), 'enabled': True}


def _tool_options(cowork, identifier, caller):
    rows = cowork._tool_rows(caller, type_id=identifier)
    return [row for row in cowork._tool_options(rows) if row['valid'] and not row['managed']]


def manage(cowork, operation, args, caller):
    if not cowork.b.desktopSettings['coworkEnabled']:
        raise ValueError('请先在设置中启用协同办公 / Enable Cowork first')
    identifier = args.get('id')
    local = bool(getattr(caller, 'cowork', ''))
    if local:
        if (not getattr(caller, 'cowork_builder', '') or caller.cowork_builder != cowork._category(caller)['id']
                or not cowork.allows_desktop_control(caller) or operation == 'cowork.create'
                or identifier and identifier != cowork._category(caller)['id']):
            raise ValueError('请在当前自定义 Coworker 的搭建模式中操作 / Use builder mode for this Coworker')
    if operation == 'cowork.list':
        return {'types': [{'id': key, 'name': cowork._local(row['name']), 'custom': bool(row.get('custom'))}
                          for key, row in cowork.categories.items() if not local or key == cowork._category(caller)['id']]}
    creating = operation == 'cowork.create'
    if not creating and identifier not in cowork.categories:
        raise ValueError('Coworker type not found')
    current = cowork.typeDetails(identifier or '')
    if operation == 'cowork.get':
        return {'id': identifier, 'config': {k: current[k] for k in
                ('name', 'description', 'prompt', 'context', 'tools', 'skills', 'subagents', 'widget') if k in current}}
    if not creating and not current.get('custom'):
        raise ValueError('内置 Coworker 不支持搭建 / Built-in Coworkers are read-only')
    config = args.get('config', {})
    if operation == 'cowork.tools.list':
        return {'enabled': current['tools'], 'available': [
            {key: row[key] for key in ('id', 'label', 'source')} for row in _tool_options(cowork, identifier, caller)]}
    if operation in ('cowork.mcp.add', 'cowork.mcp.list'):
        if cowork.mcpBusy:
            raise ValueError('MCP discovery is busy')
        text = json.dumps(config, ensure_ascii=False) if operation == 'cowork.mcp.add' else ''
        cowork._load_mcp_tools(identifier, text)
        if cowork.mcpError:
            raise ValueError(cowork.mcpError)
        return {'servers': []}
    if operation in ('cowork.skills.save', 'cowork.skills.list'):
        if cowork._skill_job:
            raise ValueError('Skill library is busy')
        if operation == 'cowork.skills.save':
            return _save_skill(cowork, identifier, config)
        cowork._run_skill_job(identifier, getattr(caller, 'workspace', ''))
        if cowork.resourceError:
            raise ValueError(cowork.resourceError)
        return {'enabled': current['skills']}
    if operation.startswith('cowork.actions.'):
        actions = list(current['widget']['actions'])
        key = args.get('actionId') or config.get('id')
        index = next((i for i, item in enumerate(actions) if item['id'] == key), None)
        if operation == 'cowork.actions.remove':
            if index is None:
                raise ValueError('Action not found')
            actions.pop(index)
        elif index is None:
            actions.append(config)
        else:
            actions[index] = {**actions[index], **config}
        config = {'widget': {'actions': actions}}
    _check(config, ('name', 'description', 'prompt', 'widget', 'context', 'tools', 'skills', 'subagents',
                    'addTools', 'removeTools', 'addSkills', 'removeSkills'))
    if not config or creating and not config.get('name'):
        raise ValueError('Provide changes and a name for new Coworkers')
    config = dict(config)
    for key in ('tools', 'skills'):
        add, remove = (config.pop(prefix + key.title(), []) for prefix in ('add', 'remove'))
        if (not all(isinstance(items, list) and all(isinstance(x, str) for x in items)
                    for items in (add, remove, config.get(key, []))) or (key in config and (add or remove))):
            raise ValueError('Supply either a list or additions/removals for ' + key)
        if add or remove:
            config[key] = [item for item in dict.fromkeys(current[key] + add) if item not in remove]
    if 'tools' in config:
        selectable = {row['id'] for row in _tool_options(cowork, identifier or '', caller)}
        unknown = set(config['tools']) - set(current['tools']) - selectable
        if unknown:
            raise ValueError('Unavailable tools. Check cowork.tools.list: ' + ', '.join(sorted(unknown)))
    if 'widget' in config:
        _check(config['widget'], (*TITLES, 'actions'))
        base = current.get('widget') or default_widget(cowork.b.language.startswith('zh'))
        config = {**config, 'widget': {**base, **config['widget']}}
    saved = cowork.saveType(json.dumps({**current, **config}, ensure_ascii=False))
    if not saved:
        raise ValueError(cowork.problem or 'Coworker is busy')
    return {'id': saved, 'name': cowork.typeDetails(saved)['name'],
            'actions': [item['id'] for item in cowork.categories[saved]['widget']['actions']]}
