"""Resolve direct Python calls across indexed repositories without executing code."""
import ast
import hashlib
import json

from app.core.config import PARSER_BUNDLE_VERSION
from collections import defaultdict
from pathlib import PurePosixPath



def _body_nodes(statements):
    """Exclude nested scopes and definition-time expressions from the caller."""
    pending = list(statements)
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                                 ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            pending.extend(ast.iter_child_nodes(node))


def _bindings(node):
    if isinstance(node, ast.arg):
        yield node.arg
    elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
        yield node.id
    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        yield node.name
    elif isinstance(node, ast.alias):
        yield node.asname or node.name.split(".")[0]
    elif isinstance(node, ast.ExceptHandler) and node.name:
        yield node.name


def _id(prefix, *parts):
    return prefix + hashlib.sha256(repr(parts).encode()).hexdigest()[:20]


def _dotted(expr, bindings):
    if isinstance(expr, ast.Name):
        return bindings.get(expr.id)
    if isinstance(expr, ast.Attribute):
        parent = _dotted(expr.value, bindings)
        if parent:
            return parent + "." + expr.attr
    return None


class PythonCalls:
    """Persist unresolved references so scan order cannot hide a later provider."""

    def __init__(self, package_root=None):
        self.package_root = package_root
        self.files = []

    def collect(self, path, tree, symbols, file_id, evidence, lines):
        parts = list(PurePosixPath(path).with_suffix("").parts)
        if self.package_root:
            parts.insert(0, self.package_root)
        package = parts[:-1]
        module = ".".join(package if parts[-1] == "__init__" else parts)
        names = defaultdict(list)
        definitions = defaultdict(list)
        refs = []
        base = evidence[0]

        def reference(source, kind, target, node):
            if not target:
                return
            start, end = node.lineno, node.end_lineno or node.lineno
            excerpt = "\n".join(lines[start - 1:end])
            eid = _id("ev_", base["evidence_id"], start, node.col_offset, target)
            evidence.append({
                **base, "evidence_id": eid, "excerpt": excerpt[:500],
                "content_hash": hashlib.sha256(excerpt.encode()).hexdigest(),
                "locator": {**base["locator"], "line_start": start, "line_end": end,
                            "column": node.col_offset, "target": target},
            })
            refs.append((source, kind, target, eid))

        owners = {}
        for node in tree.body:
            if isinstance(node, ast.Import):
                for item in node.names:
                    name = item.asname or item.name.split(".")[0]
                    names[name].append(item.name if item.asname else name)
                    reference(file_id, "DEPENDS_ON", item.name, node)
            elif isinstance(node, ast.ImportFrom):
                if node.level > len(package):
                    continue
                prefix = package[:len(package) + 1 - node.level] if node.level else []
                mod = ".".join(filter(None, [*prefix, node.module]))
                for item in node.names:
                    target = mod + "." + item.name
                    names[item.asname or item.name].append(target)
                    reference(file_id, "DEPENDS_ON", target, node)
            elif node in symbols:
                names[node.name].append(f"{module}.{node.name}")
                if isinstance(node, ast.ClassDef):
                    for member in node.body:
                        if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            owners[member] = node.name
            else:
                for child in _body_nodes([node]):
                    for name in _bindings(child):
                        names[name].append(None)

        globals_ = {k: v[0] for k, v in names.items() if len(v) == 1 and v[0]}
        # An instance attribute is usable only if initialized once and never rebound.
        fields = defaultdict(list)
        for member, cls_name in owners.items():
            for stmt in _body_nodes(member.body):
                if (isinstance(stmt, ast.Attribute) and isinstance(stmt.ctx, (ast.Store, ast.Del))
                        and isinstance(stmt.value, ast.Name) and stmt.value.id == "self"):
                    fields[cls_name, stmt.attr].append(None)
            if member.name == "__init__":
                for stmt in member.body:
                    if not isinstance(stmt, ast.Assign) or not isinstance(stmt.value, ast.Call):
                        continue
                    for dest in stmt.targets:
                        if (isinstance(dest, ast.Attribute) and isinstance(dest.value, ast.Name)
                                and dest.value.id == "self"):
                            fields[cls_name, dest.attr][0] = _dotted(stmt.value.func, globals_)

        top = set(tree.body)
        for node, symbol_id in symbols.items():
            if isinstance(node, ast.ClassDef) or (node not in top and node not in owners):
                continue
            owner = owners.get(node)
            if (owner or node.name) not in globals_:
                continue
            symbol = f"{owner}.{node.name}" if owner else node.name
            definitions[symbol].append(symbol_id)
            body = list(_body_nodes(node.body))
            bound = defaultdict(list)
            for child in [*ast.walk(node.args), *body]:
                for name in _bindings(child):
                    bound[name].append(child)
            env = {k: v for k, v in globals_.items() if k not in bound}
            args = node.args.posonlyargs + node.args.args
            if owner and args and args[0].arg in ("self", "cls") and len(bound[args[0].arg]) == 1:
                env[args[0].arg] = globals_[owner]
            for arg in args + node.args.kwonlyargs:
                if arg.annotation and len(bound[arg.arg]) == 1:
                    env[arg.arg] = _dotted(arg.annotation, globals_)
            # Only trust a single, preceding, unconditional constructor binding.
            instances = {}
            for stmt in node.body:
                if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and isinstance(stmt.value, ast.Call):
                    targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                    for dest in targets:
                        if isinstance(dest, ast.Name) and len(bound[dest.id]) == 1:
                            instances[dest.id] = (stmt.end_lineno, _dotted(stmt.value.func, env))
            for call in body:
                if not isinstance(call, ast.Call):
                    continue
                func = call.func
                target = _dotted(func, env)
                if isinstance(func, ast.Attribute):
                    obj = func.value
                    if isinstance(obj, ast.Name) and obj.id in instances:
                        line, cls = instances[obj.id]
                        if cls and call.lineno > line:
                            target = cls + "." + func.attr
                    elif (isinstance(obj, ast.Attribute) and isinstance(obj.value, ast.Name)
                          and obj.value.id == "self" and owner and env.get("self")):
                        options = fields.get((owner, obj.attr), [])
                        if len(options) == 1 and options[0]:
                            target = options[0] + "." + func.attr
                    elif isinstance(obj, ast.Call):
                        cls = _dotted(obj.func, env)
                        if cls:
                            target = cls + "." + func.attr
                reference(symbol_id, "CALLS", target, call)
        self.files.append((file_id, json.dumps([module, definitions, refs])))

    def resolve(self, db, scope, version, now):
        tenant, project, snapshot = scope
        db.executemany("INSERT OR REPLACE INTO python_facts VALUES (?,?,?,?,?)",
                       [(tenant, project, fid, version, data) for fid, data in self.files])
        modules = defaultdict(list)
        pending = []
        for row in db.execute("""
            SELECT e.source_resource_id,e.entity_id,e.source_version,f.payload
            FROM graph_entities e JOIN python_facts f
              ON f.tenant_id=e.tenant_id AND f.project_id=e.project_id
             AND f.file_id=e.entity_id AND f.source_version=e.source_version
            WHERE e.tenant_id=? AND e.project_id=? AND e.graph_version_id=?
        """, scope):
            repo, fid, sha, payload = row
            module, definitions, refs = json.loads(payload)
            aliases = {module}
            parts = module.split(".")
            for i, part in enumerate(parts[:-1]):
                if part in {"src", "python", "lib"}:
                    aliases.add(".".join(parts[i + 1:]))
            for alias in aliases:
                modules[alias].append((repo, fid, definitions))
            pending.extend((repo, sha, *ref) for ref in refs)

        edges = {}
        for repo, sha, source, kind, name, eid in pending:
            parts = name.split(".")
            # Longest matching module first. Reject ambiguous providers.
            for split in range(len(parts), max(0, len(parts) - 3), -1):
                candidates = modules.get(".".join(parts[:split]), [])
                if not candidates:
                    continue
                providers = [p for p in candidates if p[0] == repo] or candidates
                if len(providers) != 1:
                    break
                _, fid, definitions = providers[0]
                targets = [fid] if kind == "DEPENDS_ON" else definitions.get(".".join(parts[split:]), [])
                if len(targets) == 1 and targets[0] != source:
                    target = targets[0]
                    key = (source, kind, target)
                    if key not in edges:
                        edges[key] = dict(
                            relationship_id=_id("rel_", *key), tenant_id=tenant, project_id=project,
                            graph_version_id=snapshot, source_entity_id=source, target_entity_id=target,
                            relationship_type=kind, verification_status="INFERRED", evidence_ids=[],
                            source_resource_id=repo, extractor_name="python-linker",
                            extractor_version=PARSER_BUNDLE_VERSION, source_version=sha,
                            observed_at=now, last_verified_at=None, confidence=0.8,
                        )
                    edges[key]["evidence_ids"].append(eid)
                break
        return edges.values()
