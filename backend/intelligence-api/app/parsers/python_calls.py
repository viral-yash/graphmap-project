"""Resolve direct Python calls within one repository scan without executing code."""
import ast
import hashlib
from collections import defaultdict
from pathlib import PurePosixPath

from libs.ontology.schema import RelationshipType, VerificationStatus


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


class PythonCalls:
    def __init__(self):
        self.modules = defaultdict(int)
        self.definitions = {}
        self.pending = []

    def collect(self, path, tree, symbols, relationships):
        parts = list(PurePosixPath(path).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        package = parts if path.endswith("/__init__.py") else parts[:-1]
        module = ".".join(parts)
        self.modules[module] += 1
        names = defaultdict(list)
        for node in tree.body:
            if isinstance(node, ast.Import):
                for item in node.names:
                    name = item.asname or item.name.split(".")[0]
                    names[name].append(item.name if item.asname else name)
            elif isinstance(node, ast.ImportFrom):
                if node.level > len(package):
                    continue
                prefix = package[:len(package) + 1 - node.level] if node.level else []
                for item in node.names:
                    target = ".".join(filter(None, [*prefix, node.module, item.name]))
                    names[item.asname or item.name].append(target)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names[node.name].append(f"{module}.{node.name}")
            else:
                for child in _body_nodes([node]):
                    if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                        names[child.id].append(None)
                for name in _bindings(node):
                    names[name].append(None)

        # Reuse the caller's containment evidence and scan metadata.
        links = {edge["target_entity_id"]: edge for edge in relationships
                 if edge["relationship_type"] == RelationshipType.CONTAINS.value}
        top_level = set(tree.body)
        methods = {member for cls in tree.body if isinstance(cls, ast.ClassDef)
                   for member in cls.body}
        for node, symbol_id in symbols.items():
            if isinstance(node, ast.ClassDef) or (node not in top_level and node not in methods):
                continue
            if node in top_level and len(names[node.name]) == 1:
                self.definitions[f"{module}.{node.name}"] = symbol_id
            body = list(_body_nodes(node.body))
            local = {name for child in [*ast.walk(node.args), *body]
                     for name in _bindings(child)}
            for call in body:
                if not isinstance(call, ast.Call):
                    continue
                root = call.func
                attrs = []
                while isinstance(root, ast.Attribute):
                    attrs.append(root.attr)
                    root = root.value
                if not isinstance(root, ast.Name) or root.id in local:
                    continue
                options = names.get(root.id, [])
                if len(options) == 1 and options[0]:
                    target = ".".join([options[0], *reversed(attrs)])
                    self.pending.append((links[symbol_id], target))

    def resolve(self):
        seen = set()
        for link, name in self.pending:
            target = self.definitions.get(name)
            if not target or self.modules[name.rpartition(".")[0]] != 1:
                continue
            source = link["target_entity_id"]
            key = f"{source}:CALLS:{target}"
            if key in seen:
                continue
            seen.add(key)
            yield {
                **link,
                "relationship_id": "rel_" + hashlib.sha256(key.encode()).hexdigest()[:16],
                "source_entity_id": source,
                "target_entity_id": target,
                "relationship_type": RelationshipType.CALLS.value,
                "verification_status": VerificationStatus.INFERRED.value,
                "confidence": 0.8,
                "last_verified_at": None,
            }
