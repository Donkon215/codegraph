"""Conservative Python function relocation. Only call on a disposable copy."""

from __future__ import annotations

import ast
import builtins
import difflib
import importlib.util
import symtable
from collections import defaultdict
from pathlib import Path, PurePosixPath

from codegraph.graphify_search import _is_test
from codegraph.utils.file_discovery import discover_source_files


class UnsupportedMoveError(ValueError):
    """The source requires a human decision before it can be moved."""


def _module(path):
    parts = PurePosixPath(path).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _origin(path, statement):
    if not statement.level:
        return statement.module or ""
    package = ".".join(PurePosixPath(path).parent.parts)
    try:
        return importlib.util.resolve_name(
            "." * statement.level + (statement.module or ""), package
        )
    except ImportError:
        return ""


def _bindings(text):
    table = symtable.symtable(text, "<module>", "exec")
    return {s.get_name() for s in table.get_symbols() if s.is_assigned() or s.is_imported()}


def _globals(table):
    names = {s.get_name() for s in table.get_symbols() if s.is_global() and s.is_referenced()}
    for child in table.get_children():
        names.update(_globals(child))
    return names


def _imports(tree, path):
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom):
            yield _origin(path, stmt)
        elif isinstance(stmt, ast.Import):
            yield from (alias.name for alias in stmt.names)


def _insert(text, block, *, after_imports=False):
    """Keep file headers, docstring, future statements and decorators in place."""
    tree = ast.parse(text)
    body = tree.body[1:] if ast.get_docstring(tree) is not None else tree.body
    lines = text.splitlines(keepends=True)
    offset = len(lines)
    for stmt in body:
        if after_imports and isinstance(stmt, (ast.Import, ast.ImportFrom)):
            continue
        if not isinstance(stmt, ast.ImportFrom) or stmt.module != "__future__":
            offset = (
                min([stmt.lineno] + [d.lineno for d in getattr(stmt, "decorator_list", [])]) - 1
            )
            break
    prefix = "".join(lines[:offset]).rstrip()
    spacing = "\n\n\n" if after_imports else "\n\n"
    return (prefix + spacing if prefix else "") + block.rstrip() + spacing + "".join(lines[offset:])


def _future(tree):
    return {
        alias.name
        for stmt in tree.body
        if isinstance(stmt, ast.ImportFrom) and stmt.module == "__future__"
        for alias in stmt.names
    }


def _replace(text, stmt, replacement):
    lines = text.splitlines(keepends=True)
    tail = lines[stmt.end_lineno - 1].encode()[stmt.end_col_offset :].strip()
    if stmt.col_offset or (tail and not tail.startswith(b"#")):
        raise UnsupportedMoveError(f"Cannot split a compound statement at line {stmt.lineno}.")
    lines[stmt.lineno - 1 : stmt.end_lineno] = [replacement]
    return "".join(lines)


def _direct_binding(tree, path, origin, name):
    """An existing import of the peer's name can become a local reference."""
    return any(
        isinstance(stmt, ast.ImportFrom)
        and _origin(path, stmt) == origin
        and any(a.name == name and not a.asname for a in stmt.names)
        for stmt in tree.body
    )


def _one(sources, node, dest):
    src, name = node.split("::")
    old, new = _module(src), _module(dest)
    if any(not m or not all(p.isidentifier() for p in m.split(".")) for m in (old, new)):
        raise UnsupportedMoveError("Expected importable Python modules.")
    if any(PurePosixPath(p).name == "__init__.py" for p in (src, dest)):
        raise UnsupportedMoveError("Package initializers need manual review.")
    src_tree = ast.parse(sources[src])
    dest_tree = ast.parse(sources[dest])
    definitions = [
        s
        for s in src_tree.body
        if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)) and s.name == name
    ]
    if len(definitions) != 1 or definitions[0].decorator_list:
        raise UnsupportedMoveError(f"{node} must be one undecorated, top-level function.")
    function = definitions[0]
    if any(isinstance(n, ast.Global) for n in ast.walk(function)):
        raise UnsupportedMoveError(f"{node} writes module globals.")
    if any(isinstance(n, ast.ImportFrom) and n.level for n in ast.walk(function)):
        raise UnsupportedMoveError(f"{node} contains a relative import.")
    if _future(src_tree) != _future(dest_tree):
        raise UnsupportedMoveError("Different future imports require manual review.")
    lines = sources[src].splitlines(keepends=True)
    block = "".join(lines[function.lineno - 1 : function.end_lineno]).rstrip() + "\n"
    sources[src] = _replace(sources[src], function, "")
    if name in _bindings(sources[src]):
        raise UnsupportedMoveError(f"Multiple bindings for {node}.")
    _redirect_imports(sources, src, dest, name)
    origin_names = _bindings(sources[src])
    dest_names = _bindings(sources[dest])
    if name in dest_names:
        raise UnsupportedMoveError(f"{dest} already binds {name}.")
    refs = _globals(symtable.symtable(block, src, "exec")) - {name}
    additions = set()
    for ref in sorted(refs):
        if ref in {"__name__", "__package__", "__file__", "__spec__", "globals", "eval", "exec"}:
            raise UnsupportedMoveError(f"{node} uses context-dependent {ref}.")
        if ref in dest_names:
            if ref not in origin_names or not (
                _direct_binding(dest_tree, dest, old, ref)
                or _direct_binding(src_tree, src, new, ref)
            ):
                raise UnsupportedMoveError(f"Check conflicting binding {ref} in {dest}.")
        elif ref in origin_names:
            additions.add(f"from {old} import {ref}")
        elif not hasattr(builtins, ref):
            raise UnsupportedMoveError(f"Unresolved global {ref} in {node}.")
    if name in _globals(symtable.symtable(sources[src], src, "exec")):
        sources[src] = _insert(sources[src], f"from {new} import {name}")
    if additions:
        sources[dest] = _insert(sources[dest], "\n".join(sorted(additions)))
    sources[dest] = _insert(sources[dest], block, after_imports=True)


