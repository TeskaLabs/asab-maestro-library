"""
Mock ZooKeeper for migration sherpa integration tests.

Implements only what the migrations use: ``get``, ``exists``, and multi-op
``transaction()`` with rollback semantics close enough to ZooKeeper 3.4+.
"""

import copy

import kazoo.exceptions


class MockZooKeeper(object):

	def __init__(self, nodes=None):
		self._nodes = dict(nodes or {})

	def snapshot(self):
		return dict(self._nodes)

	def exists(self, path):
		if path in self._nodes:
			return object()
		return None

	def get(self, path):
		if path not in self._nodes:
			raise kazoo.exceptions.NoNodeError()
		return (self._nodes[path], None)

	def transaction(self):
		return _MockTransaction(self)

	def stop(self):
		pass

	def close(self):
		pass


class _MockTransaction(object):

	def __init__(self, zk):
		self._zk = zk
		self._ops = []

	def delete(self, path, version=-1):
		self._ops.append(("delete", path, version))

	def create(self, path, value, acl=None, ephemeral=False, sequence=False, makepath=False):
		self._ops.append(("create", path, value, makepath))

	def commit(self):
		nodes = copy.deepcopy(self._zk._nodes)
		results = []
		failed = False

		for op in self._ops:
			if failed:
				results.append(kazoo.exceptions.RolledBackError())
				continue

			try:
				results.append(self._apply(nodes, op))
			except BaseException as e:
				results.append(e)
				failed = True

		if not failed:
			self._zk._nodes = nodes

		return results

	def _apply(self, nodes, op):
		kind = op[0]
		if kind == "delete":
			_, path, _version = op
			if path not in nodes:
				raise kazoo.exceptions.NoNodeError()
			del nodes[path]
			return True

		if kind == "create":
			_, path, value, makepath = op
			if path in nodes:
				raise kazoo.exceptions.NodeExistsError()
			if makepath:
				self._ensure_parents(nodes, path)
			parent = "/".join(path.split("/")[:-1]) or "/"
			if parent != "/" and parent not in nodes:
				raise kazoo.exceptions.NoNodeError()
			nodes[path] = value
			return path

		raise RuntimeError("Unknown transaction operation: {}".format(kind))

	@staticmethod
	def _ensure_parents(nodes, path):
		parts = [p for p in path.split("/") if p]
		for index in range(1, len(parts)):
			parent = "/" + "/".join(parts[:index])
			if parent not in nodes:
				nodes[parent] = b""


class SourceRemovedBeforeCommitMockZooKeeper(MockZooKeeper):
	"""
	Mock where the ASAB Config source disappears after ``run`` read it.

	Simulates another sherpa finishing the migration between read and commit.
	"""

	def __init__(self, nodes=None, source_path=None):
		super(SourceRemovedBeforeCommitMockZooKeeper, self).__init__(nodes)
		self._source_path = source_path
		self._strip_source_on_commit = False

	def get(self, path):
		outcome = super(SourceRemovedBeforeCommitMockZooKeeper, self).get(path)
		if self._source_path is not None and path == self._source_path:
			self._strip_source_on_commit = True
		return outcome

	def transaction(self):
		return _SourceRaceTransaction(self)


class _SourceRaceTransaction(_MockTransaction):

	def commit(self):
		if self._zk._strip_source_on_commit and self._zk._source_path in self._zk._nodes:
			del self._zk._nodes[self._zk._source_path]
		return super(_SourceRaceTransaction, self).commit()
