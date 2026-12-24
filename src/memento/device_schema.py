DEVICE_MIGRATION = (
    """
    CREATE TABLE device_clients (
        id TEXT PRIMARY KEY,
        metadata JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE device_invites (
        id TEXT PRIMARY KEY,
        digest TEXT NOT NULL UNIQUE,
        issuer TEXT NOT NULL,
        grants JSONB NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        used_at TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE device_login_requests (
        digest TEXT PRIMARY KEY,
        client_id TEXT NOT NULL REFERENCES device_clients(id) ON DELETE CASCADE,
        issuer TEXT NOT NULL,
        params JSONB NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL
    )
    """,
    """
    CREATE TABLE device_installations (
        id TEXT PRIMARY KEY,
        client_id TEXT NOT NULL REFERENCES device_clients(id),
        issuer TEXT NOT NULL,
        name TEXT NOT NULL,
        principal TEXT NOT NULL UNIQUE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        revoked_at TIMESTAMPTZ
    )
    """,
    "CREATE INDEX device_installations_client ON device_installations (client_id)",
    """
    CREATE TABLE device_credentials (
        digest TEXT PRIMARY KEY,
        installation_id TEXT NOT NULL REFERENCES device_installations(id),
        kind TEXT NOT NULL CHECK (kind IN ('code', 'access', 'refresh')),
        metadata JSONB NOT NULL DEFAULT '{}',
        expires_at TIMESTAMPTZ NOT NULL,
        used_at TIMESTAMPTZ
    )
    """,
    "CREATE INDEX device_credentials_expiration ON device_credentials (expires_at)",
    """
    CREATE TABLE device_admin_sessions (
        digest TEXT PRIMARY KEY,
        issuer TEXT NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL
    )
    """,
)


DEVICE_PROJECT_SCOPE_MIGRATION = (
    """
    ALTER TABLE device_invites ADD COLUMN all_projects_role TEXT
        CHECK (all_projects_role IN ('reader', 'writer', 'admin')),
        ADD CHECK (all_projects_role IS NULL OR grants = '{}'::jsonb)
    """,
    """
    ALTER TABLE device_installations ADD COLUMN all_projects_role TEXT
        CHECK (all_projects_role IN ('reader', 'writer', 'admin'))
    """,
)
