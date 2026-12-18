"""
Integration tests for migration m001 against various ASAB Config / ZooKeeper states.

These exercises read paths through ``migration.run(zk)`` and the sherpa ``main()``,
not isolated helpers.
"""

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPT_DIR) not in sys.path:
	sys.path.insert(0, str(SCRIPT_DIR))

import migration_sherpa  # noqa: E402
from migrations import m001_library_config_to_model_part as m001  # noqa: E402
from test.mock_zookeeper import MockZooKeeper, SourceRemovedBeforeCommitMockZooKeeper  # noqa: E402


SOURCE = m001.SOURCE_PATH
TARGET = m001.TARGET_PATH

# Same content as /asab/config/Library/config.json in asab-remote-control model test fixtures.
LIBSREG_LIBRARY_CONFIG = {
	"library": {
		"providers": [
			"libsreg+https://libsreg.z6.web.core.windows.net,libsreg-secondary.z6.web.core.windows.net/asab-maestro-library#pull=10m",
			"libsreg+https://libsreg.z6.web.core.windows.net,libsreg-secondary.z6.web.core.windows.net/lmio-common-library#pull=10m",
			"libsreg+https://libsreg.z6.web.core.windows.net/teskalabs-versions-library",
		],
	},
}

# libsreg providers plus [library:git] cert_file for git+https with a custom CA.
LIBRARY_CONFIG_WITH_GIT_TRUSTED_CA = {
	"library": LIBSREG_LIBRARY_CONFIG["library"],
	"library:git": {
		"cert_file": "/opt/site/certs/trusted_ca.crt",
	},
}


def _source_bytes(config):
	return json.dumps(config, ensure_ascii=False).encode("utf-8")


def _library_zk_nodes(extra=None):
	"""
	ZooKeeper paths that exist on a bootstrapped cluster before migration.

	The library tree is present from bootstrap; only the model part file is missing.
	"""
	nodes = {
		"/library": b"",
		"/library/Site": b"",
	}
	if extra:
		nodes.update(extra)
	return nodes


EXPECTED_MODEL_LIBRARY_LIBSREG_YAML = (
	"# Library configuration moved from the ASAB Config item /asab/config/Library/config.json\n"
	"# into this model part by the ASAB Maestro migration sherpa.\n"
	"# The ASAB Config item no longer exists; change the values here.\n"
	"---\n"
	"define:\n"
	"  type: rc/model-part\n"
	"  generated: automatically\n"
	"asab:\n"
	"  config:\n"
	"    library:\n"
	"      providers:\n"
	"      - libsreg+https://libsreg.z6.web.core.windows.net,libsreg-secondary.z6.web.core.windows.net/asab-maestro-library#pull=10m\n"
	"      - libsreg+https://libsreg.z6.web.core.windows.net,libsreg-secondary.z6.web.core.windows.net/lmio-common-library#pull=10m\n"
	"      - libsreg+https://libsreg.z6.web.core.windows.net/teskalabs-versions-library\n"
)

EXPECTED_MODEL_LIBRARY_GIT_TRUSTED_CA_YAML = (
	"# Library configuration moved from the ASAB Config item /asab/config/Library/config.json\n"
	"# into this model part by the ASAB Maestro migration sherpa.\n"
	"# The ASAB Config item no longer exists; change the values here.\n"
	"---\n"
	"define:\n"
	"  type: rc/model-part\n"
	"  generated: automatically\n"
	"asab:\n"
	"  config:\n"
	"    library:\n"
	"      providers:\n"
	"      - libsreg+https://libsreg.z6.web.core.windows.net,libsreg-secondary.z6.web.core.windows.net/asab-maestro-library#pull=10m\n"
	"      - libsreg+https://libsreg.z6.web.core.windows.net,libsreg-secondary.z6.web.core.windows.net/lmio-common-library#pull=10m\n"
	"      - libsreg+https://libsreg.z6.web.core.windows.net/teskalabs-versions-library\n"
	"    library:git:\n"
	"      cert_file: /opt/site/certs/trusted_ca.crt\n"
)

