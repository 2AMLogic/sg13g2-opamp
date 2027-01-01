#!/usr/bin/env python3
"""Offline check that Python call sites match the signatures they resolve to
(stdlib only).

PR CI tests "base + PR" and git reports only textual conflicts, so two PRs
that each pass alone can combine into a tree that raises ``TypeError`` the
first time a shared helper is called: one PR changes a helper's parameter
list and the other adds or keeps a call site in the old shape (#734, fixed by
#738). That breakage is invisible to the fast offline checks, which never
select the affected path.

This parses every module under the scanned roots and, for each call whose
target it can resolve with certainty, compares the arguments with the
parameter list:

  * a bare-name call resolved to a ``def`` of that name at module level of
    the same module, or to a name the module imports from another module
    (``from mod import name``, ``import mod``, relative imports). A module
    is looked up in the importing file's own directory and in the
    directories that file puts on ``sys.path`` where they follow from
    ``__file__`` -- the rootdir idiom this repo uses; there are no packages;
  * ``mod.name(...)`` where ``mod`` is such an import.

A call is reported when no definition of its target accepts the positional
count and the keyword names given: too many or missing arguments, an unknown
keyword, a keyword repeating a positional argument. Everything else is
skipped, never guessed: a name bound in an enclosing scope (a parameter, a
local assignment, a nested ``def``), a definition with a decorator that is
not known to pass arguments through, a name also bound by an assignment, a
``*args``/``**kwargs`` argument whose target has no matching parameter, a
module that cannot be located. Attribute calls (``self.x()``, ``obj.x()``)
and constructors are out of scope.

No network, no klt. Exit 0 = clean, 1 = problems, 2 = usage/environment.
Usage: python3 scripts/check_call_signatures.py [--root DIR]
"""
from __future__ import annotations

import argparse
import ast
import os
import sys
from collections import defaultdict
from pathlib import Path

ROOTS = ("sim", "signoff", "scripts", "layout", "design")
SKIP_DIRS = {"__pycache__", ".venv", "venv", "node_modules", ".git"}
MAX_CALL_TEXT = 80

# Decorators known to forward the decorated function's arguments unchanged.
# A definition carrying any other decorator is not checked.
TRANSPARENT_DECORATORS = {
    "abstractmethod",
    "cache",
    "cached_property",
    "classmethod",
    "contextmanager",
    "lru_cache",
    "overload",
    "property",
    "singledispatch",
    "staticmethod",
}

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
CALLABLES = FUNCTIONS + (ast.Lambda,)
SCOPES = CALLABLES + (ast.ClassDef,)


def listing(names: list[str]) -> str:
    return ", ".join(repr(n) for n in names)


class Signature:
    """The parameter list of one function definition."""

    __slots__ = (
        "keyword_acceptable",
        "min_positional",
        "optional_keyword",
        "positional",
        "required_keyword",
        "var_keyword",
        "var_positional",
        "where",
    )

    def __init__(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda, where: str):
        args = node.args
        posonly = tuple(a.arg for a in args.posonlyargs)
        plain = tuple(a.arg for a in args.args)
        self.positional = posonly + plain
        self.keyword_acceptable = plain
        # defaults apply to the tail of the positional parameters
        self.min_positional = max(0, len(self.positional) - len(args.defaults))
        keyword_only = tuple(a.arg for a in args.kwonlyargs)
        self.required_keyword = tuple(
            name for name, default in zip(keyword_only, args.kw_defaults) if default is None
        )
        self.optional_keyword = tuple(
            name for name, default in zip(keyword_only, args.kw_defaults) if default is not None
        )
        self.var_positional = args.vararg is not None
        self.var_keyword = args.kwarg is not None
        self.where = where

    def mismatches(self, call: ast.Call) -> list[str]:
        positional = 0
        has_star = False
        for arg in call.args:
            if isinstance(arg, ast.Starred):
                has_star = True
            else:
                positional += 1
        keywords: set[str] = set()
        has_double_star = False
        for kw in call.keywords:
            if kw.arg is None:
                has_double_star = True
            else:
                keywords.add(kw.arg)
        out = []
        if not self.var_positional and not has_star and positional > len(self.positional):
            out.append(
                f"takes at most {len(self.positional)} positional argument(s) "
                f"but {positional} were given"
            )
        if not self.var_keyword and not has_double_star:
            accepted = set(self.keyword_acceptable) | set(self.required_keyword) | set(self.optional_keyword)
            unknown = sorted(keywords - accepted)
            if unknown:
                out.append("accepts no argument(s) named " + listing(unknown))
        if not has_star:
            # keyword-acceptable parameters already supplied positionally
            n_posonly = len(self.positional) - len(self.keyword_acceptable)
            covered = self.keyword_acceptable[: max(0, positional - n_posonly)]
            repeated = sorted(keywords & set(covered))
            if repeated:
                out.append("got multiple values for argument(s) " + listing(repeated))
        if not has_star and not has_double_star:
            missing = [
                name
                for i, name in enumerate(self.positional[: self.min_positional])
                if i >= positional and name not in keywords
            ]
            missing += [name for name in self.required_keyword if name not in keywords]
            if missing:
                out.append("missing argument(s) " + listing(missing))
        return out


