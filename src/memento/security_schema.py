SECURITY_MIGRATION = (
    """
    CREATE TABLE project_permissions (
        project_id BIGINT NOT NULL REFERENCES projects(id),
        principal TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('reader', 'writer', 'admin')),
        PRIMARY KEY (project_id, principal)
    )
    """,
    "CREATE INDEX project_permissions_principal ON project_permissions (principal, project_id)",
    """
    CREATE TABLE access_audit (
        id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        project_id BIGINT REFERENCES projects(id),
        actor TEXT NOT NULL,
        target TEXT,
        operation TEXT NOT NULL,
        decision TEXT NOT NULL CHECK (decision IN ('allowed', 'denied', 'changed')),
        created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
    )
    """,
    "CREATE INDEX access_audit_project_id ON access_audit (project_id, id)",
    """
    CREATE TABLE memory_retention (
        project_id BIGINT PRIMARY KEY REFERENCES projects(id),
        days INTEGER NOT NULL CHECK (days BETWEEN 1 AND 3650)
    )
    """,
)
