"""Seed the default workspace in a development database."""

from backend.app.db import make_session_factory_from_settings
from backend.app.settings import get_settings
from backend.services.workspace_provisioning import (
    DEFAULT_AGENT_PAGE_SLUG as DEFAULT_AGENT_PAGE_SLUG,
)
from backend.services.workspace_provisioning import (
    DEFAULT_AGENT_PAGE_TITLE as DEFAULT_AGENT_PAGE_TITLE,
)
from backend.services.workspace_provisioning import (
    DEFAULT_WORKSPACE_SLUG as DEFAULT_WORKSPACE_SLUG,
)
from backend.services.workspace_provisioning import (
    DEFAULT_WORKSPACE_TITLE,
)
from backend.services.workspace_provisioning import (
    seed_default_workspace as seed_default_workspace,
)


def main() -> None:
    settings = get_settings()
    session_factory = make_session_factory_from_settings(settings)
    with session_factory.begin() as session:
        workspace = seed_default_workspace(
            session,
            slug=DEFAULT_WORKSPACE_SLUG,
            title=DEFAULT_WORKSPACE_TITLE,
        )
        print(f"seeded workspace {workspace.slug}")


if __name__ == "__main__":
    main()
