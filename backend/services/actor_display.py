"""Actor label resolution for callers at the API boundary."""

from backend.repositories.actor_display import (
    DeferredIdentityLabels as DeferredIdentityLabels,
)
from backend.repositories.actor_display import (
    resolve_actor_display_names as resolve_actor_display_names,
)
