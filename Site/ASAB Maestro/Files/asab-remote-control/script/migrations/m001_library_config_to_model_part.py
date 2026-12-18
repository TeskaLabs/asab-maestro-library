"""
Move the library configuration out of ASAB Config and into the Site model.

ASAB Library used to take its providers from the ASAB Config item
``/asab/config/Library/config.json``. The model is the only supported place for
configuration now, so the item has to become a model part at
``/library/Site/model-library.yaml``.

The migration moves the item content verbatim: the ``asab.config`` section keeps
the same keys, so the services read the same values from the model as they read
from ASAB Config before.

Both changes are one ZooKeeper transaction, and the transaction decides what
happened:

* The delete finds no ASAB Config item: another sherpa already migrated it.
  ZooKeeper rolls this transaction back, so the model part is not written twice,
  and the run is reported as already done.
* The create finds an existing model part while the ASAB Config item is still
  there: somebody else wrote the model part. The transaction is rolled back and
  the migration reports a conflict instead of overwriting the file.
"""

import json
import logging

import kazoo.exceptions
import yaml

from migration_sherpa import (
	ALREADY_DONE,
	APPLIED,
	MigrationConflict,
)


L = logging.getLogger(__name__)

ID = "001-library-config-to-model-part"
DESCRIPTION = (
	"Move the library configuration from the ASAB Config item /asab/config/Library/config.json "
	"into the Site model part /Site/model-library.yaml and delete the ASAB Config item."
)
REQUIRES_UP = True

SOURCE_PATH = "/asab/config/Library/config.json"
TARGET_PATH = "/library/Site/model-library.yaml"


def run(zk):
	try:
		raw = zk.get(SOURCE_PATH)[0]
	except kazoo.exceptions.NoNodeError:
		raw = None

	if raw is None:
		# Keep the log explicit about which of the two states the cluster is in.
		if zk.exists(TARGET_PATH) is not None:
			L.info("%s does not exist and %s exists. The migration is already done.", SOURCE_PATH, TARGET_PATH)
		else:
			L.info("%s does not exist and %s does not exist. There is nothing to migrate.", SOURCE_PATH, TARGET_PATH)
		return ALREADY_DONE

	try:
		config = json.loads(raw.decode("utf-8"))
	except (UnicodeDecodeError, json.JSONDecodeError) as e:
		raise MigrationConflict("{} does not contain valid JSON: {}".format(SOURCE_PATH, e))

	if not isinstance(config, dict):
		raise MigrationConflict(
			"{} contains JSON of type {}, an object is expected. The migration does not touch it.".format(
				SOURCE_PATH, type(config).__name__,
			)
		)

	if len(config) == 0:
		# Legacy clusters may still have an empty ASAB Config item with nothing to move into the model.
		L.info("%s is empty, so there is no configuration to migrate. Doing nothing.", SOURCE_PATH)
		return ALREADY_DONE

	body = render_model_part(config)

	# The target is deliberately not checked here. A check would race with the sherpa that is
	# ahead of this one; the transaction decides instead: a delete that finds no source means
	# another sherpa is done (return ALREADY_DONE), a create that finds an existing target means a real
	# conflict (MigrationConflict). Both roll the whole transaction back.
	#
	# POLICY EXCEPTION - direct write to the library.
	#
	# The library is written only through asab-library. asab-library has no API that joins its
	# write with the deletion of the ASAB Config item, and doing the two steps separately would
	# leave two sources of truth that no later run can tell apart. The migration therefore writes
	# the library znode directly and relies on this single ZooKeeper transaction for consistency.

	request = zk.transaction()
	request.delete(SOURCE_PATH)
	request.create(TARGET_PATH, body.encode("utf-8"))
	for index, result in enumerate(request.commit()):
		if isinstance(result, (kazoo.exceptions.RolledBackError, kazoo.exceptions.RuntimeInconsistency)):
			continue
		if index == 0 and isinstance(result, kazoo.exceptions.NoNodeError):
			L.info("%s is already gone; another sherpa migrated first.", SOURCE_PATH)
			return ALREADY_DONE
		if index == 1 and isinstance(result, kazoo.exceptions.NodeExistsError):
			raise MigrationConflict(
				"ZooKeeper node {} already exists and this migration does not overwrite it. "
				"Reconcile the two sources by hand, then run the sherpa again.".format(TARGET_PATH)
			)
		if isinstance(result, BaseException):
			kind = "delete" if index == 0 else "create"
			path = SOURCE_PATH if index == 0 else TARGET_PATH
			raise RuntimeError(
				"ZooKeeper transaction failed on {} {}: {}: {}".format(kind, path, type(result).__name__, result)
			)

	return APPLIED


def render_model_part(config):
	"""Render the model part and verify that it parses back to the same document."""
	document = {
		"define": {
			"type": "rc/model-part",
			"generated": "automatically",
		},
		"asab": {
			"config": config,
		},
	}

	header = (
		"# Library configuration moved from the ASAB Config item {}\n"
		"# into this model part by the ASAB Maestro migration sherpa.\n"
		"# The ASAB Config item no longer exists; change the values here.\n"
	).format(SOURCE_PATH)

	body = header + yaml.safe_dump(document, sort_keys=False, allow_unicode=True, explicit_start=True)

	# A model part that does not parse takes the whole model down, so verify before writing it.
	try:
		parsed = yaml.safe_load(body)
	except yaml.YAMLError as e:
		raise MigrationConflict("The rendered model part is not valid YAML: {}".format(e))

	if parsed != document:
		raise MigrationConflict(
			"The rendered model part does not parse back to the source configuration. The ASAB Config item was not touched."
		)

	return body
