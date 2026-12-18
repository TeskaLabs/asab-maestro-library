# ASAB Maestro migration sherpa

A one-shot container that applies data migrations to the ASAB Maestro ZooKeeper
state. It starts, runs the migrations in `migrations/`, schedules the cluster `up`
when a migration asks for it, and exits.

The container is declared as a sherpa of the `asab-remote-control` service in
`Site/ASAB Maestro/Descriptors/asab-remote-control.yaml`, so it runs on every node
on every compose up. A migration therefore has to survive repeated and concurrent
runs.

## Adding a migration

1. Create a module in `migrations/`. Prefix the file name with a number, so the
   files read in the order they migrate.
2. Define `ID`, `DESCRIPTION`, `REQUIRES_UP` and `run(zk)`:

```python
import kazoo.exceptions

from migration_sherpa import ALREADY_DONE, APPLIED

ID = "002-drop-obsolete-model-part"
DESCRIPTION = "Remove the obsolete Site model part model-something.yaml."
REQUIRES_UP = True


def run(zk):
	path = "/library/Site/model-something.yaml"
	if zk.exists(path) is None:
		return ALREADY_DONE

	request = zk.transaction()
	request.delete(path)
	results = request.commit()
	for index, result in enumerate(results):
		if isinstance(result, (kazoo.exceptions.RolledBackError, kazoo.exceptions.RuntimeInconsistency)):
			continue
		if isinstance(result, kazoo.exceptions.NoNodeError):
			return ALREADY_DONE
		if isinstance(result, BaseException):
			raise result

	return APPLIED
```

3. Add the module to the end of `MIGRATIONS` in `migrations/__init__.py`. That
   tuple is the order the migrations run in; there is no discovery.

### What a migration gets

`zk` is a connected `KazooClient`. Use `zk.get`, `zk.exists`, and `zk.transaction()`
for reads and atomic changes. Import `APPLIED`, `ALREADY_DONE`, and
`MigrationConflict` from `migration_sherpa` when the runner should handle the outcome.

### Rules

* **Everything in one transaction.** All ZooKeeper changes of one migration belong
  in one `zk.transaction().commit()`. A half-applied migration leaves two sources
  of truth.
* **Idempotency.** There is no "applied" flag. The migration recognises that its
  work is done from the data itself and returns `ALREADY_DONE`. A deleted source
  node is the signal: return `ALREADY_DONE` when your transaction semantics say
  another node won the race.
* **Conflicts stop the sherpa.** When the stored state does not match the
  assumption of the migration, raise `MigrationConflict`. The sherpa logs it and
  exits non-zero; the operator reconciles the state. Do not guess.
* **`REQUIRES_UP`** is set when running services must be restarted after the
  migration. The up is scheduled once, after all migrations finished.
* **Direct library writes are a policy exception.** The library (`/library/...`)
  is written only through asab-library, which has no API to join its write with
  another change in one transaction. A migration that has to move data into the
  library writes the znode directly, in the same transaction that deletes the
  source, and says so in a comment. This is a known deviation, not a pattern to
  copy for other data.

## Developing

Run the script by hand against a ZooKeeper that has the data you want to migrate.
The settings are environment variables; there are no arguments.

```bash
# Run for real, but do not schedule the cluster up (REMOTE_CONTROL_URL is unset)
ZOOKEEPER_SERVERS=127.0.0.1:2181 python3 migration_sherpa.py

# Run and schedule the up, with no waiting
ZOOKEEPER_SERVERS=127.0.0.1:2181 REMOTE_CONTROL_URL=http://127.0.0.1:8891 SHERPA_UP_DELAY_SECONDS=0 python3 migration_sherpa.py
```

The script logs every migration it starts and how it ended, so a second run shows
whether the migration is idempotent. Delete the nodes your migration touched and
run again to iterate on the first-run behaviour.

## The cluster up

When a migration with `REQUIRES_UP` reports `APPLIED`, the sherpa waits
`SHERPA_UP_DELAY_SECONDS` (default 60) so the changed library and model reach every
service, then posts `ClusterSequentialUpProcedure` to the local Remote Control
(`POST /procedures/ClusterSequentialUpProcedure`). The procedure is queued, so it
runs after any procedure that is already running. The sherpa keeps no ZooKeeper
state between runs.

## Exit codes

| Code | Meaning |
|------|---------|
| 0 | Migrations applied, nothing to do, or up scheduled |
| 10 | ZooKeeper is not reachable |
| 20 | A migration failed or reported a conflict; nothing was changed by it |
| 30 | The up could not be scheduled |

## Settings

| Variable | Default | Meaning |
|----------|---------|---------|
| `ZOOKEEPER_SERVERS` | `127.0.0.1:2181` | ZooKeeper connection string |
| `REMOTE_CONTROL_URL` | none | Base URL of the Remote Control API, e.g. `http://10.0.0.1:8891` |
| `SHERPA_UP_DELAY_SECONDS` | `60` | Delay before the up is scheduled |