class TestM001AsabConfigScenarios(unittest.TestCase):

	def _run(self, zk):
		return m001.run(zk)

	def _assert_source_gone_target_present(self, zk):
		self.assertIsNone(zk.exists(SOURCE))
		self.assertIsNotNone(zk.exists(TARGET))
		return zk.get(TARGET)[0].decode("utf-8")

	def _assert_migrated_model_part(self, body, expected_model_part_yaml):
		self.assertEqual(body, expected_model_part_yaml)

	def test_applied_migration_writes_model_library_reference_model_part(self):
		"""ZK must get the exact model-library.yaml rc/model-part the sherpa renders."""
		config = LIBSREG_LIBRARY_CONFIG
		zk = MockZooKeeper(_library_zk_nodes({SOURCE: _source_bytes(config)}))

		self.assertEqual(self._run(zk), migration_sherpa.APPLIED)

		self._assert_migrated_model_part(
			self._assert_source_gone_target_present(zk),
			EXPECTED_MODEL_LIBRARY_LIBSREG_YAML,
		)

	def test_migrates_libsreg_library_config_from_asab_config(self):
		config = LIBSREG_LIBRARY_CONFIG
		zk = MockZooKeeper(_library_zk_nodes({SOURCE: _source_bytes(config)}))

		outcome = self._run(zk)

		self.assertEqual(outcome, migration_sherpa.APPLIED)
		self._assert_migrated_model_part(
			self._assert_source_gone_target_present(zk),
			EXPECTED_MODEL_LIBRARY_LIBSREG_YAML,
		)
		self.assertEqual(self._run(zk), migration_sherpa.ALREADY_DONE)

	def test_migrates_library_git_trusted_ca_alongside_libsreg_providers(self):
		config = LIBRARY_CONFIG_WITH_GIT_TRUSTED_CA
		zk = MockZooKeeper(_library_zk_nodes({SOURCE: _source_bytes(config)}))

		outcome = self._run(zk)

		self.assertEqual(outcome, migration_sherpa.APPLIED)
		self._assert_migrated_model_part(
			self._assert_source_gone_target_present(zk),
			EXPECTED_MODEL_LIBRARY_GIT_TRUSTED_CA_YAML,
		)

	def test_already_migrated_source_missing_target_present(self):
		zk = MockZooKeeper(_library_zk_nodes({
			TARGET: EXPECTED_MODEL_LIBRARY_LIBSREG_YAML.encode("utf-8"),
		}))

		outcome = self._run(zk)

		self.assertEqual(outcome, migration_sherpa.ALREADY_DONE)
		self.assertIsNone(zk.exists(SOURCE))
		self.assertEqual(zk.get(TARGET)[0].decode("utf-8"), EXPECTED_MODEL_LIBRARY_LIBSREG_YAML)

	def test_never_had_library_asab_config_item(self):
		zk = MockZooKeeper()

		outcome = self._run(zk)

		self.assertEqual(outcome, migration_sherpa.ALREADY_DONE)
		self.assertIsNone(zk.exists(SOURCE))
		self.assertIsNone(zk.exists(TARGET))

	def test_empty_asab_config_object_leaves_zookeeper_unchanged(self):
		zk = MockZooKeeper(_library_zk_nodes({SOURCE: b"{}"}))

		outcome = self._run(zk)

		self.assertEqual(outcome, migration_sherpa.ALREADY_DONE)
		self.assertIsNotNone(zk.exists(SOURCE))
		self.assertIsNone(zk.exists(TARGET))

	def test_invalid_json_raises_conflict_and_keeps_source(self):
		zk = MockZooKeeper(_library_zk_nodes({SOURCE: b"not-json{"}))

		with self.assertRaises(migration_sherpa.MigrationConflict):
			self._run(zk)

		self.assertIsNotNone(zk.exists(SOURCE))
		self.assertIsNone(zk.exists(TARGET))

	def test_json_array_raises_conflict(self):
		zk = MockZooKeeper(_library_zk_nodes({SOURCE: b"[1, 2]"}))

		with self.assertRaises(migration_sherpa.MigrationConflict):
			self._run(zk)

		self.assertIsNotNone(zk.exists(SOURCE))

	def test_both_source_and_target_present_reports_conflict(self):
		config = LIBSREG_LIBRARY_CONFIG
		zk = MockZooKeeper(_library_zk_nodes({
			SOURCE: _source_bytes(config),
			TARGET: m001.render_model_part({"other": True}).encode("utf-8"),
		}))

		with self.assertRaises(migration_sherpa.MigrationConflict):
			self._run(zk)

		self.assertIsNotNone(zk.exists(SOURCE))
		self.assertIsNotNone(zk.exists(TARGET))

	def test_concurrent_sherpa_wins_before_commit(self):
		config = LIBSREG_LIBRARY_CONFIG
		zk = SourceRemovedBeforeCommitMockZooKeeper(
			_library_zk_nodes({SOURCE: _source_bytes(config)}),
			source_path=SOURCE,
		)

		outcome = self._run(zk)

		self.assertEqual(outcome, migration_sherpa.ALREADY_DONE)
		self.assertIsNone(zk.exists(SOURCE))
		self.assertIsNone(zk.exists(TARGET))


class TestSherpaMainWithAsabConfigStates(unittest.TestCase):

	def _run_main(self, zk, env=None):
		patched_env = {
			"ZOOKEEPER_SERVERS": "mock",
			"SHERPA_UP_DELAY_SECONDS": "0",
		}
		if env:
			patched_env.update(env)

		with mock.patch.dict(os.environ, patched_env, clear=False):
			with mock.patch.object(migration_sherpa, "connect_zookeeper", return_value=zk):
				with mock.patch.object(migration_sherpa, "schedule_up", return_value=migration_sherpa.EXIT_OK) as schedule_up:
					exit_code = migration_sherpa.main()
		return exit_code, schedule_up

	def test_main_applied_schedules_cluster_up(self):
		zk = MockZooKeeper(_library_zk_nodes({SOURCE: _source_bytes(LIBSREG_LIBRARY_CONFIG)}))

		exit_code, schedule_up = self._run_main(
			zk,
			env={"REMOTE_CONTROL_URL": "http://127.0.0.1:8891"},
		)

		self.assertEqual(exit_code, migration_sherpa.EXIT_OK)
		schedule_up.assert_called_once()
		self.assertIn("001-library-config-to-model-part", schedule_up.call_args[0][0])

	def test_main_already_done_does_not_schedule_up(self):
		zk = MockZooKeeper()

		exit_code, schedule_up = self._run_main(
			zk,
			env={"REMOTE_CONTROL_URL": "http://127.0.0.1:8891"},
		)

		self.assertEqual(exit_code, migration_sherpa.EXIT_OK)
		schedule_up.assert_not_called()

	def test_main_conflict_exits_without_scheduling_up(self):
		zk = MockZooKeeper(_library_zk_nodes({SOURCE: b"[]"}))

		exit_code, schedule_up = self._run_main(zk)

		self.assertEqual(exit_code, migration_sherpa.EXIT_MIGRATION_FAILED)
		schedule_up.assert_not_called()


if __name__ == "__main__":
	unittest.main()
