"""Provider discovery through Python entry points (group `ian.providers`).

A provider package exposes a module-level `provider` that is either an adapter
instance or a zero-arg factory returning one. Installing a third-party package that
declares the entry point is all it takes to add a web AI — no core change.
"""

from __future__ import annotations

import logging
from importlib.metadata import entry_points

from ian.application.ports import ProviderAdapter
from ian.domain.errors import UnknownProvider

log = logging.getLogger(__name__)

GROUP = "ian.providers"


class ProviderRegistry:
    def __init__(self, adapters: dict[str, ProviderAdapter] | None = None):
        self._adapters: dict[str, ProviderAdapter] = dict(adapters or {})

    @classmethod
    def discover(cls, *, include_fake: bool = False) -> ProviderRegistry:
        found: dict[str, ProviderAdapter] = {}
        for ep in entry_points(group=GROUP):
            if ep.name == "fake" and not include_fake:
                continue
            try:
                obj = ep.load()
                adapter = obj if isinstance(obj, ProviderAdapter) else obj()
                if not isinstance(adapter, ProviderAdapter):
                    raise TypeError(f"{ep.value} is not a ProviderAdapter")
            except Exception as exc:  # one broken plugin must not take the others down
                log.warning("provider %s failed to load: %s", ep.name, exc)
                continue
            found[adapter.info.id] = adapter
        return cls(found)

    def register(self, adapter: ProviderAdapter) -> None:
        self._adapters[adapter.info.id] = adapter

    def get(self, provider_id: str) -> ProviderAdapter:
        try:
            return self._adapters[provider_id]
        except KeyError:
            known = ", ".join(sorted(self._adapters)) or "none"
            raise UnknownProvider(
                f"Unknown provider '{provider_id}'.", hint=f"Available providers: {known}."
            ) from None

    def all(self) -> list[ProviderAdapter]:
        return [self._adapters[k] for k in sorted(self._adapters)]
