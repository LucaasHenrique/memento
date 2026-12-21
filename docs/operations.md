# VM operations

## Private PostgreSQL deployment

Compose runs PostgreSQL with pgvector on an internal network, stores its data in
the `agent-memory-postgres` volume, and serves MCP on `127.0.0.1:8000`.
Use Docker Engine 28 or newer. From the project directory, create the two
password files once, using OpenSSL. Keep their parent directory private.
The local Compose bind mounts preserve file permissions, so both container
users need read access to their assigned files.

```sh
install -d -m 0700 data/secrets
(
    umask 077
    set -eC
    openssl rand -hex 32 > data/secrets/postgres-admin
    openssl rand -hex 32 > data/secrets/postgres-app
)
chmod 0444 data/secrets/postgres-admin data/secrets/postgres-app
```

Retain these files when reusing the database volume. PostgreSQL initializes
the roles and their passwords only on the first startup of a new volume.
[Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/)

For device approvals and direct MCP connections, use the
[Headscale deployment](headscale.md). Use the [authenticated HTTPS overlay](authentication.md)
for per-project access control.
The commands on this page use the private baseline configuration.

For a fresh deployment, start the stack and check the MCP port.

```sh
docker compose config
docker compose up -d --build --wait
docker compose port memento 8000
docker compose exec -T memento id
```

Expect loopback and UID 10001. Compose waits for the application's health check
and the PostgreSQL health check. Run the smoke test from the VM, note the slug,
recreate the application container, and verify that the checkpoint persists.
Repeat the read after a PostgreSQL restart.

```sh
uv run --locked python scripts/smoke_test.py --url http://127.0.0.1:8000/mcp
docker compose up -d --force-recreate --wait memento
docker compose restart postgres
docker compose up -d --wait memento
uv run --locked python scripts/smoke_test.py --url http://127.0.0.1:8000/mcp --verify-project SMOKE_SLUG
```

With the SSH tunnel closed, verify that the laptop cannot reach port 8000
directly on the VM's network address. PostgreSQL has no host port mapping.

## Upgrade an existing Memento deployment

Use the same Compose project name as the existing deployment. When moving to
a checkout with a different directory name, set `COMPOSE_PROJECT_NAME` to the
original project name before running Compose. Stop the old containers while
retaining their named volumes, then start the renamed service.

```sh
docker compose down --remove-orphans
docker compose up -d --build --wait
```

