"""Assessment layout adapters and registry."""

from practicevision.adapters.amcat_practice import AMCATPracticeAdapter
from practicevision.adapters.base import (
    AdapterConfidenceReport,
    AdapterMatch,
    BaseAdapter,
    LayoutTemplate,
    OCRConfig,
    RegionOfInterest,
)
from practicevision.adapters.cocubes_practice import CoCubesPracticeAdapter
from practicevision.adapters.generic_practice import GenericPracticeAdapter
from practicevision.adapters.hitbullseye_practice import HitbullseyePracticeAdapter
from practicevision.adapters.registry import AdapterRegistry

__all__ = [
    "AMCATPracticeAdapter",
    "AdapterConfidenceReport",
    "AdapterMatch",
    "AdapterRegistry",
    "BaseAdapter",
    "CoCubesPracticeAdapter",
    "GenericPracticeAdapter",
    "HitbullseyePracticeAdapter",
    "LayoutTemplate",
    "OCRConfig",
    "RegionOfInterest",
]
