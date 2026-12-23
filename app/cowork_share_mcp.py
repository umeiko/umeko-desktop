"""Portable recipes for selected, role-scoped MCP tools. No command execution here."""
from __future__ import annotations

from hashlib import sha256
import json
import re

SERVER = re.compile(r'[A-Za-z0-9_-]{1,256}')
TOOL = re.compile(r'[A-Za-z0-9_]{1,42}')
ENV = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,99}')
PACKAGE = r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}'
HTTPS = re.compile(r'https://(?:[a-zA-Z0-9-]+\.)+[A-Za-z]{2,63}(?::([0-9]{1,5}))?(?:/(?:v[0-9]+/)?mcp)?/?')
INVALID = '不支持的 MCP 安装配置 / Unsupported MCP recipe'


def prefix(name):
    # Same private namespace as privateMcpEntries in runtime/bridge.mjs.
    return 'mcp__cw_' + sha256(name.encode()).hexdigest()[:12] + '__'


def _recipe(config):
    """Rebuild from allowed fields. Never export arbitrary args, URL tokens, or env/header values."""
    if (not isinstance(config, dict) or config.get('enabled') is False or config.get('cwd')
            or config.get('oauth') is not None or config.get('auth') or config.get('exposure') == 'hidden'):
        return None
    command, args, url = config.get('command'), config.get('args'), config.get('url')
    endpoint = HTTPS.fullmatch(url) if isinstance(url, str) and len(url) <= 512 else None
    if endpoint and not command and 0 < int(endpoint.group(1) or 443) <= 65535:
        result = {'url': url}
        field, key_pattern = 'headers', r'[A-Za-z][A-Za-z0-9_-]{0,79}'
    elif isinstance(args, list) and all(isinstance(s, str) for s in args) and not url:
        if command == 'uvx':
            spec = PACKAGE + r'(?:==[0-9][a-zA-Z0-9.-]{0,39})?'
            valid = (len(args) == 1 and re.fullmatch(spec, args[0]) or
                     len(args) == 3 and args[0] == '--from' and re.fullmatch(spec, args[1])
                     and re.fullmatch(PACKAGE, args[2]))
        elif command == 'npx':
            spec = rf'(?:@{PACKAGE}/)?{PACKAGE}(?:@(?:latest|[0-9][a-zA-Z0-9.-]{{0,39}}))?'
            valid = args and args[:-1] in ([], ['-y'], ['--yes']) and re.fullmatch(spec, args[-1])
        else:
            return None
        if not valid:
            return None
        result = {'command': command, 'args': args}
        field, key_pattern = 'env', r'[A-Z][A-Z0-9_]{0,79}'
    else:
        return None
    fields = config.get(field, {})
    if not isinstance(fields, dict) or len(fields) > 12:
        return None
    for key, value in fields.items():
        if not re.fullmatch(key_pattern, key) or not isinstance(value, str):
            return None
        result.setdefault(field, {})[key] = 'Bearer ' if field == 'headers' and value.startswith('Bearer ') else ''
    return result


def read_recipes(path):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 1_000_000:
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, RecursionError):
        return {}
    servers = data.get('mcpServers') if isinstance(data, dict) else None
    return {key: item for key, cfg in servers.items() if (item := _recipe(cfg))} if isinstance(servers, dict) else {}


def export_tool(row, name, result, recipes, servers, missing):
    owner = row.get('toolOwners', {}).get(name, '')
    if owner.startswith('cowork:mcp:') and name.startswith('mcp__'):
        server = owner.removeprefix('cowork:mcp:')
        tool = name.split('__', 2)[-1]
        if server in recipes and name == prefix(server) + tool and TOOL.fullmatch(tool):
            servers[server] = recipes[server]
            result.setdefault('mcpTools', {}).setdefault(server, []).append(tool)
            return
        name = f'mcp__{server}__{tool}'
    missing.add(name)


def validate(package):
    servers = package.get('mcpServers', {})
    if not isinstance(servers, dict) or len(servers) > 16 or ('mcpServers' in package and not servers):
        raise ValueError(INVALID)
    namespaces = set()
    for name, config in servers.items():
        ns = name.replace('-', '_')
        if (not SERVER.fullmatch(name) or name in ('__proto__', 'constructor', 'prototype') or ns in namespaces
                or not isinstance(config, dict) or _recipe(config) != config):
            raise ValueError(INVALID)
        namespaces.add(ns)
    role = package['role']
    used = {}
    for row in [role, *role.get('subagents', [])]:
        mapping = row.get('mcpTools', {})
        if not isinstance(mapping, dict):
            raise ValueError(INVALID)
        count = len(row.get('tools', []))
        for name, tools in mapping.items():
            if (name not in servers or not isinstance(tools, list) or not tools
                    or any(not isinstance(tool, str) or not TOOL.fullmatch(tool) for tool in tools)):
                raise ValueError(INVALID)
            count += len(tools)
            used.setdefault(name, set()).update(tools)
        if mapping and count > (128 if row is role else 32):
            raise ValueError(INVALID)
    if set(used) != set(servers):
        raise ValueError(INVALID)
    return [{'name': name, 'source': config['url'] if 'url' in config else ' '.join([config['command'], *config['args']]),
             'tools': sorted(used[name]), 'fields': list(config.get('headers') or config.get('env', {}))}
            for name, config in servers.items()]


def selected_config(package, choices):
    """Only the recipient can grant a server access to a named local environment variable."""
    configs = {}
    for name, values in choices.items():
        if name not in package.get('mcpServers', {}) or not isinstance(values, dict):
            raise ValueError(INVALID)
        config = package['mcpServers'][name]
        field = 'headers' if 'url' in config else 'env'
        fields = config.get(field, {})
        if set(values) != set(fields) or any(not isinstance(v, str) or not ENV.fullmatch(v) for v in values.values()):
            raise ValueError('请为 MCP 填写本机环境变量名 / Specify local environment variable names for MCP')
        configs[name] = dict(config)
        if fields:
            configs[name][field] = {k: fields[k] + '${' + v + '}' for k, v in values.items()}
    return configs


def bind_tools(category, role, configs):
    """Restore exactly the exported permissions for each role without enabling unrelated MCP tools."""
    def bind(row, spec):
        for name, tools in spec.get('mcpTools', {}).items():
            if name in configs:
                for suffix in dict.fromkeys(tools):
                    tool = prefix(name) + suffix
                    row['tools'].append(tool)
                    row.setdefault('toolOwners', {})[tool] = 'cowork:mcp:' + name
    bind(category, role)
    children = {row['id']: row for row in role.get('subagents', [])}
    for child in category['subagents']:
        bind(child, children[child['id']])
