"""Adapter registry for manual selection and automatic layout detection."""

from __future__ import annotations

from practicevision.adapters.amcat_practice import AMCATPracticeAdapter
from practicevision.adapters.base import AdapterMatch, BaseAdapter
from practicevision.adapters.cocubes_practice import CoCubesPracticeAdapter
from practicevision.adapters.generic_practice import GenericPracticeAdapter
from practicevision.adapters.hitbullseye_practice import HitbullseyePracticeAdapter
from practicevision.core.exceptions import AdapterError


class AdapterRegistry:
    """Registry managing practice assessment adapters with safe generic fallback."""

    def __init__(self, adapters: list[BaseAdapter] | None = None) -> None:
        default_adapters: list[BaseAdapter] = adapters or [
            HitbullseyePracticeAdapter(),
            AMCATPracticeAdapter(),
            CoCubesPracticeAdapter(),
            GenericPracticeAdapter(),
        ]
        self._adapters: dict[str, BaseAdapter] = {a.name: a for a in default_adapters}

    def list_adapters(self) -> list[BaseAdapter]:
        """Return all registered adapters."""
        return list(self._adapters.values())

    def get(self, name: str) -> BaseAdapter:
        """Retrieve an adapter by name or raise AdapterError."""
        if name not in self._adapters:
            raise AdapterError(
                f"Unknown practice adapter '{name}'.",
                details={"available": list(self._adapters.keys())},
            )
        return self._adapters[name]

    def detect_best(
        self,
        *,
        image_width: int,
        image_height: int,
        sample_text: str = "",
        preferred_name: str = "auto",
    ) -> tuple[BaseAdapter, AdapterMatch]:
        """Select a user-specified adapter or auto-detect the best layout match."""
        if preferred_name != "auto":
            adapter = self.get(preferred_name)
            match = adapter.identify_layout(
                image_width=image_width,
                image_height=image_height,
                sample_text=sample_text,
            )
            return adapter, match

        best_adapter: BaseAdapter = self._adapters["generic_practice"]
        best_match: AdapterMatch = best_adapter.identify_layout(
            image_width=image_width,
            image_height=image_height,
            sample_text=sample_text,
        )

        for adapter in self._adapters.values():
            if adapter.name == "generic_practice":
                continue
            match = adapter.identify_layout(
                image_width=image_width,
                image_height=image_height,
                sample_text=sample_text,
            )
            if match.confidence > best_match.confidence:
                best_adapter = adapter
                best_match = match

        return best_adapter, best_match
