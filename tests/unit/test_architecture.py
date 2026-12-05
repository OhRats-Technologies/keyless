"""Architecture guards for `src/keyless`.

Three contracts are enforced here, all mechanically:

1. Direct imports point *down* the tier list. A module may import from its own
   tier or lower, never higher. Relative imports are resolved to their absolute
   `keyless.*` module, and imports inside functions count: a deferred upward
   import is still an upward dependency.
2. No module exceeds 800 lines. The refactor guideline is 300-500; 800 is the
   hard backstop for files nobody got to yet.
3. No import cycle between top-level packages.

Known debt is recorded in `ALLOWLIST_EDGES`, `ALLOWLIST_CYCLES` and
`ALLOWLIST_OVERSIZE` with the reason and the owning slice. Entries that stop
matching are ignored rather than failing, so parallel refactor branches can
delete or split the offending code and leave a stale allowlist line behind for
the lead to remove.
"""

from __future__ import annotations

import ast
import random
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
PACKAGE = SRC / "keyless"

# Lower tier may be imported by higher tiers; a higher tier may never be
# imported by a lower one.
TIERS: dict[str, int] = {
    "config": 0,
    "platform": 1,
    "input": 1,
    "gaze": 2,
    "voice": 2,
    "models": 2,
    "vision": 2,
    "targeting": 2,
    "routing": 3,
    "browser": 3,
    "ipc": 4,
    "web": 4,
    "daemon": 5,
    "main": 6,
    "cli": 6,
}

# `core`, `diagnostics` and `updater` are not placed by the refactor brief.
# They are checked for cycles but their tier is unspecified, so import
# direction through them is left to those slices.
UNTIERED = frozenset({"core", "diagnostics", "updater"})

MAX_MODULE_LINES = 800

# (importer module, imported module) -> why the edge is tolerated today.
ALLOWLIST_EDGES: dict[tuple[str, str], str] = {
}

# Package edges whose removal makes the package graph acyclic. Prefer fixing
# the import over adding a line here; each entry is a real cycle participant.
ALLOWLIST_CYCLES: dict[tuple[str, str], str] = {
}

# Files over the 800-line backstop today, with the slice that splits them.
ALLOWLIST_OVERSIZE: dict[str, str] = {
}


@dataclass(frozen=True)
class _Module:
    name: str
    is_package: bool
    tree: ast.Module


@lru_cache(maxsize=1)
def _modules() -> tuple[_Module, ...]:
    return tuple(
        _Module(
            name=_module_name(path),
            is_package=path.name == "__init__.py",
            tree=ast.parse(path.read_text(encoding="utf-8"), filename=str(path)),
        )
        for path in sorted(PACKAGE.rglob("*.py"))
    )


