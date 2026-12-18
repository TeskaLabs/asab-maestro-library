#!/usr/bin/env python3
"""
ASAB Maestro migration sherpa.

A one-shot container that applies data migrations to the ASAB Maestro ZooKeeper
state and, when a migration asks for it, schedules the cluster up. It is a plain
script with kazoo, not an ASAB application.

The container is declared in the asab-remote-control descriptor, so it runs on
every node on every compose up. A migration therefore has to survive being run
repeatedly and on several nodes at the same time. It does, because there is no
"applied" flag: a migration recognises that its work is done from the data
itself, and everything it changes goes into one ZooKeeper transaction.

Flow
----
1. Connect to ZooKeeper (with a bounded retry).
2. Run the migrations from ``migrations.MIGRATIONS`` in that order and stop on
   the first one that fails or reports a conflict.
3. When a migration that requires it reported APPLIED, wait
   ``SHERPA_UP_DELAY_SECONDS`` and post ``ClusterSequentialUpProcedure`` to the
   local Remote Control.
4. Exit. The sherpa keeps no state between runs.

Configuration is read from environment variables only; there are no arguments,
because the container is started automatically. See ``README.md``.

Exit codes
----------
0   migrations applied, nothing to do, or the up was scheduled
10  ZooKeeper is not reachable
20  a migration failed or reported a conflict; nothing was changed by it
30  the up could not be scheduled
"""

import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request

import kazoo.client
import kazoo.exceptions


L = logging.getLogger("migration_sherpa")

# The procedure that applies the Site configuration on all nodes, one node after another.
CLUSTER_UP_PROCEDURE = "ClusterSequentialUpProcedure"

# What a migration reports about its run.
APPLIED = "applied"
ALREADY_DONE = "already done"

EXIT_OK = 0
EXIT_ZOOKEEPER_UNAVAILABLE = 10
EXIT_MIGRATION_FAILED = 20
EXIT_UP_NOT_SCHEDULED = 30


class MigrationConflict(RuntimeError):
	"""
	The stored state does not match what the migration expects.

	The migration refuses to guess. A human reconciles the two sources and the
	sherpa is run again.
	"""


def connect_zookeeper(servers):
	"""Connect with a bounded retry, because ZooKeeper and the network may start later."""
	delay_seconds = 2
	for attempt in range(1, 7):
		client = kazoo.client.KazooClient(hosts=servers, timeout=10)
		connect_errors = (kazoo.exceptions.KazooException, OSError, client.handler.timeout_exception)
		try:
			client.start(timeout=10)
			L.info("Connected to ZooKeeper %s", servers)
			return client
		except connect_errors as e:
			L.warning("ZooKeeper %s is not reachable (attempt %s/6): %s", servers, attempt, e)
			try:
				client.stop()
				client.close()
			except Exception:
				pass
			if attempt < 6:
				L.info("Retrying in %s seconds", delay_seconds)
				time.sleep(delay_seconds)
				delay_seconds = min(delay_seconds * 2, 30)

	L.error("ZooKeeper %s is not reachable. Exiting.", servers)
	return None