def _redirect_imports(sources, src, dest, name):
    old, new = _module(src), _module(dest)
    # Rewrite only explicit module-level imports. Never rewrite tests to make a move pass.
    for path, text in list(sources.items()):
        if _is_test(path):
            continue
        tree = ast.parse(text)
        replacements = []
        for stmt in ast.walk(tree):
            if isinstance(stmt, ast.Import) and any(a.name == old for a in stmt.names):
                raise UnsupportedMoveError(f"Check qualified references to {old} in {path}.")
            if not isinstance(stmt, ast.ImportFrom):
                continue
            origin = _origin(path, stmt)
            if any(f"{origin}.{a.name}" == old for a in stmt.names):
                raise UnsupportedMoveError(f"Check qualified references to {old} in {path}.")
            if any(a.name == "*" for a in stmt.names) and (path in (src, dest) or origin == old):
                raise UnsupportedMoveError(f"Wildcard import in {path}.")
            if origin != old:
                continue
            moved = [a for a in stmt.names if a.name == name]
            if not moved:
                continue
            if (
                stmt not in tree.body
                or len(moved) != 1
                or (path == dest and moved[0].asname not in (None, name))
            ):
                raise UnsupportedMoveError(f"Check the import of {name} in {path}.")
            remaining = [a for a in stmt.names if a.name != name]
            replacement = ""
            if remaining:
                stmt.names = remaining
                replacement = ast.unparse(stmt) + "\n"
            if path != dest:
                replacement += f"from {new} import {ast.unparse(moved[0])}\n"
            replacements.append((stmt, replacement))
        for stmt, replacement in reversed(replacements):
            text = _replace(text, stmt, replacement)
        sources[path] = text


def _import_edges(sources):
    edges = defaultdict(set)
    for path, text in sources.items():
        if not _is_test(path):
            edges[_module(path)].update(_imports(ast.parse(text), path))
    return edges


def _check_import_cycles(before, after):
    for src, deps in after.items():
        for dest in deps - before.get(src, set()):
            seen = set()
            todo = [dest]
            while todo:
                module = todo.pop()
                if module == src:
                    raise UnsupportedMoveError(f"New import cycle through {src} -> {dest}.")
                if module not in seen:
                    seen.add(module)
                    todo.extend(after.get(module, ()))


def rewrite_copy(root: Path, moves: dict[str, str]) -> dict:
    paths = {p.relative_to(root).as_posix(): p for p in discover_source_files(root, [".py"])}
    original = {key: path.read_text(encoding="utf-8") for key, path in paths.items()}
    updated = original.copy()
    for node, dest in moves.items():
        if node.partition("::")[0] not in paths or dest not in paths:
            raise UnsupportedMoveError("Move refers to a file outside the source snapshot.")
        _one(updated, node, dest)
    before, after = _import_edges(original), _import_edges(updated)
    _check_import_cycles(before, after)
    changed = sorted(k for k in paths if original[k] != updated[k])
    diff = []
    for key in changed:
        compile(updated[key], key, "exec", dont_inherit=True)
        diff.extend(
            difflib.unified_diff(
                original[key].splitlines(True),
                updated[key].splitlines(True),
                fromfile=f"a/{key}",
                tofile=f"b/{key}",
            )
        )
        paths[key].write_text(updated[key], encoding="utf-8")
    pairs = {(_module(dest), _module(node.split("::")[0])) for node, dest in moves.items()}
    return {
        "status": "passed",
        "files": changed,
        "diff": "".join(diff),
        "added_imports": sorted((m, dep) for m in after for dep in after[m] - before[m]),
        "removed_imports": sorted((m, dep) for m in before for dep in before[m] - after[m]),
        "retained_imports": sorted((m, dep) for m, dep in pairs if dep in after[m] & before[m]),
    }
