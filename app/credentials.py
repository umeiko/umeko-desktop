"""Keep stored provider keys opaque until a transport needs authentication."""
import threading


class StoredSecret:
    def __init__(self, account, token):
        self.account = account
        self.token = token
        self.cached = None
        self._lock = threading.Lock()

    def __deepcopy__(self, memo):
        # Workers receive provider snapshots. Resolve a given token only once.
        return self

    def resolve(self):
        from .storage import protect
        with self._lock:
            if self.cached is None:
                self.cached = protect(self.token, True, account=self.account)
                if self.token.startswith("keyring:") and self.cached:
                    # The next ordinary settings save commits the upgrade.
                    # Keep the original reference if the new key was denied.
                    try:
                        self.token = protect(self.cached, account=self.account)
                    except (OSError, RuntimeError, ValueError):
                        pass
            return self.cached


def provider_key(provider):
    value = (provider or {}).get("key", "")
    return value.resolve() if isinstance(value, StoredSecret) else value


def cached_provider_key(provider):
    """Redaction and form validation must never trigger authentication."""
    value = (provider or {}).get("key", "")
    return (value.cached or "") if isinstance(value, StoredSecret) else value
