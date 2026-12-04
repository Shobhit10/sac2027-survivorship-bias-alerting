"""Recording-rule index: lookup by name, same source file first, then the same repository (spec 2)."""
from __future__ import annotations

import collections

import promql_parser as pp


class RecordingIndex:
    def __init__(self, records=()):
        self.by_file = collections.defaultdict(list)
        self.by_dir = collections.defaultdict(list)
        self.by_repo = collections.defaultdict(list)
        self.names = set()
        self._ast = {}
        self.parse_errors = {}
        for r in records:
            name = r["record"]
            self.names.add(name)
            self.by_file[(r.get("source_key"), r.get("file_path"), name)].append(r)
            self.by_dir[(_repo(r), _dir(r.get("file_path")), name)].append(r)
            self.by_repo[(_repo(r), name)].append(r)

    def lookup(self, name, source_key=None, source_repo=None, file_path=None):
        """Return (scope, [record dicts]); scope in {'same_file', 'same_dir', 'same_repo', None}.

        `same_dir` (same repository and directory, e.g. one mixin's rules.yaml next to its
        alerts.yaml) is tried between the spec's `same_file` and `same_repo` (DECISIONS D9)."""
        defs = self.by_file.get((source_key, file_path, name))
        if defs:
            return "same_file", list(defs)
        repo = source_repo or source_key
        defs = self.by_dir.get((repo, _dir(file_path), name))
        if defs:
            return "same_dir", list(defs)
        defs = self.by_repo.get((repo, name))
        if defs:
            return "same_repo", list(defs)
        return None, []

    def ast(self, rec):
        key = rec.get("rule_id") or (rec.get("file_path"), rec["record"], rec["expr"])
        if key not in self._ast:
            try:
                self._ast[key] = pp.parse(rec["expr"])
            except Exception as exc:  # pragma: no cover - corpus parses cleanly
                self._ast[key] = None
                self.parse_errors[key] = str(exc)
        return self._ast[key]


def _repo(r):
    return r.get("source_repo") or r.get("source_key")


def _dir(path):
    if not path:
        return ""
    p = str(path).replace("\\", "/")
    return p.rsplit("/", 1)[0] if "/" in p else ""
