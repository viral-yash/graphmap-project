"""Resolve direct Python calls across indexed repositories without executing code."""
import ast
import hashlib
import json
from collections import defaultdict
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from app.core.config import PARSER_BUNDLE_VERSION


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


def _annotation(expr, names):
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        try:
            expr = ast.parse(expr.value, mode="eval").body
        except (SyntaxError, ValueError):
            return None
    return _dotted(expr, names)


def _injected(node, names):
    positional = node.args.posonlyargs + node.args.args
    defaults = [None] * (len(positional) - len(node.args.defaults)) + node.args.defaults
    for arg, default in zip(positional + node.args.kwonlyargs, defaults + node.args.kw_defaults):
        provider = None
        if (isinstance(default, ast.Call) and default.args
                and _dotted(default.func, names) in {"fastapi.Depends", "fastapi.params.Depends"}):
            provider = _dotted(default.args[0], names)
        yield arg.arg, _annotation(arg.annotation, names) or provider, provider, default


def _http_route(call, name):
    """Only literal HTTP URLs from known clients. Never contact the host."""
    client, _, verb = (name or "").rpartition(".")
    if client not in {"requests", "httpx"} or verb not in {"get", "post", "put", "patch", "delete"}:
        return None
    url = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == "url"), None)
    if not isinstance(url, ast.Constant) or not isinstance(url.value, str):
        return None
    try:
        parts = urlsplit(url.value)
        if parts.scheme in ("http", "https") and parts.hostname:
            host, _, domain = parts.hostname.partition(".")
            if domain in ("", "internal", "local", "svc.cluster.local") or domain.endswith(".svc.cluster.local"):
                return [host, verb.upper(), parts.path or "/"]
    except ValueError:
        pass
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
        # Singleton clients created on module load have a file as their caller.
        singletons = {}
        for stmt in tree.body:
            if not isinstance(stmt, (ast.Assign, ast.AnnAssign)) or not isinstance(stmt.value, ast.Call):
                continue
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            ctor = _dotted(stmt.value.func, globals_)
            for dest in targets:
                if isinstance(dest, ast.Name) and names[dest.id] == [None] and ctor:
                    singletons[dest.id] = ctor
            reference(file_id, "CALLS", ctor, stmt.value)

        bases = {}
        factories = {}
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name in globals_:
                definitions[node.name].append(symbols[node])
                bases[node.name] = [_dotted(parent, globals_) for parent in node.bases]
        # An instance attribute is usable only if initialized once and never rebound.
        fields = defaultdict(list)
        for member, cls_name in owners.items():
            for stmt in _body_nodes(member.body):
                if (isinstance(stmt, ast.Attribute) and isinstance(stmt.ctx, (ast.Store, ast.Del))
                        and isinstance(stmt.value, ast.Name) and stmt.value.id == "self"):
                    fields[cls_name, stmt.attr].append(None)
            if member.name == "__init__":
                injected = {arg: typ for arg, typ, _, _ in _injected(member, globals_)}
                for stmt in member.body:
                    if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                        continue
                    targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                    for dest in targets:
                        if (isinstance(dest, ast.Attribute) and isinstance(dest.value, ast.Name)
                                and dest.value.id == "self"):
                            if isinstance(stmt.value, ast.Call):
                                fields[cls_name, dest.attr][0] = _dotted(stmt.value.func, globals_)
                            elif isinstance(stmt.value, ast.Name):
                                fields[cls_name, dest.attr][0] = injected.get(stmt.value.id)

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
            for arg, typ, provider, default in _injected(node, globals_):
                if typ and len(bound[arg]) == 1:
                    env[arg] = typ
                if provider:
                    reference(symbol_id, "CALLS", provider, default)
            returns = [n.value for n in body if isinstance(n, ast.Return)]
            produced = _annotation(node.returns, globals_)
            if not produced and len(returns) == 1 and isinstance(returns[0], ast.Call):
                produced = _dotted(returns[0].func, env)
            if produced:
                factories[symbol] = produced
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
                route = _http_route(call, target)
                if route:
                    reference(symbol_id, "HTTP_CALLS", route, call)
                    continue
                if isinstance(func, ast.Attribute):
                    obj = func.value
                    if isinstance(obj, ast.Name) and obj.id in singletons and obj.id not in bound:
                        target = singletons[obj.id] + "." + func.attr
                    elif isinstance(obj, ast.Name) and obj.id in instances:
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
                        if (owner and isinstance(obj.func, ast.Name) and obj.func.id == "super"
                                and not obj.args and "super" not in bound and "super" not in names
                                and len(bases[owner]) == 1):
                            cls = bases[owner][0]
                        if cls:
                            target = cls + "." + func.attr
                reference(symbol_id, "CALLS", target, call)
        self.files.append((file_id, base["source_version"], json.dumps([module, definitions, refs, bases, factories])))

    def resolve(self, db, scope, now):
        tenant, project, snapshot = scope
        db.executemany("INSERT OR IGNORE INTO python_facts VALUES (?,?,?,?,?)",
                       [(tenant, project, fid, version, data) for fid, version, data in self.files])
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
            module, definitions, refs, *extra = json.loads(payload)
            bases, factories = extra or ({}, {})  # retained 1.2 files
            aliases = {module}
            parts = module.split(".")
            for i, part in enumerate(parts[:-1]):
                if part in {"src", "python", "lib"}:
                    aliases.add(".".join(parts[i + 1:]))
            for alias in aliases:
                modules[alias].append((repo, fid, definitions, bases, factories))
            pending.extend((repo, sha, *ref) for ref in refs)

        # Endpoint implementations are already staged in graph_relationships.
        routes = defaultdict(set)
        for implementation, display, attrs in db.execute("""
            SELECT r.source_entity_id,e.display_name,e.attributes_json
            FROM graph_relationships r JOIN graph_entities e
              ON e.tenant_id=r.tenant_id AND e.project_id=r.project_id
             AND e.graph_version_id=r.graph_version_id AND e.entity_id=r.target_entity_id
            WHERE r.tenant_id=? AND r.project_id=? AND r.graph_version_id=?
              AND r.relationship_type='IMPLEMENTS' AND e.entity_type='Endpoint'
        """, scope):
            host = json.loads(attrs).get("repository", "").split("/")[-1].lower()
            routes[host, display].add(implementation)

        edges = {}
        for repo, sha, source, kind, name, eid in pending:
            if kind == "HTTP_CALLS":
                host, verb, path = name
                matches = routes.get((host, f"{verb} {path}"), set())
                if len(matches) != 1:
                    continue
                target = next(iter(matches))
            else:
                resolved = _resolve(modules, repo, name, kind)
                if not resolved:
                    continue
                kind, target = resolved
            if source == target:
                continue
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
        return edges.values()


def _resolve(modules, repo, name, kind, seen=frozenset()):
    """Follow one unambiguous provider, base class or factory at each step."""
    if not name or (repo, name) in seen or len(seen) >= 12:
        return None
    seen = seen | {(repo, name)}
    parts = name.split(".")
    for split in range(len(parts), 0, -1):
        candidates = modules.get(".".join(parts[:split]), [])
        if not candidates:
            continue
        providers = [p for p in candidates if p[0] == repo] or candidates
        if len(providers) != 1:
            return None
        origin, fid, definitions, bases, factories = providers[0]
        if kind == "DEPENDS_ON":
            return kind, fid
        symbol = ".".join(parts[split:])
        targets = definitions.get(symbol, [])
        if targets:
            if len(targets) != 1:
                return None
            return ("INSTANTIATES" if symbol in bases else kind), targets[0]
        receiver, _, method = symbol.rpartition(".")
        parent = factories.get(receiver)
        if not parent and len(bases.get(receiver, [])) == 1:
            parent = bases[receiver][0]
        if parent:
            return _resolve(modules, origin, parent + "." + method, kind, seen)
        return None
    return None
