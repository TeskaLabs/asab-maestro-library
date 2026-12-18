"""
Data migrations of the ASAB Maestro state.

The migrations run in the order of the ``MIGRATIONS`` tuple below. One migration is
one module that defines ``ID``, ``DESCRIPTION``, ``REQUIRES_UP`` and
``run(zk)``. To add a migration, create the module and add it to the end of
the tuple. The rules and the development recipe are in ``README.md`` next to
``migration_sherpa.py``.
"""

from . import m001_library_config_to_model_part


MIGRATIONS = (
	m001_library_config_to_model_part,
)
