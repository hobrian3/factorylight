"""Static documentation evidence from Git snapshots. Never import target modules."""

import ast
import re

from . import architecture, rules

_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
_ROW = re.compile(r"^\| `([^`]+)` \| `([^`]*)` \|")


def _nodes(files, path, gaps):
    text = files.get(path)
    if text is None:
        return {}
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        gaps.add("python_parse")
        return {}
    nodes = {}
    stack = [(tree, "")]
    while stack:
        parent, prefix = stack.pop()
        for child in ast.iter_child_nodes(parent):
            if isinstance(child, (*_FUNCTION, ast.ClassDef)):
                symbol = prefix + child.name
                if parent is tree or _command(child) is not None:
                    nodes[symbol] = child
                stack.append((child, symbol + "."))
            elif isinstance(child, ast.stmt):
                stack.append((child, prefix))
    return nodes


def _command(node):
    """Return the literal command leaf, None for no registration, '' for dynamic."""
    if not isinstance(node, _FUNCTION):
        return None
    calls = [
        d
        for d in node.decorator_list
        if isinstance(d, ast.Call) and getattr(d.func, "attr", "") == "command"
    ]
    if not calls:
        return None
    if len(calls) != 1 or any(k.arg is None for k in calls[0].keywords):
        return ""
    call = calls[0]
    names = call.args + [k.value for k in call.keywords if k.arg == "name"]
    if not names:
        return node.name.lower().replace("_", "-")
    if (
        len(names) == 1
        and isinstance(names[0], ast.Constant)
        and isinstance(names[0].value, str)
    ):
        return names[0].value
    return ""


def _fields(node):
    if not isinstance(node, ast.ClassDef):
        return {}
    return {
        n.target.id: n
        for n in node.body
        if isinstance(n, ast.AnnAssign)
        and isinstance(n.target, ast.Name)
        and not n.target.id.startswith("_")
    }


def _positionals(node):
    """Compare the part of a command signature omitted by option_surface."""
    if not isinstance(node, _FUNCTION):
        return []
    args = node.args
    # option_surface does not inspect positional-only parameters or defaults.
    result = [ast.dump(arg) for arg in args.posonlyargs]
    offset = len(args.args) - len(args.defaults)
    if offset < 0:
        result.extend(ast.dump(default) for default in args.defaults[:-offset])
    if args.posonlyargs:
        result.append("/")
    for arg in args.args[: max(0, offset)]:
        if arg.annotation and any(
            isinstance(part, ast.Call)
            and getattr(part.func, "attr", getattr(part.func, "id", "")) == "Option"
            for part in ast.walk(arg.annotation)
        ):
            continue
        result.append(ast.dump(arg))
    return result


def _constraints(node):
    """Retain per-argument type and Option constraints, not the checked default."""
    if not isinstance(node, _FUNCTION):
        return {}
    args = node.args
    offset = len(args.args) - len(args.defaults)
    constraints = {}
    for i, arg in enumerate(args.args):
        default = args.defaults[i - offset] if i >= offset else None
        keywords = default.keywords if isinstance(default, ast.Call) else ()
        constraints[arg.arg] = (
            ast.dump(arg),
            sorted(ast.dump(k) for k in keywords if k.arg not in ("default", "help")),
        )
    return constraints


def _setting_constraints(field):
    """Compare validation separately from the literal default in the guide."""
    value = field.value
    keywords = value.keywords if isinstance(value, ast.Call) else ()
    return ast.dump(field.annotation), sorted(
        ast.dump(k) for k in keywords if k.arg != "default"
    )


def _changed_settings(previous, node, settings):
    old, new = _fields(previous), _fields(node)
    return any(
        _setting_constraints(old[name]) != _setting_constraints(new[name])
        for name in old.keys() & new.keys() & set(settings)
    )


def _unsupported_change(previous, node):
    if _positionals(previous) != _positionals(node):
        return True
    old, new = _constraints(previous), _constraints(node)
    return any(old[name] != new[name] for name in old.keys() & new.keys())


def _dynamic_options(node):
    return any(
        isinstance(part, ast.Call)
        and getattr(part.func, "attr", getattr(part.func, "id", "")) == "Option"
        and any(
            k.arg in (None, "callback", "parser", "default_factory")
            for k in part.keywords
        )
        for part in ast.walk(node.args)
    )


