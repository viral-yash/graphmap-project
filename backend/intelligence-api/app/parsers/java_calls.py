"""Repository-local Java method dispatch using syntax trees, declared types and arity."""
from collections import defaultdict

from tree_sitter import Language, Parser
import tree_sitter_java

from app.parsers.code_parser import _stable_id
from app.parsers.frontend_links import _link
from libs.ontology.schema import make_canonical_key

_JAVA = Language(tree_sitter_java.language())
_VERBS = {"GetMapping", "PostMapping", "PutMapping", "PatchMapping", "DeleteMapping"}


def _field(node, key):
    child = node.child_by_field_name(key)
    return child.text.decode() if child else ""


def _members(node, kind):
    return [child for child in node.named_children if child.type == kind]


def _annotations(node):
    for mods in _members(node, "modifiers"):
        for ann in _members(mods, "annotation"):
            name = _field(ann, "name").split(".")[-1]
            for arg in ann.child_by_field_name("arguments").named_children:
                if arg.type == "element_value_pair" and _field(arg, "key") in ("path", "value"):
                    arg = arg.child_by_field_name("value")
                if arg.type == "string_literal":
                    yield name, arg.text.decode()[1:-1]


def _entity(file, kind, name, identity, line):
    key = make_canonical_key(file["tenant_id"], "github", kind.lower(),
                             f"{file['source_resource_id']}:{file['display_name']}:{identity}")
    attrs = file["attributes"]
    return {**file, "canonical_key": key, "entity_id": _stable_id("ent", key),
            "entity_type": kind, "display_name": name,
            "source_external_id": f"{file['source_external_id']}::{identity}",
            "attributes": {"language": "java", "repository": attrs["repository"],
                           "path": file["display_name"], "line_start": line}}


def _edge(source, dest, evidence, kind):
    return {**_link(source, dest["entity_id"], evidence, kind), "extractor_name": "java-ast"}


def _invocations(body):
    pending = [body]
    while pending:
        child = pending.pop()
        if child.type in ("class_body", "class_declaration", "lambda_expression"):
            continue
        if child.type == "method_invocation":
            yield child
        pending.extend(child.named_children)


def java_links(sources, files, entities, warnings):
    parser = Parser(_JAVA)
    methods = defaultdict(list)
    pending = []
    for path, text in sources.items():
        file, evidence = files[path]
        tree = parser.parse(text.encode()).root_node
        if tree.has_error:
            warnings.append(f"Incomplete Java syntax: {path}")
            file["attributes"].pop("scan_hash", None)
            continue
        packages = _members(tree, "package_declaration")
        prefix = packages[0].named_children[-1].text.decode() + "." if packages else ""
        imports = {}
        for item in _members(tree, "import_declaration"):
            if _members(item, "asterisk"):
                continue
            target = item.named_children[-1].text.decode()
            imports[target.split(".")[-1]] = target

        for cls in _members(tree, "class_declaration"):
            owner = _field(cls, "name")
            body = cls.child_by_field_name("body")
            fields = {_field(d, "name"): _field(f, "type") for f in _members(body, "field_declaration")
                      for d in _members(f, "variable_declarator")}
            base = dict(_annotations(cls)).get("RequestMapping", "")
            for method in _members(body, "method_declaration"):
                block = method.child_by_field_name("body")
                if not block:
                    continue
                params = _members(method.child_by_field_name("parameters"), "formal_parameter")
                name = _field(method, "name")
                label = f"{owner}.{name}"
                identity = label + "(" + ",".join(_field(p, "type") for p in params) + ")"
                line = method.start_point.row + 1
                symbol = _entity(file, "Function", label, identity, line)
                entities[symbol["entity_id"]] = symbol
                methods[prefix + owner, name, len(params)].append(symbol)
                yield _edge(file, symbol, evidence, "CONTAINS")
                for annotation, suffix in _annotations(method):
                    if annotation in _VERBS:
                        verb = annotation.removesuffix("Mapping").upper()
                        route = "/" + "/".join(s.strip("/") for s in (base, suffix) if s.strip("/"))
                        endpoint = _entity(file, "Endpoint", f"{verb} {route}", f"{verb} {route}", line)
                        endpoint["attributes"].update(method=verb, path=route)
                        entities[endpoint["entity_id"]] = endpoint
                        yield _edge(symbol, endpoint, evidence, "IMPLEMENTS")
                types = {**fields, **{_field(p, "name"): _field(p, "type") for p in params}}
                for call in _invocations(block):
                    obj = _field(call, "object")
                    if obj in ("", "this"):
                        target = prefix + owner
                    else:
                        typ = fields.get(obj[5:]) if obj.startswith("this.") else types.get(obj, obj)
                        if not typ or not typ.isidentifier():
                            continue
                        target = imports.get(typ, prefix + typ)
                    args = call.child_by_field_name("arguments")
                    arity = sum(not n.type.endswith("comment") for n in args.named_children)
                    pending.append((symbol, evidence, (target, _field(call, "name"), arity)))
    for source, evidence, key in pending:
        matches = methods[key]
        if len(matches) == 1:
            yield _edge(source, matches[0], evidence, "CALLS")
