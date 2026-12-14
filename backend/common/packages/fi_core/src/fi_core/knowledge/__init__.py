"""Knowledge Library access: the only way science code reads crop knowledge.

See ``resolve.py`` for the merge rule and readiness levels.
"""
from fi_core.knowledge.resolve import (  # noqa: F401
    LEGACY_DEFAULT_ZONE,
    AmbiguousSeason,
    Library,
    ResolvedPack,
    default_library,
    resolve,
)
from fi_core.knowledge.schema import SCHEMA_VERSION, Pack, Status  # noqa: F401
from fi_core.knowledge.site import water_balance  # noqa: F401
from fi_core.knowledge.drought import classify as classify_drought, drought_indicators  # noqa: F401