def _module_name(path: Path) -> str:
    parts = list(path.relative_to(SRC).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


@lru_cache(maxsize=1)
def _known() -> tuple[frozenset[str], frozenset[str]]:
    modules = frozenset(module.name for module in _modules())
    packages = frozenset(module.name for module in _modules() if module.is_package)
    return modules, packages


def _resolve(package: str, node: ast.Import | ast.ImportFrom) -> set[str]:
    """Absolute `keyless.*` modules imported by one import statement."""
    if isinstance(node, ast.Import):
        return {
            alias.name
            for alias in node.names
            if alias.name == "keyless" or alias.name.startswith("keyless.")
        }

    if node.level:
        parts = package.split(".") if package else []
        drop = node.level - 1
        if drop >= len(parts):
            return set()
        module = ".".join(parts[: len(parts) - drop])
        if node.module:
            module = f"{module}.{node.module}" if module else node.module
    else:
        module = node.module or ""

    if module != "keyless" and not module.startswith("keyless."):
        return set()

    modules, packages = _known()
    imported = {module}
    for alias in node.names:
        if alias.name == "*":
            continue
        candidate = f"{module}.{alias.name}"
        if candidate in modules or candidate in packages:
            imported.add(candidate)
    return imported


def _deepest_known(name: str) -> str | None:
    modules, packages = _known()
    parts = name.split(".")
    for size in range(len(parts), 1, -1):
        candidate = ".".join(parts[:size])
        if candidate in modules or candidate in packages:
            return candidate
    return None


@lru_cache(maxsize=1)
def _import_edges() -> frozenset[tuple[str, str]]:
    edges: set[tuple[str, str]] = set()
    for module in _modules():
        package = module.name if module.is_package else module.name.rpartition(".")[0]
        for node in ast.walk(module.tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            for imported in _resolve(package, node):
                target = _deepest_known(imported)
                if target is None or target == module.name:
                    continue
                edges.add((module.name, target))
    return frozenset(edges)


def _tier(module: str) -> int | None:
    parts = module.split(".")
    if len(parts) < 2 or parts[1] in UNTIERED:
        return None
    return TIERS.get(parts[1])


def _package(module: str) -> str | None:
    parts = module.split(".")
    if len(parts) < 2:
        return None
    candidate = parts[1]
    if (PACKAGE / candidate / "__init__.py").is_file():
        return candidate
    return None


def _format_edges(edges: Iterable[tuple[str, str]]) -> str:
    return "\n".join(f"  {importer} -> {target}" for importer, target in sorted(set(edges)))


def test_imports_may_only_point_down_the_tier_stack() -> None:
    violations = []
    for importer, target in _import_edges():
        importer_tier, target_tier = _tier(importer), _tier(target)
        if importer_tier is None or target_tier is None:
            continue
        if target_tier > importer_tier and (importer, target) not in ALLOWLIST_EDGES:
            violations.append((importer, target, importer_tier, target_tier))

    assert not violations, (
        f"{len(violations)} import(s) point at a higher tier. Move the dependency down, "
        "or add the exact edge to ALLOWLIST_EDGES with a reason and owning slice:\n"
        + "\n".join(
            f"  {importer} -> {target}  (tier {importer_tier} -> {target_tier})"
            for importer, target, importer_tier, target_tier in violations
        )
    )


def test_no_module_exceeds_the_hard_line_budget() -> None:
    offenders = []
    for path in sorted(PACKAGE.rglob("*.py")):
        relative = path.relative_to(SRC).as_posix()
        lines = len(path.read_text(encoding="utf-8").splitlines())
        if lines > MAX_MODULE_LINES and relative not in ALLOWLIST_OVERSIZE:
            offenders.append((relative, lines))

    assert not offenders, (
        f"module(s) over the {MAX_MODULE_LINES}-line backstop. Split by "
        "responsibility, or list the file in ALLOWLIST_OVERSIZE with a reason:\n"
        + "\n".join(f"  {path}: {lines} lines" for path, lines in offenders)
    )


def test_no_import_cycles_between_top_level_packages() -> None:
    graph: dict[str, set[str]] = {}
    for importer, target in _import_edges():
        source, sink = _package(importer), _package(target)
        if source is None or sink is None or source == sink:
            continue
        graph.setdefault(source, set()).add(sink)
        graph.setdefault(sink, set())

    for source, sink in ALLOWLIST_CYCLES:
        graph.get(source, set()).discard(sink)

    components = [component for component in _strongly_connected(graph) if len(component) > 1]
    assert not components, (
        "import cycle(s) between top-level packages. Break an edge, or add the exact "
        "(importer package, imported package) pair to ALLOWLIST_CYCLES:\n"
        + "\n\n".join(_describe_component(graph, component) for component in components)
    )


def _strongly_connected(graph: dict[str, set[str]]) -> list[list[str]]:
    index: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    components: list[list[str]] = []
    counter = 0

    def visit(node: str) -> None:
        nonlocal counter
        index[node] = lowlink[node] = counter
        counter += 1
        stack.append(node)
        on_stack.add(node)
        for neighbour in graph.get(node, ()):
            if neighbour not in index:
                visit(neighbour)
                lowlink[node] = min(lowlink[node], lowlink[neighbour])
            elif neighbour in on_stack:
                lowlink[node] = min(lowlink[node], index[neighbour])
        if lowlink[node] == index[node]:
            component = []
            while True:
                member = stack.pop()
                on_stack.discard(member)
                component.append(member)
                if member == node:
                    break
            components.append(sorted(component))

    for node in sorted(graph):
        if node not in index:
            visit(node)
    return components


def _describe_component(graph: dict[str, set[str]], component: list[str]) -> str:
    members = set(component)
    edges = [
        (source, sink)
        for source in component
        for sink in graph.get(source, ())
        if sink in members
    ]
    return "  cycle through " + ", ".join(component) + ":\n" + _format_edges(edges)


def test_fake_clock_and_seeded_rng_are_deterministic(fake_clock, seeded_rng) -> None:
    assert fake_clock.now() == 0.0
    fake_clock.sleep(2.5)
    assert fake_clock.monotonic() == 2.5
    assert fake_clock.time() == 2.5
    with pytest.raises(ValueError):
        fake_clock.advance(-1)

    expected = random.Random(0)
    assert [seeded_rng.random() for _ in range(3)] == [expected.random() for _ in range(3)]
