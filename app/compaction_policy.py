"""Desktop compaction settings and non-secret bridge route capabilities."""
DEFAULTS = {
    'early': True, 'targetWindow': 400000, 'idleCompaction': True, 'precomputeCompactionEnabled': True,
    'reusePrefix': True, 'restoreWorkingState': True, 'projectFocus': True,
    'clearOldResults': False,
}


def validate(value):
    if not isinstance(value, dict) or value.keys() - DEFAULTS.keys():
        raise ValueError('Unknown agent.compaction setting')
    for key, item in value.items():
        if key == 'targetWindow':
            if type(item) is not int or not 33000 < item <= 16 * 1024 * 1024:
                raise ValueError('Invalid agent.compaction.targetWindow')
        elif type(item) is not bool:
            raise ValueError('agent.compaction.' + key + ' must be boolean')
    return value


def routes(models, providers):
    by_id = {p.get('id'): p for p in providers}
    result = []
    for model in models:
        p = by_id.get(model.get('providerID'), {})
        api = p.get('api', '')
        mode = {'openai': 'automatic', 'anthropic': 'gateway'}.get(api, 'none')
        if p.get('prefixCacheMode') == 'none':
            mode = 'none'
        ttl = p.get('cacheTtlSec')
        result.append({**model, 'providerApi': api, 'wireApi': p.get('wireApi') or api,
                       'prefixCacheMode': mode, 'cacheTtlSec': ttl if type(ttl) is int and ttl > 0 else None})
    return result