def _record(current, gaps, rule, path, line, symbol):
    key = (rule, path, symbol)
    if key in current:
        return
    if not symbol.isprintable() or len(symbol) > 180:
        gaps.add("unsupported_reference")
    elif len(current) >= 2000:
        gaps.add("finding_limit")
    else:
        current[key] = dict(
            rule=rule,
            path=path,
            line=line,
            symbol=symbol,
            severity="warning",
            action=rules.ACTIONS[rule],
        )


def command_lines(text):
    """Join simple shell continuations and retain the first physical line."""
    lines = enumerate(text.splitlines(), 1)
    for line, content in lines:
        parts = []
        while content.endswith("\\"):
            parts.append(content[:-1])
            _, content = next(lines, (None, ""))
        yield line, "".join([*parts, content])


def command_flags(cmd, content):
    name = r"\s+".join(map(re.escape, cmd.split()))
    for args in re.findall(
        r"(?:^\s*(?:\$ )?|`|(?:&&|;|\|)\s*)" + name + r"(?=\s|`|$)([^`|;&]*)", content
    ):
        args = re.split(r"\s#|\s--\s", args, maxsplit=1)[0]
        yield [
            f for f in re.findall(r"(?<!\S)--[a-z][a-z0-9-]*", args) if f != "--help"
        ]


def _evidence(item, after, current, gaps, values, removed):
    """Only the authoritative guide must contain every default and the command."""
    cmd = item.command
    keys = set(values or {})
    if not cmd:
        keys.update(f"{item.symbol}.{field}" for field in item.settings)
    evidence = []
    for path in [item.guide, *item.related]:
        text = after.get(path)
        if text is None:
            _record(current, gaps, "DOC_GUIDE", path, 1, item.symbol)
            continue
        text = architecture.visible_guide(text)
        for line, content in enumerate(text.splitlines(), 1):
            row = _ROW.match(content)
            if row and row[1] in keys:
                if values is not None and row[1] not in values:
                    _record(current, gaps, "DOC_CONFIG", path, line, row[1])
                elif values is not None and row[2] != values[row[1]]:
                    _record(current, gaps, "DOC_DEFAULT", path, line, row[1])
                elif len(evidence) < 32:
                    evidence.append(dict(path=path, line=line, rule="DOC_DEFAULT"))
        if not cmd:
            continue
        for line, content in command_lines(text):
            for flags in command_flags(cmd, content):
                if removed:
                    _record(current, gaps, "DOC_COMMAND", path, line, cmd)
                    continue
                if len(evidence) < 32:
                    evidence.append(dict(path=path, line=line, rule="DOC_COMMAND"))
                if values is None or path == item.guide:
                    continue
                for flag in flags:
                    key = f"{cmd} {flag}"
                    if key not in values:
                        _record(current, gaps, "DOC_OPTION", path, line, key)
    errors = []
    for rule, path, symbol in current:
        if path not in (item.source, item.guide, *item.related):
            continue
        if (
            rule in ("DOC_GUIDE", "DOC_CONFIG", "DOC_COMMAND")
            and symbol in (item.symbol, cmd)
            or rule in ("DOC_DEFAULT", "DOC_CONFIG")
            and symbol in keys
            or rule == "DOC_OPTION"
            and cmd
            and symbol.startswith(cmd + " --")
        ):
            errors.append(
                dict(path=path, line=current[rule, path, symbol]["line"], rule=rule)
            )
    return errors, evidence


def _decision(
    source,
    symbol,
    previous,
    node,
    status,
    reason,
    *,
    guide=None,
    command=None,
    evidence=None,
):
    return dict(
        source=source,
        symbol=symbol,
        line=getattr(node, "lineno", None),
        before_line=getattr(previous, "lineno", None),
        guide=guide,
        command=command,
        status=status,
        reason=reason,
        evidence=(evidence or [])[:32],
    )