def schedule_up(reason, remote_control_url, up_delay_seconds):
	"""
	Ask Remote Control to apply the Site configuration on all nodes.

	The procedure is queued, so it runs after whatever procedure is running now.
	The delay gives the changed library and model time to reach every service.
	"""
	if not remote_control_url:
		L.warning("REMOTE_CONTROL_URL is not set, so the cluster up cannot be scheduled.")
		return EXIT_UP_NOT_SCHEDULED

	if up_delay_seconds > 0:
		L.info(
			"Waiting %s seconds before scheduling the cluster up, so that the changed library and model reach every service.",
			up_delay_seconds,
		)
		time.sleep(up_delay_seconds)

	url = remote_control_url.rstrip("/") + "/procedures/" + CLUSTER_UP_PROCEDURE
	request = urllib.request.Request(
		url,
		data=json.dumps({"reason": reason}).encode("utf-8"),
		method="POST",
		headers={"Content-Type": "application/json"},
	)
	L.info("Scheduling the cluster up: POST %s", url)

	try:
		with urllib.request.urlopen(request, timeout=60) as response:
			status = response.status
			body = response.read().decode("utf-8", "replace")
	except urllib.error.HTTPError as e:
		body = e.read().decode("utf-8", "replace")
		L.error("Remote Control rejected the cluster up with HTTP %s: %s", e.code, body)
		return EXIT_UP_NOT_SCHEDULED
	except (urllib.error.URLError, OSError) as e:
		L.error("Remote Control at %s is not reachable: %s", url, e)
		return EXIT_UP_NOT_SCHEDULED

	if status not in (200, 202):
		L.error("Remote Control answered HTTP %s: %s", status, body)
		return EXIT_UP_NOT_SCHEDULED

	L.info("Cluster up scheduled: %s", body.strip())
	return EXIT_OK


def main():
	"""
	Run the migrations, then request the cluster up when a migration asked for it.

	Settings come from the environment:

	* ``ZOOKEEPER_SERVERS`` - ZooKeeper connection string, default 127.0.0.1:2181
	* ``REMOTE_CONTROL_URL`` - base URL of the Remote Control API, for example
	  http://10.0.0.1:8891; required when a migration requires a cluster up
	* ``SHERPA_UP_DELAY_SECONDS`` - wait before the up, default 60
	"""
	# The import is inside main() because the migrations import this module back for its helpers.
	from migrations import MIGRATIONS

	logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)

	remote_control_url = os.getenv("REMOTE_CONTROL_URL")
	up_delay_seconds = int(os.getenv("SHERPA_UP_DELAY_SECONDS", "60"))

	zk = connect_zookeeper(os.getenv("ZOOKEEPER_SERVERS", "127.0.0.1:2181"))
	if zk is None:
		return EXIT_ZOOKEEPER_UNAVAILABLE

	try:
		up_required = []

		for migration in MIGRATIONS:
			L.info("Running migration %s: %s", migration.ID, migration.DESCRIPTION)
			try:
				outcome = migration.run(zk)
			except MigrationConflict as e:
				L.error("Migration %s cannot continue: %s", migration.ID, e)
				L.error("No further migration was run. Fix the stored state and run the sherpa again.")
				return EXIT_MIGRATION_FAILED
			except Exception:
				L.exception("Migration %s failed. No further migration was run.", migration.ID)
				return EXIT_MIGRATION_FAILED

			if outcome not in (APPLIED, ALREADY_DONE):
				L.error("Migration %s returned %r; it must return APPLIED or ALREADY_DONE.", migration.ID, outcome)
				return EXIT_MIGRATION_FAILED

			L.info("Migration %s finished: %s", migration.ID, outcome)
			if outcome == APPLIED and migration.REQUIRES_UP:
				up_required.append(migration.ID)

		if len(up_required) == 0:
			L.info("No migration requires a cluster up.")
			return EXIT_OK

		reason = "ASAB Maestro migration applied: {}".format(", ".join(up_required))
		return schedule_up(reason, remote_control_url, up_delay_seconds)

	except (kazoo.exceptions.KazooException, zk.handler.timeout_exception) as e:
		L.error("The ZooKeeper connection failed while the sherpa was running: %s", e)
		return EXIT_ZOOKEEPER_UNAVAILABLE
	except Exception:
		L.exception("The sherpa failed with an unexpected error.")
		return EXIT_MIGRATION_FAILED
	finally:
		zk.stop()
		zk.close()


if __name__ == "__main__":
	# The migrations import this file as "migration_sherpa". When it runs as a script, the module is
	# "__main__"; registering it under its own name makes both names point to the same classes, which
	# the `except MigrationConflict` in main() relies on.
	sys.modules.setdefault("migration_sherpa", sys.modules[__name__])
	sys.exit(main())
