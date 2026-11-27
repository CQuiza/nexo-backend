"""Catálogo de permisos y roles de sistema.

Los permisos son globales (no dependen del tenant). Los roles de sistema son
plantillas inmutables que cada tenant recibe al aprovisionarse.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PermissionDefinition:
    key: str
    name: str
    description: str = ""

    @property
    def resource(self) -> str:
        return self.key.split(":", 1)[0]

    @property
    def action(self) -> str:
        return self.key.split(":", 1)[1]


@dataclass(frozen=True)
class SystemRoleDefinition:
    key: str
    name: str
    description: str
    permissions: frozenset[str]


DEPENDENCY_READ = "dependency:read"
DEPENDENCY_MANAGE = "dependency:manage"
ROLE_READ = "role:read"
ROLE_MANAGE = "role:manage"
MEMBER_READ = "member:read"
MEMBER_MANAGE = "member:manage"
DATASET_READ = "dataset:read"
DATASET_WRITE = "dataset:write"
DATASET_APPROVE = "dataset:approve"
RECORD_READ = "record:read"
RECORD_WRITE = "record:write"
ACL_READ = "acl:read"
ACL_MANAGE = "acl:manage"
AUDIT_READ = "audit:read"
TENANT_READ = "tenant:read"
TENANT_MANAGE = "tenant:manage"
CONNECTOR_READ = "connector:read"
CONNECTOR_MANAGE = "connector:manage"
GOVERNANCE_READ = "governance:read"
GOVERNANCE_SUBMIT = "governance:submit"
GOVERNANCE_APPROVE = "governance:approve"
ANALYTICS_READ = "analytics:read"
ANALYTICS_WRITE = "analytics:write"
ANALYTICS_PUBLISH = "analytics:publish"
ANALYTICS_EXPORT = "analytics:export"

PERMISSIONS: tuple[PermissionDefinition, ...] = (
    PermissionDefinition(DEPENDENCY_READ, "Ver dependencias", "Consultar el árbol organizacional."),
    PermissionDefinition(
        DEPENDENCY_MANAGE, "Administrar dependencias", "Crear, editar y eliminar dependencias."
    ),
    PermissionDefinition(ROLE_READ, "Ver roles", "Consultar roles y su matriz de permisos."),
    PermissionDefinition(ROLE_MANAGE, "Administrar roles", "Crear roles y editar permisos."),
    PermissionDefinition(MEMBER_READ, "Ver miembros", "Consultar miembros y sus roles."),
    PermissionDefinition(MEMBER_MANAGE, "Administrar miembros", "Asignar roles y dependencias."),
    PermissionDefinition(DATASET_READ, "Ver datasets", "Consultar datasets y sus metadatos."),
    PermissionDefinition(DATASET_WRITE, "Editar datasets", "Crear y modificar datasets."),
    PermissionDefinition(DATASET_APPROVE, "Aprobar datasets", "Aprobar changesets de datasets."),
    PermissionDefinition(RECORD_READ, "Ver registros", "Consultar registros de un dataset."),
    PermissionDefinition(RECORD_WRITE, "Editar registros", "Crear y modificar registros."),
    PermissionDefinition(ACL_READ, "Ver ACL", "Consultar permisos por dataset."),
    PermissionDefinition(ACL_MANAGE, "Administrar ACL", "Cambiar permisos por dataset."),
    PermissionDefinition(AUDIT_READ, "Ver auditoría", "Consultar eventos de auditoría."),
    PermissionDefinition(TENANT_READ, "Ver configuración", "Consultar configuración del tenant."),
    PermissionDefinition(
        TENANT_MANAGE, "Administrar configuración", "Cambiar configuración del tenant."
    ),
    PermissionDefinition(
        CONNECTOR_READ, "Ver conectores", "Consultar conectores y sus ejecuciones."
    ),
    PermissionDefinition(
        CONNECTOR_MANAGE, "Administrar conectores", "Crear, probar y ejecutar conectores."
    ),
    PermissionDefinition(
        GOVERNANCE_READ, "Ver gobernanza", "Consultar changesets, diff y comentarios."
    ),
    PermissionDefinition(
        GOVERNANCE_SUBMIT, "Enviar a revisión", "Enviar changesets propios a revisión."
    ),
    PermissionDefinition(
        GOVERNANCE_APPROVE, "Aprobar y publicar", "Aprobar, rechazar y publicar changesets."
    ),
    PermissionDefinition(ANALYTICS_READ, "Ver tableros", "Consultar tableros y sus widgets."),
    PermissionDefinition(
        ANALYTICS_WRITE, "Editar tableros", "Crear y modificar tableros y widgets."
    ),
    PermissionDefinition(
        ANALYTICS_PUBLISH, "Publicar tableros", "Publicar o archivar tableros analíticos."
    ),
    PermissionDefinition(ANALYTICS_EXPORT, "Exportar tableros", "Generar CSV y PDF de tableros."),
)

PERMISSION_KEYS: frozenset[str] = frozenset(item.key for item in PERMISSIONS)

SYSTEM_ROLES: dict[str, SystemRoleDefinition] = {
    "org_admin": SystemRoleDefinition(
        key="org_admin",
        name="Administrador de organización",
        description="Control total del tenant, sus roles y sus datos.",
        permissions=PERMISSION_KEYS,
    ),
    "reviewer": SystemRoleDefinition(
        key="reviewer",
        name="Revisor",
        description="Revisa y aprueba cambios, sin editar el contenido.",
        permissions=frozenset(
            {
                DEPENDENCY_READ,
                ROLE_READ,
                MEMBER_READ,
                ACL_READ,
                DATASET_READ,
                DATASET_APPROVE,
                RECORD_READ,
                AUDIT_READ,
                GOVERNANCE_READ,
                GOVERNANCE_APPROVE,
                ANALYTICS_READ,
                ANALYTICS_PUBLISH,
                ANALYTICS_EXPORT,
            }
        ),
    ),
    "editor": SystemRoleDefinition(
        key="editor",
        name="Editor",
        description="Crea y modifica datos dentro de su ámbito.",
        permissions=frozenset(
            {
                DEPENDENCY_READ,
                ROLE_READ,
                MEMBER_READ,
                ACL_READ,
                DATASET_READ,
                DATASET_WRITE,
                RECORD_READ,
                RECORD_WRITE,
                GOVERNANCE_READ,
                GOVERNANCE_SUBMIT,
                ANALYTICS_READ,
                ANALYTICS_WRITE,
                ANALYTICS_EXPORT,
            }
        ),
    ),
    "viewer": SystemRoleDefinition(
        key="viewer",
        name="Consulta",
        description="Lectura de datasets y registros publicados.",
        permissions=frozenset(
            {DEPENDENCY_READ, DATASET_READ, RECORD_READ, ANALYTICS_READ, ANALYTICS_EXPORT}
        ),
    ),
}

SYSTEM_ROLE_KEYS: frozenset[str] = frozenset(SYSTEM_ROLES)

# Acciones de dataset que se pueden delegar con una fila de ACL.
DATASET_ACL_FLAGS: dict[str, str] = {
    DATASET_READ: "can_read",
    DATASET_WRITE: "can_write",
    DATASET_APPROVE: "can_approve",
}
