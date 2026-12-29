"""Explicit local capability updates. Checking never activates a new version."""
import json

from .bundled_providers import _version
from .local_provider_deployment import PROVIDERS


def read_pins(path):
    try:
        pins = json.loads(path.read_text(encoding='utf-8')).get('updates', {})
        if not isinstance(pins, dict) or len(json.dumps(pins)) > 48 * 1024:
            return {}
        return {key: pin for key, pin in pins.items()
                if isinstance(pin, dict) and type(pin.get('bytes')) is int and 0 < pin['bytes'] < 2**63
                and all(isinstance(pin.get(k), str) for k in ('version', 'platform', 'url', 'sha256'))}
    except (OSError, ValueError, AttributeError):
        return {}


def managed_copy(row):
    """The download target and the local copy shown by the action buttons can differ."""
    old = row.get('previousInstalls', {})
    if row.get('directory') or not old:
        return {**row, 'installedVersion': row.get('version', '') if row.get('removable') else '',
                'canVerify': row.get('state') == 'installed'}
    version = max(old, key=_version)
    local = old[version]
    return {**row, 'installedVersion': version, 'directory': local['directory'],
            'installedBytes': local['bytes'], 'removable': True, 'canVerify': local['state'] == 'installed'}


def available(rows, providers, online):
    """Group installed components only. A deployed Provider may outlive its cached ZIP."""
    packages = {spec.package: key for key, spec in PROVIDERS.items() if spec.package}
    accounts = {record['id']: record for record in providers if record.get('removable')}
    result = {}
    for key, row in rows.items():
        if not row.get('source') or row['state'] == 'unsupported':
            continue
        group = packages.get(key, row['capability'])
        # The desktop maps specific image Provider versions to engine/weight
        # versions. Only an app update can change that compatibility table.
        account = accounts.get(group) if key in packages else None
        if row['capability'] == 'provider-package' and not account:
            continue
        pin = {} if group in ('image-q8', 'image-bf16') else online.get(key, {})
        current = row['version'] if row['state'] == 'installed' else ''
        try:
            if account:
                current = account['version']
            elif not current:
                current = max(row.get('previousPaths', {}), key=_version, default='')
            target = pin.get('version', row['version'])
            if not current or _version(current) >= _version(target):
                continue
        except RuntimeError:
            continue
        result.setdefault(group, {})[key] = {
            'capability': group, 'current': current, 'version': target,
            'providerId': account['providerId'] if account else '',
            'url': pin.get('url', row['source'].get('url', '')),
            'bytes': pin.get('bytes', 0 if row['state'] == 'installed' else row['source']['bytes'])}
    return result


def download(manager, root, plan, online, report):
    pins = {key: online[key] for key in plan if online.get(key, {}).get('version') == plan[key]['version']}
    selected = {**manager._pins, **pins}
    report({key: {'state': 'queued', 'total': item['bytes'], 'bytes': 0} for key, item in plan.items()})
    for key, item in plan.items():
        row = manager.prepare(key, root, publish=False, report=report, pins=selected)['assets'][0]
        if item['providerId'] or key in ('quotemem-service', 'umeko-cua'):
            # Recheck cached packages before activating them, including the service runtime.
            row = manager._request(root, 'verify', updates=selected, id=key)
        if row['version'] != item['version'] or row['state'] != 'installed':
            raise ValueError('本地能力版本已变化，请重新检查更新')
    # Keep using the original catalog on errors, including interrupted downloads.
    snapshot = manager._request(root, 'list', updates=selected)
    return {'snapshot': snapshot, 'updated': plan, 'pins': pins}
