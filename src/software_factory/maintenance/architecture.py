"""Pinned decision records and static Python dependency boundaries."""

import ast
import hashlib
import re

from pydantic import Field, model_validator

from ..models import Model, Text

SECTIONS = (
    "Problem and justification",
    "Current architecture",
    "Proposed architecture",
    "Alternatives",
    "Dependencies",
    "Invariants",
    "Verification",
    "Compatibility and rollback",
    "Limitations",
)


class Boundary(Model):
    source: Text
    decision: Text
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    forbidden: list[Text] = Field(default_factory=list, max_length=32)
    diagram: Text | None = None
    component: Text | None = None
    relationships: dict[Text, Text] = Field(default_factory=dict, max_length=32)

    @model_validator(mode="after")
    def paths(self):
        paths = [(self.source, ".py"), (self.decision, ".md")]
        group = self.diagram, self.component, self.relationships
        if any(group):
            if not all(group):
                raise ValueError("Map diagram, component and relationships together")
            if self.diagram == self.decision:
                raise ValueError(
                    "Keep approved decisions separate from living diagrams"
                )
            paths.append((self.diagram, ".md"))
            self._validate_nodes()
        elif not self.forbidden:
            raise ValueError("Specify forbidden imports or tracked relationships")
        for name, suffix in paths:
            if (
                not name.endswith(suffix)
                or not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*", name)
                or set(name.split("/")) & {".", "..", ".git"}
            ):
                raise ValueError("Use exact repository paths")
        return self

    def _validate_nodes(self):
        for node in (self.component, *self.relationships.values()):
            if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,63}", node):
                raise ValueError("Use simple Mermaid node identifiers")
        for module in self.relationships:
            if not all(p.isidentifier() for p in module.lstrip(".").split(".")):
                raise ValueError("Map literal Python module prefixes")


def _imports(text, gaps):
    if not text:
        return
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        gaps.add("python_parse")
        return
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            prefix = ""
            if isinstance(node, ast.ImportFrom):
                prefix = "." * node.level + (node.module + "." if node.module else "")
            for alias in node.names:
                yield prefix + alias.name, node.lineno


def _matches(module, prefix):
    return module == prefix or module.startswith(prefix + ".")


def check(files, boundaries, finding, gaps):
    for rule in boundaries:
        text = files.get(rule.decision) or ""
        digest = hashlib.sha256(text.encode()).hexdigest()
        sections = {
            part.partition("\n")[0]
            for part in re.split(r"^## ", text, flags=re.M)[1:]
            if part.partition("\n")[2].strip()
        }
        if digest != rule.sha256 or set(SECTIONS) - sections:
            finding("ARCH_DESIGN", rule.decision, 1, rule.source, after=digest)
        if not files.get(rule.source):
            gaps.add("missing_architecture_source")
            continue
        for module, line in _imports(files[rule.source], gaps):
            for forbidden in rule.forbidden:
                if _matches(module, forbidden):
                    finding(
                        "ARCH_IMPORT", rule.source, line, module, decision=rule.decision
                    )


_NODE = r"([A-Za-z_]\w*)(?:\[[^\]]*\]|\([^)]*\)|\{[^}]*\})?"
_EDGE = re.compile(_NODE + r"\s*-->\s*(?:\|[^|]*\|\s*)?" + _NODE + r";?")
_REASON = re.compile(r"(\w+)\s+(->|-/->)\s+(\w+):\s*(.*)")


def _fence(lines, fence):
    block = []
    for line, raw in lines:
        content = raw.strip()
        if content == fence:
            return block
        if content:
            block.append((line, content))
    return []


def visible_guide(text):
    """Ignore HTML comments without changing evidence line numbers or pinned bytes."""
    return re.sub(
        r"<!--.*?(?:-->|\Z)", lambda m: "\n" * m[0].count("\n"), text, flags=re.S
    )