Use the same Compose files you already use for SQLite or authenticated HTTPS.
For Headscale, run the [Compose startup command](headscale.md#enroll-the-hub-and-start-memento)
from the updated checkout.
The MCP URL and project slugs stay the same. Memento retains the PostgreSQL
database, role, schema, and Compose volume names so it can open existing data.
Environment settings use the `MEMENTO_` prefix. Values under the former
`AGENT_MEMORY_` prefix remain valid when the corresponding new setting is absent.

## Migrate an existing Compose SQLite volume

Use the same Compose project name used by the SQLite deployment. Stop its
application before taking the snapshot and leave it stopped while migrating.
The legacy file still mounts `agent-memory-data` at `/data`.

```sh
docker compose -f compose.sqlite.yaml stop memento
docker compose -f compose.sqlite.yaml run --rm --no-deps --build -T memento \
    python /app/scripts/backup.py /data/memory.db /data/before-postgres.db
(
    umask 077
    set -C
    docker compose -f compose.sqlite.yaml run --rm --no-deps -T memento \
        cat /data/before-postgres.db > ./sqlite-cutover.db
)
```

Create the password files as above and start only PostgreSQL. Import into the
empty database before starting the application. The import prints record
counts and preserves IDs and relationships.

```sh
docker compose up -d --wait postgres
docker compose run --rm --no-deps --build -T memento \
    python -m memento.migrate - < ./sqlite-cutover.db
docker compose up -d --wait memento
```

Compare the counts, record IDs, and latest checkpoints with the snapshot.
Keep the SQLite volume and snapshot until the PostgreSQL data and backup are
verified. To roll back before any new writes, stop the PostgreSQL-backed
application with `docker compose stop memento` and start the legacy
stack with `docker compose -f compose.sqlite.yaml up -d --build`. Reconcile
later PostgreSQL writes before switching back to SQLite.

## SQLite backup and restore

The script uses SQLite's backup API and checks the integrity of the copy.
It can run while the service is active, including when the WAL has pending
changes. Choose a new destination file under an existing directory and keep
backup permissions restricted.
[Python SQLite backup API](https://docs.python.org/3.12/library/sqlite3.html#sqlite3.Connection.backup)

For a local installation, write the backup to a new file.

```sh
uv run --locked python scripts/backup.py data/memory.db data/snapshot.db
```

To restore locally, stop the process that uses the database, create a verified
staging copy, and move the previous files into a recovery directory. Run the
following in a POSIX shell from the project root.

```sh
(
    set -eu
    umask 077
    old_dir=$(mktemp -d data/before-restore.XXXXXX)
    uv run --locked python scripts/backup.py data/snapshot.db "$old_dir/staged.db"
    for name in memory.db memory.db-wal memory.db-shm; do
        if [ -e "data/$name" ]; then mv "data/$name" "$old_dir/$name"; fi
    done
    mv "$old_dir/staged.db" data/memory.db
)
```

To back up a legacy SQLite container and export the copy to the VM, choose unused
filenames inside and outside the volume.

```sh
docker compose -f compose.sqlite.yaml exec -T memento \
    python /app/scripts/backup.py /data/memory.db /data/snapshot.db
(
    umask 077
    set -C
    docker compose -f compose.sqlite.yaml exec -T memento cat /data/snapshot.db > ./snapshot.db
)
```

To restore under Compose, stop the service until you have confirmed the
replacement. The restore validates a staged copy and moves the old database
and its sidecar files into a private directory on the volume.

```sh
docker compose -f compose.sqlite.yaml stop memento
docker compose -f compose.sqlite.yaml run --rm --no-deps -T memento sh -ceu '
    umask 077
    old_dir=$(mktemp -d /data/before-restore.XXXXXX)
    cat > "$old_dir/input.db"
    python /app/scripts/backup.py "$old_dir/input.db" "$old_dir/staged.db"
    for name in memory.db memory.db-wal memory.db-shm; do
        if [ -e "/data/$name" ]; then mv "/data/$name" "$old_dir/$name"; fi
    done
    mv "$old_dir/staged.db" /data/memory.db
' < ./snapshot.db
```

After replacement, start the local process or run `docker compose -f compose.sqlite.yaml start memento`.
Check the expected context before writing new data. If replacement fails, keep
the service stopped and check `/data` and the `before-restore.*` directory for
the original files.

## PostgreSQL backup and restore

On the VM, use a new snapshot filename and export the database from the
PostgreSQL container. The backup contains application records and embeddings.

```sh
(
    umask 077
    set -C
    docker compose exec -T postgres pg_dump -U postgres -Fc agent_memory > ./postgres-snapshot.dump
)
```

Restore into a separate empty database on the same instance. This keeps the
application role available to own the restored schema. Configure its schema
search path for the restored database.

```sh
docker compose exec -T postgres createdb -U postgres --template=template0 agent_memory_restore
docker compose exec -T postgres pg_restore -U postgres --exit-on-error --single-transaction \
    -d agent_memory_restore < ./postgres-snapshot.dump
docker compose exec -T postgres psql -U postgres -d postgres -v ON_ERROR_STOP=1 \
    -c 'ALTER ROLE agent_memory IN DATABASE agent_memory_restore SET search_path TO agent_memory, public'
```

Compare the rows and checkpoint IDs against the original. When ready to switch,
stop writes to the live service and account for records added after the dump.
Keep the original database and set `MEMENTO_POSTGRES_DSN` in the Compose
`.env` file to `"host=postgres dbname=agent_memory_restore user=agent_memory"`.
Then run `docker compose up -d memento` and verify access over MCP.
