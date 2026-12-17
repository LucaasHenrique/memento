# VM operations

## Private deployment with Compose

The current Compose setup runs SQLite on a local data volume. Local PostgreSQL
tests ran the server directly. Adopting PostgreSQL as the primary database and
verifying operations on the VM are pending before Phase 7.
[PostgreSQL setup and migration](semantic.md)

On the VM, install Docker Engine 28 or newer and Docker Compose. Run these
commands from the project directory.

```sh
docker compose config
docker compose up -d --build
docker compose logs -f agent-memory
```

Check the user, data directory permissions, published port, and restart.

```sh
docker compose exec -T agent-memory id
docker compose exec -T agent-memory sh -c 'test -w /data'
docker compose port agent-memory 8000
docker compose restart agent-memory
```

Expect UID 10001 and address `127.0.0.1:8000`. Compose mounts the named volume
`agent-memory-data` at `/data`. Keep the volume when updating the image.
Existing volumes must be writable by UID and GID 10001.

Use a test volume to verify that data survives container replacement. Run the
smoke test on the host and note the slug it prints. Recreate the container and
read the data back using the same slug.

```sh
uv run --locked python scripts/smoke_test.py --url http://127.0.0.1:8000/mcp
docker compose up -d --force-recreate agent-memory
uv run --locked python scripts/smoke_test.py --url http://127.0.0.1:8000/mcp --verify-project SMOKE_SLUG
```

From the laptop, close the SSH tunnel and verify that a direct connection to
port 8000 on the VM's IP address fails. Use a separate Compose project name and
an alternative loopback port if another instance already uses port 8000.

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

To create a backup under Compose and export it to the VM host, choose unused
filenames inside and outside the volume.

```sh
docker compose exec -T agent-memory python /app/scripts/backup.py /data/memory.db /data/snapshot.db
(umask 077; set -C; docker compose exec -T agent-memory cat /data/snapshot.db > ./snapshot.db)
```

To restore under Compose, stop the service until you have confirmed the
replacement. The restore validates a staged copy and moves the old database
and its sidecar files into a private directory on the volume.

```sh
docker compose stop agent-memory
docker compose run --rm --no-deps -T agent-memory sh -ceu '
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

After replacement, start the local process or run `docker compose start agent-memory`.
Check the expected context before writing new data. If replacement fails, keep
the service stopped and check `/data` and the `before-restore.*` directory for
the original files.

## PostgreSQL backup and restore

Use `pg_dump` to make a PostgreSQL backup and test `pg_restore` in a separate
database before switching the VM to PostgreSQL. Keep the original SQLite
snapshot until you've verified counts, IDs, and checkpoints in PostgreSQL.
[Migration and rollback](semantic.md)