def _markdown(text):
    """Yield prose lines and complete Mermaid fences, not examples inside code."""
    lines = enumerate(visible_guide(text).splitlines(), 1)
    for line, raw in lines:
        if match := re.match(r" {0,3}(`{3,}|~{3,})(.*)", raw):
            fence, language = match.groups()
            block = _fence(lines, fence)
            if language.strip() == "mermaid" and block:
                yield None, block
        elif not raw.startswith(("    ", "\t")):
            yield line, raw.strip()


def _documentation(text):
    edges, reasons, unsupported = {}, {}, []
    valid = False
    for line, content in _markdown(text or ""):
        if line is None:
            if not re.fullmatch(
                r"(?:flowchart|graph) (?:TD|TB|LR|RL|BT);?", content[0][1]
            ):
                continue
            valid = True
            for n, statement in content[1:]:
                if match := _EDGE.fullmatch(statement):
                    edges[match.groups()] = n
                elif not statement.startswith("%%"):
                    unsupported.append(set(re.findall(r"\w+", statement)))
        elif match := _REASON.fullmatch(content):
            start, arrow, end, reason = match.groups()
            words = frozenset(re.findall(r"[^\W\d_]+", reason.casefold()))
            reasons.setdefault((start, end), []).append((arrow, words, line))
    return valid, edges, reasons, unsupported


def _record(current, gaps, rule, path, line, symbol, action):
    if len(current) >= 2000:
        gaps.add("finding_limit")
        return
    current[rule, path, symbol] = dict(
        rule=rule,
        path=path,
        line=line,
        symbol=symbol,
        severity="warning",
        action=action,
    )


def _rationale(entries, arrow, previous):
    if not entries:
        return arrow == "-/->" and previous is None
    if len(entries) != 1:
        return False
    direction, words, _ = entries[0]
    return (
        direction == arrow
        and len(words) >= 3
        and not words.intersection({"todo", "tbd"})
        and all(words != old for _, old, _ in previous or [])
    )


def _relationship(rule, target, previous, locations, docs, prior_docs, current, gaps):
    edge = rule.component, target
    valid, edges, reasons, unsupported = docs
    diagram_ok = valid and (edge in edges) == bool(locations)
    if any(set(edge) <= tokens for tokens in unsupported):
        diagram_ok = False
        gaps.add("unsupported_diagram_edge")
    if locations:
        arrow, change, delta = "->", "present", "added"
        action = "Add the directed Mermaid edge."
    else:
        arrow, change, delta = "-/->", "absent", "removed"
        action = "Remove the edge. Preserve the flowchart."
    symbol = f"{rule.component} {arrow} {target}"
    entries = reasons.get(edge, [])
    prior_entries = None
    if prior_docs is not None and bool(previous) != bool(locations):
        change = delta
        _, old_edges, old_reasons, _ = prior_docs
        diagram_ok &= (edge in old_edges) != (edge in edges)
        prior_entries = old_reasons.get(edge, [])
    rationale_ok = _rationale(entries, arrow, prior_entries)
    if not diagram_ok:
        _record(
            current,
            gaps,
            "ARCH_DIAGRAM",
            rule.diagram,
            edges.get(edge, 1),
            symbol,
            action,
        )
    if not rationale_ok:
        _record(
            current,
            gaps,
            "ARCH_RATIONALE",
            rule.diagram,
            entries[0][2] if entries else 1,
            symbol,
            f"Explain this specific relationship outside the fence: {symbol}: <reason>.",
        )
    return dict(
        source=rule.source,
        component=rule.component,
        target=target,
        decision=rule.decision,
        diagram=rule.diagram,
        change=change,
        before=previous,
        after=locations,
        diagram_status="consistent" if diagram_ok else "update_required",
        rationale_status="consistent" if rationale_ok else "update_required",
    )


def _locations(modules, prefixes, gaps):
    locations = []
    for module, line in modules.items():
        if any(_matches(module, prefix) for prefix in prefixes):
            if len(locations) >= 100 or len(module) > 180:
                gaps.add("architecture_evidence_limit")
                break
            locations.append(dict(module=module, line=line))
    return locations