def transparent(decorators: list[ast.expr]) -> bool:
    for deco in decorators:
        if isinstance(deco, ast.Call):
            deco = deco.func
        if isinstance(deco, ast.Name):
            name = deco.id
        elif isinstance(deco, ast.Attribute):
            name = deco.attr
        else:
            return False
        if name not in TRANSPARENT_DECORATORS:
            return False
    return True


def scope_own_nodes(scope: ast.AST):
    """Yield the nodes that execute in ``scope`` (a module, class, function or
    lambda), not descending into a nested scope's body. A nested scope node is
    yielded itself (it binds its name here); the parts of it that execute
    here -- decorators, defaults, annotations, bases -- are walked too."""
    if isinstance(scope, (ast.Module, ast.ClassDef)):
        stack = list(scope.body)
    elif isinstance(scope, FUNCTIONS):
        stack = [scope.args, *scope.body]
    elif isinstance(scope, ast.Lambda):
        stack = [scope.args, scope.body]
    else:
        return
    while stack:
        node = stack.pop()
        if node is None:
            continue
        yield node
        if isinstance(node, FUNCTIONS):
            args = node.args
            params = (*args.posonlyargs, *args.args, args.vararg, *args.kwonlyargs, args.kwarg)
            stack += node.decorator_list
            stack += [*node.type_params, node.returns, *args.defaults]
            stack += [d for d in args.kw_defaults if d is not None]
            stack += [p.annotation for p in params if p is not None and p.annotation is not None]
        elif isinstance(node, ast.ClassDef):
            stack += [*node.decorator_list, *node.bases, *node.keywords, *node.type_params]
        elif not isinstance(node, ast.Lambda):
            stack += list(ast.iter_child_nodes(node))


def bound_names(scope: ast.AST) -> frozenset[str]:
    """Names bound in a function, lambda or class scope itself: parameters,
    assignment and loop targets, imports, nested def/class names,
    ``global``/``nonlocal`` declarations."""
    names: set[str] = set()
    takes_args = isinstance(scope, CALLABLES)
    type_alias = getattr(ast, "TypeAlias", ())
    for node in scope_own_nodes(scope):
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, (ast.Store, ast.Del)):
                names.add(node.id)
        elif takes_args and isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.Import):
            names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(alias.asname or alias.name for alias in node.names if alias.name != "*")
        elif isinstance(node, FUNCTIONS + (ast.ClassDef,)):
            names.add(node.name)
        elif isinstance(node, ast.ExceptHandler):
            if node.name:
                names.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            names.update(node.names)
        elif isinstance(node, (getattr(ast, "MatchAs", ()), getattr(ast, "MatchStar", ()))):
            if node.name:
                names.add(node.name)
        elif isinstance(node, getattr(ast, "MatchMapping", ())):
            if node.rest:
                names.add(node.rest)
        elif type_alias and isinstance(node, type_alias):
            names.add(node.name.id)
    return frozenset(names)


def is_path_add(node: ast.AST) -> bool:
    """``sys.path.insert(i, dir)`` or ``sys.path.append(dir)`` with a directory argument."""
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return False
    func = node.func
    if not (isinstance(func.value, ast.Attribute) and func.value.attr == "path"):
        return False
    sys_name = func.value.value
    if not (isinstance(sys_name, ast.Name) and sys_name.id == "sys"):
        return False
    if func.attr == "insert":
        return len(node.args) >= 2
    return func.attr == "append" and len(node.args) >= 1


