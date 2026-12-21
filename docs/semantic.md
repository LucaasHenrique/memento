# PostgreSQL and semantic memory

The default Compose deployment uses PostgreSQL. The backend and SQLite importer
have been verified locally. The Oracle Cloud VM deployment served an MCP
checkpoint over SSH after a PostgreSQL restart and Memento container
recreation. A restore to a separate database preserved both smoke checkpoint
IDs, summaries, and next steps.
[Compose setup and migration](operations.md)

The PostgreSQL backend requires pgvector even for text-only search. The local
model is optional. For a native installation, install the PostgreSQL extra,
set `MEMENTO_POSTGRES_DSN` in the process environment, and run the server.
Use `MEMENTO_POSTGRES_PASSWORD_FILE` to supply the password from a file.

```sh
uv sync --locked --extra postgres
uv run --locked --extra postgres python -m memento
```

Use a dedicated database with pgvector installed in the `public` schema and
access restricted to the service. Startup records transactional schema migrations.
An administrator can install the extension in advance with
`CREATE EXTENSION vector WITH SCHEMA public`. Use a local connection or verified
TLS for a remote database. [pgvector](https://github.com/pgvector/pgvector)

## Native SQLite import and rollback

Pause writes, create a [SQLite backup](operations.md), and import it into an
empty PostgreSQL database.

```sh
uv run --locked --extra postgres python -m memento.migrate data/snapshot.db
```

Check the reported totals, latest checkpoints, record IDs, and project count
before switching the service to the new database. The importer accepts MVP
SQLite snapshots, preserves keys and relationships, and rolls back the entire
import on error. Keep the original SQLite database. To switch back, stop the
application server that uses PostgreSQL, unset the DSN, and restart it with the
original SQLite file. Unset `MEMENTO_POSTGRES_PASSWORD_FILE` as well if
you configured it. Reconcile any writes made to PostgreSQL after the switch
before returning to SQLite. Once you've verified the data, repeat the
[laptop → VM → laptop walkthrough](integration.md) with Codex.

Back up the PostgreSQL database with `pg_dump -Fc` and a client version
compatible with the server. Restore with `pg_restore --exit-on-error` into a new
database, verify the data, and then change the DSN. Preserve the previous
database during the switch.
[PostgreSQL backup documentation](https://www.postgresql.org/docs/current/backup.html)

## Optional local model

Multilingual E5 Small has an MIT license and generates 384-dimensional
embeddings. The following setup uses a pinned int8 ONNX conversion. The server
loads the model files from disk, uses one inference thread, and limits inputs
to 256 tokens. The two files total about 135 MB. Inference uses the query and
passage prefixes, masked mean pooling, and normalization.
[Original model](https://huggingface.co/intfloat/multilingual-e5-small) · [Pinned ONNX conversion](https://huggingface.co/Xenova/multilingual-e5-small/tree/761b726dd34fb83930e26aab4e9ac3899aa1fa78)

```sh
mkdir -p data/model
base=https://huggingface.co/Xenova/multilingual-e5-small/resolve/761b726dd34fb83930e26aab4e9ac3899aa1fa78
curl -fL "$base/tokenizer.json?download=true" -o data/model/tokenizer.json
curl -fL "$base/onnx/model_int8.onnx?download=true" -o data/model/model_int8.onnx
(
    cd data/model
    sha256sum -c <<'SHA'
0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39  tokenizer.json
4d24e2bc01a447951524466ef533e52944bf48509e6552810bcee1a2711cb02c  model_int8.onnx
SHA
)
uv sync --locked --extra postgres --extra semantic
export MEMENTO_MODEL_DIR=./data/model
uv run --locked --extra postgres --extra semantic python -m memento.reindex springbank
uv run --locked --extra postgres --extra semantic python -m memento
```

To enable the same model in Compose, download and verify both weights under
`data/model`, then include the override file. Compose mounts the two model files read-only.
The source files must be readable by the container user. The parent directory
can remain private. The build installs the semantic dependencies.

```sh
docker compose -f compose.yaml -f compose.semantic.yaml up -d --build
docker compose -f compose.yaml -f compose.semantic.yaml exec -T memento \
    python -m memento.reindex springbank
```

In `search_memory`, `mode: "hybrid"` combines the positions of results in the
text and vector rankings, filtered by project and category. It uses cosine
distance and exact vector search. The response reports the mode actually used,
respects the result limit, and has a 30,000-character JSON budget. If inference
fails, the memory remains searchable by text. The reindexer fills in missing
embeddings for the active revision and can be rerun with the same slug.

On PostgreSQL, `summarize_memories` returns excerpts from recent memories,
labels them as extractive, and preserves the source IDs. The original records
remain available for verification.

## Reproduce the evaluation

Use a dedicated PostgreSQL test database. The benchmark creates a temporary
schema, saves six documents, and measures top-1 and top-3 hits for six
Portuguese queries. Point `MEMENTO_TEST_POSTGRES_DSN` at the test database
and `MEMENTO_TEST_MODEL_DIR` at the verified model files.

```sh
uv run --locked --extra postgres --extra semantic pytest -q -s tests/test_postgres.py -k benchmark
```

### Local results

| Mode | Top-1 hits | Top-3 hits | Total time for six queries |
| --- | --- | --- | --- |
| Text | 2/6 | 2/6 | 43 ms |
| Hybrid | 6/6 | 6/6 | 215 ms |

Indexing six memories took 2.99 s, including model loading. The benchmark
process, including pytest and ONNX Runtime, reached about 629 MiB peak RSS.
The small Portuguese sample includes four paraphrases without a literal match.
Measure time and memory on the VM before enabling inference there.