def _mapped(item, before, after, previous, node, prior, values, current, gaps):
    cmd = item.command
    old, new = _command(previous), _command(node)
    removed = bool(
        cmd
        and (
            node is None or old and new is None or new and new != cmd.rsplit(" ", 1)[-1]
        )
    )
    if item.source in after and after[item.source] is None:
        gaps.add("missing_source")
        return _decision(
            item.source,
            item.symbol,
            previous,
            node,
            "unverified",
            "missing_source",
            guide=item.guide,
            command=cmd,
        )
    if removed and node:
        _record(current, gaps, "DOC_COMMAND", item.source, node.lineno, item.symbol)
    unsupported = node is not None and (
        new == ""
        or values is None
        and after.get(item.guide) is not None
        or cmd
        and isinstance(node, _FUNCTION)
        and (
            _dynamic_options(node)
            or before is not None
            and not removed
            and _unsupported_change(previous, node)
        )
        or item.settings
        and previous is not None
        and _changed_settings(previous, node, item.settings)
    )
    if unsupported:
        gaps.add("unsupported_interface")
        return _decision(
            item.source,
            item.symbol,
            previous,
            node,
            "unverified",
            "unsupported_interface",
            guide=item.guide,
            command=cmd,
        )
    errors, evidence = _evidence(item, after, current, gaps, values, removed)
    if errors:
        status, reason = "update_required", "documentation_drift"
    elif node is None:
        status, reason = "unverified", "missing_source"
    elif cmd and before is None and new is None:
        # A plain mapped function may register elsewhere. A full scan has no
        # previous decorator to prove removal or confirm the command name.
        status, reason = "unverified", "unsupported_registration"
    elif before is not None and prior != values:
        status, reason = "updated", "guide_and_reference_match"
    else:
        status, reason = (
            "no_update_required",
            "reference_matches" if before is None else "unchanged_surface",
        )
    return _decision(
        item.source,
        item.symbol,
        previous,
        node,
        status,
        reason,
        guide=item.guide,
        command=cmd,
        evidence=errors or evidence,
    )


def impact(
    before,
    after,
    config,
    current,
    gaps,
    surface_before,
    surface_after,
    *,
    mapped_only=False,
):
    """Use mapped_only for the baseline finding index, not the reported scan."""
    base = before or {}
    mapped = {(item.source, item.symbol): item for item in config.interfaces}
    paths = {p for p, _ in mapped}
    if not mapped_only:
        paths.update(
            p
            for p in base.keys() | after.keys()
            if p.endswith(".py") and base.get(p) != after.get(p)
        )
    decisions = []

    def add(row):
        if len(decisions) >= 2000:
            gaps.add("finding_limit")
        elif any(
            len(s) > 180 or not s.isprintable()
            for s in (row["symbol"], row["command"] or "")
        ):
            gaps.add("unsupported_reference")
        else:
            decisions.append(row)

    for path in sorted(paths):
        old = _nodes(base, path, gaps)
        new = _nodes(after, path, gaps)
        symbols = {s for p, s in mapped if p == path}
        if not mapped_only:
            symbols.update(old, new)
        for symbol in sorted(symbols):
            key = path, symbol
            previous, node = old.get(symbol), new.get(symbol)
            item = mapped.get(key)
            if item:
                if (
                    before is None
                    and not mapped_only
                    and "DOC_COMMAND" in config.enforce
                    and item.command
                    and isinstance(node, _FUNCTION)
                    and _command(node) is None
                ):
                    _record(current, gaps, "DOC_COMMAND", path, node.lineno, symbol)
                result = _mapped(
                    item,
                    before,
                    after,
                    previous,
                    node,
                    surface_before.get(key),
                    surface_after.get(key),
                    current,
                    gaps,
                )
                if before is None or any(
                    base.get(p) != after.get(p)
                    for p in (path, item.guide, *item.related)
                ):
                    add(result)
                if item.settings and before is not None:
                    fields = _fields(node)
                    for name in sorted(
                        fields.keys() - _fields(previous).keys() - set(item.settings)
                    ):
                        add(
                            _decision(
                                path,
                                f"{symbol}.{name}",
                                None,
                                fields[name],
                                "unverified",
                                "unmapped_setting",
                                guide=item.guide,
                            )
                        )
                continue
            was, now = _command(previous), _command(node)
            if was is None and now is None:
                continue
            if was == now and ast.dump(previous.args) == ast.dump(node.args) and now:
                continue
            reason = (
                "unsupported_registration" if "" in (was, now) else "unmapped_command"
            )
            add(
                _decision(
                    path,
                    symbol,
                    previous,
                    node,
                    "unverified",
                    reason,
                    command=now or was or None,
                )
            )
    return decisions
