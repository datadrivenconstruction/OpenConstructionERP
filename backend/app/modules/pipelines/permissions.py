"""Pipeline Builder permission definitions."""

from app.core.permissions import Role, permission_registry


def register_pipelines_permissions() -> None:
    """Register permissions for the pipelines module."""
    permission_registry.register_module_permissions(
        "pipelines",
        {
            "pipelines.read": Role.VIEWER,
            "pipelines.write": Role.EDITOR,
            "pipelines.run": Role.EDITOR,
        },
    )