def _relationships(rule, before, after, old, new, current, gaps):
    docs = _documentation(after.get(rule.diagram))
    prior = _documentation(before.get(rule.diagram)) if before is not None else None
    groups = {}
    for prefix, target in rule.relationships.items():
        groups.setdefault(target, []).append(prefix)
    for target, prefixes in sorted(groups.items()):
        previous = _locations(old, prefixes, gaps)
        locations = _locations(new, prefixes, gaps)
        yield _relationship(
            rule, target, previous, locations, docs, prior, current, gaps
        )


def _other_imports(path, old, new, rows, imports, gaps):
    tracked = {
        loc["module"]
        for row in rows
        if row["change"] in ("added", "removed")
        for loc in row["before"] + row["after"]
    }
    for module in sorted((old.keys() ^ new.keys()) - tracked):
        if len(imports) >= 2000 or len(module) > 180:
            gaps.add("architecture_evidence_limit")
            break
        imports.append(
            dict(
                source=path,
                module=module,
                line=new.get(module, old.get(module)),
                change="added" if module in new else "removed",
            )
        )


def _summary(before, relationships, imports, gaps):
    if gaps:
        return "unverified", "Incomplete evidence prevents a static conclusion."
    if before is None:
        return "assessment", "Checked direct imports against the selected revision."
    if any(row["change"] in ("added", "removed") for row in relationships):
        return "relationship_change", "A configured direct dependency changed."
    if imports:
        return "dependency_review", "Other direct imports changed. Review their effect."
    if any(
        "update_required" in (row["diagram_status"], row["rationale_status"])
        for row in relationships
    ):
        return (
            "dependency_review",
            "Documentation differs from the configured dependencies.",
        )
    return "no_update_required", "No direct Python import relationship changed."


def _affected(before, after, boundaries):
    if before is None:
        return boundaries
    return [
        b
        for b in boundaries
        if any(
            before.get(path) != after.get(path)
            for path in (b.source, b.decision, b.diagram)
        )
    ]


def _sources(before, after, boundaries):
    paths = {b.source for b in boundaries}
    if before is not None:
        paths.update(
            p
            for p in before.keys() | after.keys()
            if p.endswith(".py") and before.get(p) != after.get(p)
        )
    return sorted(paths)


def impact(before, after, boundaries, current, gaps):
    """Compare approved literal import groups. Static evidence cannot prove behavior."""
    relevant = _affected(before, after, boundaries)
    imports, relationships = [], []
    base = before or {}
    for path in _sources(before, after, boundaries):
        old = dict(_imports(base.get(path, ""), gaps))
        new = dict(_imports(after.get(path, ""), gaps))
        rows = []
        for rule in boundaries:
            if rule.source == path and rule.diagram:
                rows.extend(
                    _relationships(rule, before, after, old, new, current, gaps)
                )
        relationships.extend(rows)
        if before is not None:
            _other_imports(path, old, new, rows, imports, gaps)
    status, reason = _summary(before, relationships, imports, gaps)
    return dict(
        affected=sorted({b.source for b in relevant}),
        decisions=sorted({b.decision for b in relevant}),
        diagrams=sorted({b.diagram for b in relevant if b.diagram}),
        relationships=relationships,
        imports=imports,
        impact=status,
        reason=reason,
        semantic_review=[
            "runtime behavior",
            "data flow",
            "trust boundaries",
            "dynamic and transitive dependencies",
        ],
    )


def scope(paths, patch=None):
    dependencies = patch is not None and bool(
        re.search(rb"^[+-]\s*(?:import |from |require\(|export )", patch, re.M)
    )

    return dict(
        version=1,
        assessment="inferred",
        impact="dependency_review"
        if dependencies
        else "documentation"
        if paths and all(p.endswith(".md") for p in paths)
        else "inspect_diff",
        conformance="unverified",
    )
