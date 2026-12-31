"""The private Pi model group and its configured provider/model pairs."""

from .model_capabilities import normalize_model
from .model_context import runtime_caps
from .model_reasoning import reasoning_levels, reconcile_effort
from .multimodal_settings import MULTIMODAL_APIS, is_generation_plugin

GROUP_PROVIDER = "@umeko-model-group"
# Physical model aliases cannot contain whitespace.
GROUP_MODEL = "@umeko/model group"
GROUP_SELECTION = (GROUP_PROVIDER, GROUP_MODEL)
MAX_MEMBERS = 64
GROUP_ROUTING = ("failover", "round-robin")


def routing(data):
    value = data.get("modelGroup", {}).get("routing")
    return value if value in GROUP_ROUTING else GROUP_ROUTING[0]


def model_choices(gateway, *, include_hidden=False):
    models = gateway.models(include_hidden=True) if include_hidden else gateway.models()
    rows = [dict(row, label=row["id"], group=False) for row in models]
    group = getattr(gateway, "model_group_descriptor", lambda: None)()
    if group is not None:
        rows.append(dict(group, providerID=GROUP_PROVIDER, owned_by="", label="Model group", group=True))
    return rows


def select_route(gateway, alias, *, include_hidden=False):
    # Match the exact routes offered by the host, including the virtual group.
    route = next((row for row in model_choices(gateway, include_hidden=include_hidden) if row["id"] == alias), None)
    if route is None:
        raise ValueError("请选择已配置的模型或已启用的模型组")
    return route


def composer_selection(route, alias, effort):
    levels = route.get("reasoningLevels", [])
    return {"alias": alias, "provider": route.get("providerID", ""), "group": route.get("group", False),
            "levels": levels, "format": route.get("reasoningFormat", "openai"),
            "effort": reconcile_effort(effort, levels)}


def member_key(row):
    return row.get("provider"), row.get("model")


def configured_members(data, *, internal_ready=True):
    """Resolve members in priority order, retaining stale rows for settings."""
    group = data.get("modelGroup", {})
    providers = {p["id"]: p for p in data["providers"]
                 if p["api"] not in MULTIMODAL_APIS and not is_generation_plugin(p)
                 and (p["api"] != "internal" or internal_ready)}
    for member in group.get("members", [])[:MAX_MEMBERS]:
        provider, alias = member_key(member)
        account = providers.get(provider)
        model = next((m for m in account["models"] if m["alias"] == alias), None) if account else None
        yield member, account, model


def descriptor(data, *, internal_ready=True):
    if not data.get("modelGroup", {}).get("enabled"):
        return None
    resolved = [(provider, normalize_model(model)) for _, provider, model in configured_members(data, internal_ready=internal_ready) if model]
    if not resolved:
        return None
    retries = []
    for provider, _ in resolved:
        raw = (provider or {}).get("streamMaxRetries")
        retries.append(int(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) and 0 <= raw <= 100 else 5)
    return {"id": GROUP_MODEL, "contextWindow": min(row["contextWindow"] for _, row in resolved),
            **runtime_caps(*(row for _, row in resolved)),
            "input": ["text", "image"] if any(row["vision"] for _, row in resolved) else ["text"],
            "streamMaxRetries": max(retries, default=5)}


def settings(data, *, internal_ready=True):
    enabled = data.get("modelGroup", {}).get("enabled", False)
    members = []
    for member, provider, model in configured_members(data, internal_ready=internal_ready):
        row = {**member, "available": bool(model)}
        if model:
            row.update(providerName=provider["name"], levels=reasoning_levels(model))
            row["effort"] = reconcile_effort(row.get("effort", "off"), row["levels"])
        members.append(row)
    choices = [{"provider": provider["id"], "providerName": provider["name"],
                "model": model["alias"], "levels": reasoning_levels(model)}
               for provider in data["providers"]
               if provider["api"] not in MULTIMODAL_APIS and not is_generation_plugin(provider)
               and (provider["api"] != "internal" or internal_ready)
               for model in provider["models"] if model.get("hidden") is not True]
    return {"enabled": enabled, "ready": enabled and any(row["available"] for row in members),
            "members": members, "choices": choices, "limit": MAX_MEMBERS, "routing": routing(data)}
