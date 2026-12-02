"""Split a long Python module into parts under a line budget (user rule 30/11: every code file < 300 lines).

    python scripts/split_module.py be/src/imgsearch/graph/viewer.py [--budget 260] [--dry-run]

The module keeps its path and every top-level name (it imports them back from its parts), so callers do not change.
Consecutive top-level statements are cut into parts `<module>_p1.py`, `<module>_p2.py`, ...; a part imports what it
uses from the module's own imports and from earlier parts. A function body that uses a name defined in a later part
reads it at call time through the module object (`_f.NAME`). Refused (file left as it is): `global` statements
used across parts, a later-part name used at import time, or one statement (a class, a template string)
longer than the budget.
"""
from __future__ import annotations

import argparse
import ast
import builtins
import re
import sys
from pathlib import Path

BUILTINS = set(dir(builtins)) | {"__file__", "__name__", "__doc__"}  # module globals every part has too


def bound_names(tree) -> set[str]:
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            out.add(n.id)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(n.name)
        elif isinstance(n, ast.arg):
            out.add(n.arg)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            out |= {(a.asname or a.name).split(".")[0] for a in n.names}
        elif isinstance(n, ast.ExceptHandler) and n.name:
            out.add(n.name)
    return out


def top_names(node) -> set[str]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return {node.name}
    if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return {n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)}
    return set()


def loads(node, at_import: bool) -> set[str]:
    """Names a statement reads; at_import=True: only those read when the module is imported (not in bodies)."""
    if at_import and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        parts = [*node.decorator_list, *node.args.defaults, *node.args.kw_defaults]
        return {n.id for p in parts if p is not None for n in ast.walk(p) if isinstance(n, ast.Name)}
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}


def split(path: Path, budget: int, dry: bool, late: tuple = ()) -> str:
    src = path.read_text(encoding="utf-8")
    lines = src.split("\n")
    if len(lines) < 300:
        return f"{path}: {len(lines)} lines, nothing to do"
    tree = ast.parse(src)
    globals_ = {g for n in ast.walk(tree) if isinstance(n, ast.Global) for g in n.names}
    body = tree.body
    first = 1 if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) else 0
    k = first
    while k < len(body) and isinstance(body[k], (ast.Import, ast.ImportFrom)):
        k += 1
    header_end = body[k - 1].end_lineno if k > first else (body[0].end_lineno if first else 0)
    imports = {}
    for n in body[first:k]:
        for a in n.names:
            name = (a.asname or a.name).split(".")[0]
            if isinstance(n, ast.Import):
                imports[name] = f"import {a.name}" + (f" as {a.asname}" if a.asname else "")
            elif n.module != "__future__":
                imports[name] = f"from {'.' * n.level}{n.module or ''} import {a.name}" + (f" as {a.asname}" if a.asname else "")
    stmts = body[k:]
    main_at = next((i for i, n in enumerate(stmts) if isinstance(n, ast.If) and "__main__" in ast.unparse(n.test)), len(stmts))
    tail = stmts[main_at:]
    stmts = stmts[:main_at]

    def span(n):  # include decorators and the comment lines right above
        start = min([n.lineno] + [d.lineno for d in getattr(n, "decorator_list", [])])
        while start - 2 >= header_end and lines[start - 2].strip().startswith("#"):
            start -= 1
        return start, n.end_lineno

    parts, cur, size = [], [], 0
    for n in stmts:
        a, b = span(n)
        if cur and size + (b - a + 1) > budget:
            parts.append(cur)
            cur, size = [], 0
        cur.append(n)
        size += b - a + 2
    parts.append(cur)
    owner = {name: i for i, part in enumerate(parts) for n in part for name in top_names(n)}
    for g in globals_:  # a rebound module variable: it, its writers and its readers must share one part
        where = {i for i, part in enumerate(parts) for n in part if g in loads(n, False) or g in top_names(n)
                 or any(isinstance(x, ast.Global) and g in x.names for x in ast.walk(n))}
        if len(where) > 1:
            return f"{path}: REFUSED (global {g} used across parts {sorted(w + 1 for w in where)})"
    stem, pkg_mod = path.stem, path.stem
    out_files = {}
    for i, part in enumerate(parts):
        own = {name for n in part for name in top_names(n)}
        code_lines = []
        for n in part:
            a, b = span(n)
            code_lines.append("\n".join(lines[a - 1:b]))
        code = "\n\n\n".join(code_lines)
        local = bound_names(ast.parse(code)) | own
        need_import = set().union(*(loads(n, True) for n in part)) - local - BUILTINS
        later_at_import = {x for x in need_import if owner.get(x, -1) > i}
        if later_at_import:
            return f"{path}: REFUSED (part {i + 1} needs {sorted(later_at_import)} at import time)"
        used = set().union(*(loads(n, False) for n in part)) - local - BUILTINS
        # later parts, and names patched from outside (--late, e.g. tests setting enrich.FROM_TEXT), go via the module
        later = {x for x in used if owner.get(x, -1) > i or (x in late and owner.get(x) is not None)}
        later |= {x for x in late if x in own and re.search(rf"(?<![\w.]){re.escape(x)}\b(?!\s*=[^=])", code)}  # its own part reads it via the module too
        for x in sorted(later):  # read at call time through the module object
            code = re.sub(rf"(?<![\w.]){re.escape(x)}\b(?!\s*=[^=])", f"_f.{x}", code)
        heads = sorted({imports[x] for x in used if x in imports and owner.get(x) is None})
        earlier = {}
        for x in sorted(used):
            j = owner.get(x)
            if j is not None and j < i and x not in later:
                earlier.setdefault(j, []).append(x)
        unknown = sorted(x for x in used if x not in imports and x not in owner)
        if unknown:
            return f"{path}: REFUSED (unresolved {unknown})"
        imp = ["from __future__ import annotations", "", *heads]
        imp += [f"from .{stem}_p{j + 1} import {', '.join(v)}" for j, v in sorted(earlier.items())]
        if later:
            imp.append(f"from . import {pkg_mod} as _f  # names of later parts, read at call time")
        doc = f'"""Part {i + 1} of {stem}.py (split under 300 lines, 30/11); import from {stem}, not from here."""'
        out_files[path.with_name(f"{stem}_p{i + 1}.py")] = doc + "\n" + "\n".join(imp) + "\n\n\n" + code.rstrip() + "\n"
    names = sorted(owner)
    facade = "\n".join(lines[:header_end])
    facade += "\n" + "\n".join(f"from .{stem}_p{i + 1} import {', '.join(sorted(n for n in names if owner[n] == i))}  # noqa: F401"
                               for i in range(len(parts)) if any(owner[n] == i for n in names))
    if tail:
        facade += "\n\n\n" + "\n".join(lines[span(tail[0])[0] - 1:tail[-1].end_lineno])
    out_files[path] = facade.rstrip() + "\n"
    too_long = {p.name: t.count("\n") for p, t in out_files.items() if t.count("\n") >= 300}
    if too_long:
        return f"{path}: REFUSED (still too long: {too_long})"
    if not dry:
        for p, t in out_files.items():
            p.write_text(t, encoding="utf-8")
    return f"{path}: " + ", ".join(f"{p.name} {t.count(chr(10))}" for p, t in out_files.items())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--budget", type=int, default=260)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--late", nargs="*", default=[], help="names read through the module at call time (patched from outside)")
    a = ap.parse_args()
    for f in a.files:
        print(split(Path(f), a.budget, a.dry_run, tuple(a.late)))
    sys.exit(0)