class ImportTarget:
    __slots__ = ("level", "module", "name")

    def __init__(self, level: int, module: str | None, name: str | None):
        self.level = level
        self.module = module
        self.name = name  # None when the alias names the module itself


class Module:
    """Module-level bindings of one parsed file."""

    def __init__(self, path: Path, rel: str, tree: ast.Module):
        self.path = path
        self.rel = rel
        self.tree = tree
        self.signatures: dict[str, list[Signature]] = defaultdict(list)
        self.bindings: dict[str, set[str]] = defaultdict(set)
        self.imports: dict[str, ImportTarget] = {}
        self.assigns: dict[str, list[ast.expr]] = defaultdict(list)
        self.path_adds: list[ast.expr] = []
        self._bound: dict[int, frozenset[str]] = {}
        self._dirs: list[Path] | None = None
        lambda_targets: set[int] = set()
        for node in scope_own_nodes(tree):
            if isinstance(node, FUNCTIONS):
                if transparent(node.decorator_list):
                    self.bindings[node.name].add("def")
                    self.signatures[node.name].append(Signature(node, f"{rel}:{node.lineno}"))
                else:
                    self.bindings[node.name].add("opaque")
            elif isinstance(node, ast.Assign) and len(node.targets) == 1:
                if self._bind_lambda(node.targets[0], node.value, node.lineno):
                    lambda_targets.add(id(node.targets[0]))
                elif isinstance(node.targets[0], ast.Name):
                    self.assigns[node.targets[0].id].append(node.value)
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                if self._bind_lambda(node.target, node.value, node.lineno):
                    lambda_targets.add(id(node.target))
                elif isinstance(node.target, ast.Name):
                    self.assigns[node.target.id].append(node.value)
            elif is_path_add(node):
                self.path_adds.append(node.args[1] if node.func.attr == "insert" else node.args[0])
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    bound = alias.asname or alias.name.split(".")[0]
                    self.imports[bound] = ImportTarget(0, alias.name if alias.asname else bound, None)
                    self.bindings[bound].add("import")
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    bound = alias.asname or alias.name
                    self.imports[bound] = ImportTarget(node.level, node.module, alias.name)
                    self.bindings[bound].add("import")
            elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                if id(node) not in lambda_targets:
                    self.bindings[node.id].add("assign")
            elif isinstance(node, ast.ClassDef):
                self.bindings[node.name].add("assign")

    def _bind_lambda(self, target: ast.expr, value: ast.expr | None, lineno: int) -> bool:
        """Register ``name = lambda ...`` as a definition; True when it is one."""
        if isinstance(target, ast.Name) and isinstance(value, ast.Lambda):
            self.bindings[target.id].add("def")
            self.signatures[target.id].append(Signature(value, f"{self.rel}:{lineno}"))
            return True
        return False

    def bound(self, scope: ast.AST) -> frozenset[str]:
        names = self._bound.get(id(scope))
        if names is None:
            names = self._bound[id(scope)] = bound_names(scope)
        return names

    def search_dirs(self) -> list[Path]:
        """The absolute directories this module puts on ``sys.path`` where it
        is imported, as far as that follows from ``__file__`` and its own
        module-level assignments."""
        if self._dirs is None:
            dirs: list[Path] = []
            for expr in self.path_adds:
                path = self.path_of(expr)
                if path is not None and path.is_absolute():
                    path = Path(os.path.normpath(path))
                    if path not in dirs:
                        dirs.append(path)
            self._dirs = dirs
        return self._dirs

    def path_of(self, node: ast.expr, seen: frozenset[str] = frozenset()) -> Path | None:
        """Evaluate a ``__file__``-relative path expression built from string
        constants, ``os.path`` and ``pathlib`` parents, joins and resolves;
        None for anything else."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return Path(node.value)
        if isinstance(node, ast.Name):
            if node.id == "__file__":
                return self.path
            values = self.assigns.get(node.id, ())
            if len(values) != 1 or node.id in seen:
                return None
            return self.path_of(values[0], seen | {node.id})
        if isinstance(node, ast.Attribute) and node.attr == "parent":
            base = self.path_of(node.value, seen)
            return base.parent if base is not None else None
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "parents"
        ):
            base = self.path_of(node.value.value, seen)
            index = node.slice
            if (
                base is None
                or not isinstance(index, ast.Constant)
                or isinstance(index.value, bool)
                or not isinstance(index.value, int)
                or not -len(base.parents) <= index.value < len(base.parents)
            ):
                return None
            return base.parents[index.value]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            left = self.path_of(node.left, seen)
            right = self.path_of(node.right, seen)
            return left / right if left is not None and right is not None else None
        if isinstance(node, ast.Call) and not node.keywords:
            func = node.func
            if isinstance(func, ast.Name) and func.id in ("Path", "str") and len(node.args) == 1:
                return self.path_of(node.args[0], seen)
            owner = func.value if isinstance(func, ast.Attribute) else None
            is_os_path = (
                isinstance(owner, ast.Attribute)
                and isinstance(owner.value, ast.Name)
                and owner.value.id == "os"
                and owner.attr == "path"
            )
            if is_os_path and func.attr in ("abspath", "dirname", "normpath", "join"):
                parts = [self.path_of(arg, seen) for arg in node.args]
                if not parts or any(part is None for part in parts):
                    return None
                if func.attr == "join":
                    joined = parts[0]
                    for part in parts[1:]:
                        joined = part if part.is_absolute() else joined / part
                    return joined
                return parts[0].parent if func.attr == "dirname" else parts[0]
            if isinstance(func, ast.Attribute) and func.attr == "resolve" and not node.args:
                return self.path_of(func.value, seen)
        return None


class Checker:
    def __init__(self, root: Path, files: list[Path]):
        self.root = root
        self.infos: dict[Path, Module | None] = {}
        self.problems: list[tuple[str, int, str]] = []
        self.checked = 0
        self._located: dict[tuple[Path, int, str | None], Path | None] = {}
        for path in files:
            rel = path.relative_to(root).as_posix()
            try:
                tree = ast.parse(path.read_bytes(), filename=rel)
            except (SyntaxError, ValueError, OSError) as e:
                self.problems.append((rel, 0, f"cannot parse: {e}"))
                self.infos[path] = None
            else:
                self.infos[path] = Module(path, rel, tree)

    def run(self) -> list[str]:
        for info in self.infos.values():
            if info is not None:
                self.visit(info, info.tree, [])
        self.problems.sort()
        return [f"{rel}:{line}: {msg}" if line else f"{rel}: {msg}" for rel, line, msg in self.problems]

    def visit(self, mod: Module, scope: ast.AST, enclosing: list[tuple[frozenset[str], bool]]) -> None:
        """Check every call executing in ``scope``. ``enclosing`` lists the
        function and class scopes around it, innermost last; a class body is
        on the stack only for code directly in it."""
        is_class = isinstance(scope, ast.ClassDef)
        is_scope = not isinstance(scope, ast.Module)
        bound = mod.bound(scope) if is_scope else frozenset()
        stack = enclosing + [(bound, is_class)] if is_scope else enclosing
        for node in scope_own_nodes(scope):
            if isinstance(node, ast.Call):
                self.check_call(mod, node, stack)
            elif isinstance(node, SCOPES):
                inner = stack
                if isinstance(node, CALLABLES):
                    # a function or lambda cannot see the class body around it
                    inner = list(stack)
                    while inner and inner[-1][1]:
                        inner.pop()
                self.visit(mod, node, inner)

    # -- target resolution -------------------------------------------------

    def locate(self, mod: Module, level: int, dotted: str | None) -> Path | None:
        """The one file an import names, or None when that is not certain."""
        key = (mod.path, level, dotted)
        if key in self._located:
            return self._located[key]
        found = self._locate(mod, level, dotted)
        self._located[key] = found
        return found

    def _locate(self, mod: Module, level: int, dotted: str | None) -> Path | None:
        scan_root = self.root / mod.rel.split("/")[0]
        if level:
            directory = mod.path.parent
            for _ in range(level - 1):
                if directory == scan_root:
                    return None
                directory = directory.parent
            if scan_root not in directory.parents:
                return None
            directories = [directory]
        else:
            # A file's own directory is on sys.path when it is run or imported
            # on its own (a script, a test module); inside a package only an
            # explicit sys.path entry puts it there.
            own = mod.path.parent
            directories = ([] if (own / "__init__.py").is_file() else [own]) + mod.search_dirs()
        parts = dotted.split(".") if dotted else []
        found: list[Path] = []
        for directory in directories:
            current = directory
            for part in parts[:-1]:
                if (current / part / "__init__.py").is_file():
                    current /= part
                else:
                    current = None
                    break
            if current is None:
                continue
            if parts:
                package = current / parts[-1] / "__init__.py"
                plain = current / f"{parts[-1]}.py"
                hit = package if package.is_file() else plain if plain.is_file() else None
            else:
                init = current / "__init__.py"
                hit = init if init.is_file() else None
            if hit is not None and (level or hit != mod.path) and hit not in found:
                found.append(hit)
        return found[0] if len(found) == 1 else None

    def definitions(self, mod: Module, name: str) -> list[Signature] | None:
        """Signatures a bare-name call of ``name`` resolves to in ``mod``, or
        None when that is not known with certainty."""
        kind = mod.bindings.get(name)
        if kind == {"def"}:
            return mod.signatures[name]
        if kind == {"import"}:
            target = mod.imports[name]
            if target.name is not None:
                owner = self.infos.get(self.locate(mod, target.level, target.module))
                if owner is not None and owner.bindings.get(target.name) == {"def"}:
                    return owner.signatures[target.name]
        return None

    def attribute_definitions(self, mod: Module, base: str, attr: str) -> list[Signature] | None:
        """Signatures ``base.attr(...)`` resolves to, for an import alias."""
        if mod.bindings.get(base) != {"import"}:
            return None
        target = mod.imports[base]
        owner = self.infos.get(self.locate(mod, target.level, target.module))
        if owner is None:
            return None
        if target.name is not None:
            # `from pkg import name`: the alias is a submodule of a package.
            if owner.path.name != "__init__.py" or target.name in owner.bindings:
                return None
            package = owner.path.parent
            sub = package / target.name / "__init__.py"
            owner = self.infos.get(sub if sub.is_file() else package / f"{target.name}.py")
            if owner is None:
                return None
        return owner.signatures[attr] if owner.bindings.get(attr) == {"def"} else None

    # -- call checking -----------------------------------------------------

    def check_call(self, mod: Module, call: ast.Call, stack: list[tuple[frozenset[str], bool]]) -> None:
        func = call.func
        if isinstance(func, ast.Name):
            if any(func.id in names for names, _ in stack):
                return
            signatures = self.definitions(mod, func.id)
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            if any(func.value.id in names for names, _ in stack):
                return
            signatures = self.attribute_definitions(mod, func.value.id, func.attr)
        else:
            return
        if signatures is None:
            return
        self.checked += 1
        mismatches = signatures[0].mismatches(call)
        if not mismatches or any(not sig.mismatches(call) for sig in signatures):
            return
        text = ast.unparse(call)
        if len(text) > MAX_CALL_TEXT:
            text = text[: MAX_CALL_TEXT - 1] + "…"
        where = ", ".join(dict.fromkeys(sig.where for sig in signatures))
        self.problems.append((mod.rel, call.lineno, f"{text}: {'; '.join(mismatches)} (defined at {where})"))


def find_modules(root: Path, roots: tuple[str, ...] = ROOTS) -> list[Path]:
    files: list[Path] = []
    for name in roots:
        base = root / name
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            if not any(part in SKIP_DIRS for part in path.relative_to(base).parts[:-1]):
                files.append(path)
    return files


def check_files(root: Path, files: list[Path]) -> list[str]:
    return Checker(root, files).run()


def check(root: Path, roots: tuple[str, ...] = ROOTS) -> list[str]:
    return check_files(root, find_modules(root, roots))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = ap.parse_args(argv)
    if not args.root.is_dir():
        print(f"check_call_signatures: no such root: {args.root}", file=sys.stderr)
        return 2
    files = find_modules(args.root)
    if not files:
        print(f"check_call_signatures: no Python modules under {', '.join(ROOTS)} in {args.root}", file=sys.stderr)
        return 2
    checker = Checker(args.root, files)
    problems = checker.run()
    for p in problems:
        print(f"FAIL {p}")
    if problems:
        print(
            f"call signatures: {len(problems)} problem(s) in {len(files)} modules. "
            "A definition and one of its call sites changed in different PRs? "
            "See docs/ci-merge-policy.md."
        )
        return 1
    print(f"call signatures OK ({len(files)} modules, {checker.checked} resolved calls)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
