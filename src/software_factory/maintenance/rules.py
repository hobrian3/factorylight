"""Static Python and Markdown observations. Never import the tree under analysis."""

import ast
import hashlib
import json
import posixpath
import re
import subprocess
import sys
import tomllib
from typing import Annotated, Literal

from pydantic import Field, model_validator

from ..models import Model, Text
from ..workspace import git
from . import architecture, interfaces, signals
from .examples import Example

CONFIG = ".factory/maintenance.toml"
VERSION = 3
ACTIONS = {
    "ARCH_DESIGN": "Restore the approved decision and required evidence sections. Supersede decisions separately.",
    "ARCH_IMPORT": "Remove the forbidden static dependency or request a separate boundary decision.",
    "EXIT_ONLY": "Assert the exact rejection reason. An unrelated prerequisite failure may return the same code.",
    "SETUP_UNUSED": "Unused test argument. Check fixture side effects before changing setup.",
    "PRIVATE_ARGUMENT": "Check contracts and dynamic callers before removing an unused private argument.",
    "REPEATED_SETUP": "Repeated call with unread result. Verify side effects and recovery coverage.",
    "SHARED_SETUP": "Compare identical setup and preserve distinct return contracts.",
    "HELPER_COPY": "Same helper syntax. Compare scope, dependencies and side effects.",
    "INSTALL_PIN": "Compare the asserted release with current metadata. Preserve historical tests.",
    "DOC_INSTALL": "Reconcile current installer names, versions and architectures against approved assets.",
    "TEST_COPY_CROSS": "Compare module imports, autouse fixtures, globals and side effects. Equal syntax cannot establish redundancy.",
    "TEST_COPY": "Compare inputs, side effects and assertions before proposing retirement.",
    "DUPLICATE_PROSE": "Keep one authoritative paragraph after checking links.",
    "PRIVATE_SYMBOL": "Investigate dynamic callers and exports before removal.",
    "COMPAT_NOTE": "Investigate version support. No automatic migration.",
    "PACKAGE_REVIEW": "Investigate unused dependency with a clean install. Migration unsupported.",
    "DOC_LINK": "Correct the local reference or restore the target.",
    "DOC_DEFAULT": "Refresh the authoritative default row.",
    "DOC_OPTION": "Remove the obsolete option or restore the interface.",
    "DOC_COMMAND": "Reconcile the public command and its reference.",
    "DOC_CONFIG": "Check documented keys and syntax against the settings class.",
    "DOC_GUIDE": "Update the mapped guide in this candidate.",
    "PY_BRANCH": "Consider reducing branching in the changed function.",
}


class Interface(Model):
    source: Text
    symbol: Text
    guide: Text
    command: str | None = None
    settings: list[Text] = []
    related: list[Text] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def valid(self):
        if (
            bool(self.command) == bool(self.settings)
            or not self.source.endswith(".py")
            or not self.guide.endswith(".md")
        ):
            raise ValueError(
                "Map a Python command or settings class to one Markdown guide"
            )
        if len({self.guide, *self.related}) != len(self.related) + 1 or any(
            not name.endswith(".md") for name in self.related
        ):
            raise ValueError("Use distinct Markdown guides")
        for path in (self.source, self.guide, *self.related):
            if (
                path.startswith("/")
                or set(path.split("/")) & {"", ".", "..", ".git"}
                or "\\" in path
            ):
                raise ValueError("Expected repository-relative paths")
        return self


class Criterion(Model):
    domain: Literal["architecture", "documentation"]
    requirement: Text = Field(max_length=600)
    risk: Literal["normal", "high"]


class Policy(Model):
    rubric: dict[
        Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,47}$")], Criterion
    ] = Field(default_factory=dict, max_length=16)
    examples: list[Example] = Field(default_factory=list, max_length=8)
    review_paths: dict[Text, Text] = Field(default_factory=dict, max_length=32)
    boundaries: list[architecture.Boundary] = Field(default_factory=list, max_length=32)
    release: signals.Release | None = None
    suggestions: bool = False
    version: int = Field(ge=1, le=1)
    interfaces: list[Interface] = Field(default_factory=list, max_length=32)
    exclude: list[Text] = Field(default_factory=list, max_length=32)
    enforce: list[Text] = []

    @model_validator(mode="after")
    def approved(self):
        for prefix, guide in self.review_paths.items():
            if not guide.endswith(".md") or any(
                set(p.split("/")) & {"", ".", "..", ".git"} or "\\" in p
                for p in (prefix, guide)
            ):
                raise ValueError("Map repository paths to Markdown guides")
        if len({x.identity for x in self.examples}) != len(self.examples):
            raise ValueError("Use unique example identities")
        if set(self.enforce) - {
            "ARCH_DIAGRAM",
            "ARCH_RATIONALE",
            "DOC_LINK",
            "DOC_INSTALL",
            "ARCH_IMPORT",
            "ARCH_DESIGN",
            "DOC_DEFAULT",
            "DOC_OPTION",
            "DOC_CONFIG",
            "DOC_GUIDE",
            "DOC_COMMAND",
        }:
            raise ValueError(
                "Only deterministic documentation or architecture rules can be required"
            )
        return self


def policy(repo, rev):
    name = f"{rev}:{CONFIG}"
    if int(git(repo, "cat-file", "-s", name)) > 16384:
        raise ValueError("Policy too large")
    raw = git(repo, "cat-file", "blob", name)
    return Policy.model_validate(tomllib.loads(raw.decode())), hashlib.sha256(
        raw
    ).hexdigest()


def snapshot(repo, rev, config):
    files = {}
    blobs = {}
    gaps = set()
    omitted = []
    size = 0
    entries = git(repo, "ls-tree", "-rzl", rev).split(b"\0")[:-1]
    if len(entries) > 10000:
        raise ValueError("file_limit")
    for entry in entries:
        info, name = entry.split(b"\t", 1)
        mode, kind, oid, length = info.split()
        path = name.decode()
        if len(path) > 300 or not path.isprintable():
            raise ValueError("unsupported_path")
        files[path] = None
        if any(
            path == prefix or path.startswith(prefix.rstrip("/") + "/")
            for prefix in config.exclude
        ):
            omitted.append(path)
            continue
        if not path.endswith((".py", ".md")):
            continue
        if kind != b"blob" or mode == b"120000" or int(length) > 256000:
            gaps.add("unsupported_file")
            continue
        size += int(length)
        if size > 12000000:
            raise ValueError("size_limit")
        blobs[path] = oid
    data = git_batch(repo, list(blobs.values()))
    offset = 0
    for path, oid in blobs.items():
        end = data.index(b"\n", offset)
        identity, kind, length = data[offset:end].split()
        if identity != oid or kind != b"blob":
            raise ValueError("Unexpected blob")
        count = int(length)
        offset = end + 1
        try:
            files[path] = data[offset : offset + count].decode()
        except UnicodeError:
            gaps.add("encoding")
        offset += count + 1
    return files, gaps, len(omitted)


def git_batch(repo, oids):
    import os

    return subprocess.run(
        ["git", "--no-replace-objects", "cat-file", "--batch"],
        cwd=repo,
        input=b"".join(oid + b"\n" for oid in oids),
        capture_output=True,
        check=True,
        timeout=15,
        env=dict(
            PATH=os.environ["PATH"],
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_NO_LAZY_FETCH="1",
        ),
    ).stdout


def metrics(node):
    kinds = (
        ast.If,
        ast.IfExp,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.ExceptHandler,
        ast.match_case,
        ast.comprehension,
    )
    branches = depth = operators = 0
    stack = [(node, 0)]
    while stack:
        current, level = stack.pop()
        if current is not node and isinstance(
            current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        ):
            continue
        if isinstance(current, kinds):
            level += 1
            depth = max(depth, level)
            branches += 1
        if isinstance(current, ast.BoolOp):
            operators += len(current.values) - 1
        stack.extend((child, level) for child in ast.iter_child_nodes(current))
    return dict(complexity=1 + operators + branches, nesting=depth, branches=branches)


def literal(node):
    if isinstance(node, ast.Call) and getattr(
        node.func, "attr", getattr(node.func, "id", "")
    ) in ("Option", "Field"):
        node = (
            node.args[0]
            if node.args
            else next((k.value for k in node.keywords if k.arg == "default"), None)
        )
    if isinstance(node, ast.Constant) and type(node.value) in (
        int,
        bool,
        str,
        float,
        type(None),
    ):
        return json.dumps(node.value)
    if isinstance(node, ast.Name):
        return "@" + node.id
    raise ValueError("unsupported_default")


def _boolean(annotation, default):
    """Recognize simple Typer flags without importing the target."""
    if annotation is None:
        return isinstance(default, ast.Constant) and type(default.value) is bool
    match annotation:
        case ast.Subscript(
            value=ast.Name(id="Annotated") | ast.Attribute(attr="Annotated"),
            slice=ast.Tuple(elts=[inner, *metadata]),
        ):
            if not _boolean(inner, default):
                return False
            # Unknown metadata could be a single-name Option under an alias.
            for item in metadata:
                if (
                    not isinstance(item, ast.Call)
                    or getattr(item.func, "attr", getattr(item.func, "id", ""))
                    != "Option"
                ):
                    raise ValueError("dynamic_flag")
            return True
        case ast.Subscript(
            value=ast.Name(id="Optional") | ast.Attribute(attr="Optional"), slice=inner
        ):
            return _boolean(inner, default)
        case ast.BinOp(left=inner, op=ast.BitOr(), right=ast.Constant(value=None)):
            return _boolean(inner, default)
        case ast.BinOp(left=ast.Constant(value=None), op=ast.BitOr(), right=inner):
            return _boolean(inner, default)
    return isinstance(annotation, ast.Name) and annotation.id == "bool"


def option_surface(command, args):
    """Read literal Typer long names, including required Annotated options."""
    values = {}
    offset = len(args.args) - len(args.defaults)
    for i, arg in enumerate(args.args):
        default = args.defaults[i - offset] if i >= offset else None
        annotations = (
            [n for n in ast.walk(arg.annotation) if isinstance(n, ast.Call)]
            if arg.annotation
            else []
        )
        names = []
        explicit = False
        required = False
        for call in [*annotations, default]:
            if not isinstance(call, ast.Call):
                continue
            kind = getattr(call.func, "attr", getattr(call.func, "id", ""))
            if kind == "Argument":
                raise ValueError("unsupported_positional_default")
            if kind != "Option":
                continue
            required = True
            flags = (
                call.args[1:]
                if call is default
                else [
                    *call.args,
                    *(k.value for k in call.keywords if k.arg == "default"),
                ]
            )
            for flag in flags:
                explicit = True
                if not isinstance(flag, ast.Constant) or not isinstance(
                    flag.value, str
                ):
                    raise ValueError("dynamic_flag")
                if flag.value.startswith("--"):
                    names.append(flag.value)
            if call is default:
                default = (
                    call.args[0]
                    if call.args
                    else next(
                        (k.value for k in call.keywords if k.arg == "default"), None
                    )
                )
        if default is None and not required:
            continue  # positional argument or injected context
        if (
            default is None
            or isinstance(default, ast.Constant)
            and default.value is Ellipsis
        ):
            value = "required"
        elif (
            isinstance(default, ast.Call)
            and isinstance(default.func, ast.Name)
            and default.func.id == "Path"
            and len(default.args) == 1
            and not default.keywords
            and isinstance(default.args[0], ast.Constant)
            and isinstance(default.args[0].value, str)
        ):
            value = literal(default.args[0])
        else:
            value = literal(default)
        flag_name = arg.arg.replace("_", "-")
        if not explicit and _boolean(arg.annotation, default):
            # Typer generates a second spelling, not a second default.
            negative = f"{command} --no-{flag_name}"
            if negative in values:
                raise ValueError("unsupported_flag")
            values[negative] = None
        for name in names or ["--" + flag_name]:
            key = f"{command} {name}"
            if not re.fullmatch(r"--[a-z][a-z0-9-]*", name) or key in values:
                raise ValueError("unsupported_flag")
            values[key] = value
    return values


def surface(mapping, node, version=VERSION):
    if mapping.command:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            raise ValueError
        args = node.args
        if args.kwonlyargs or args.vararg or args.kwarg:
            raise ValueError
        if version >= 3:
            return option_surface(mapping.command, args)
        return {
            mapping.command + " --" + a.arg.replace("_", "-"): literal(v)
            for a, v in zip(
                args.args[-len(args.defaults) :], args.defaults, strict=False
            )
        }
    if not isinstance(node, ast.ClassDef):
        raise ValueError
    return {
        node.name + "." + a.target.id: literal(a.value)
        for a in node.body
        if isinstance(a, ast.AnnAssign)
        and isinstance(a.target, ast.Name)
        and a.target.id in mapping.settings
    }


def analyze(files, gaps, config, version=VERSION):
    issues = {}
    functions = {}
    trees = {}
    facts = {}
    anchors = {}
    helpers = {}
    bodies = {}

    def finding(rule, path, line, symbol, **values):
        key = (rule, path, symbol)
        if not symbol.isprintable() or len(symbol) > 180:
            gaps.add("unsupported_reference")
            return
        if rule == "ARCH_IMPORT":
            values["after"] = issues[key]["after"] + 1 if key in issues else 1
        if len(issues) >= (200 if version == 1 else 2000):
            gaps.add("finding_limit")
            return
        issues[key] = dict(
            rule=rule,
            path=path,
            line=line,
            symbol=symbol[:180],
            severity="advisory" if not rule.startswith("DOC_") else "warning",
            action=ACTIONS[rule],
            **values,
        )

    def index_test(path, node, seen):
        shape = ast.dump(ast.Module(node.body, []))
        if shape in seen:
            finding(
                "TEST_COPY",
                path,
                node.lineno,
                node.name,
                retained=seen[shape],
                after=hashlib.sha256(shape.encode()).hexdigest(),
            )
            return
        seen[shape] = node.name
        args = node.args
        if (
            version < 2
            or args.posonlyargs
            or args.kwonlyargs
            or args.vararg
            or args.kwarg
        ):
            return
        key = hashlib.sha256(shape.encode()).hexdigest()
        if key in bodies:
            finding(
                "TEST_COPY_CROSS",
                path,
                node.lineno,
                node.name,
                retained=bodies[key],
                after=key,
            )
        elif len(bodies) < 10000:
            bodies[key] = f"{path}:{node.lineno} {node.name}"
        else:
            gaps.add("test_index_limit")

    if config.boundaries:
        architecture.check(files, config.boundaries, finding, gaps)
    elif set(config.enforce) & {"ARCH_IMPORT", "ARCH_DESIGN"}:
        gaps.add("missing_architecture_policy")
    if version >= 3:
        required = set(config.enforce)
        if "ARCH_IMPORT" in required and not any(
            b.forbidden for b in config.boundaries
        ):
            gaps.add("missing_architecture_policy")
        if required & {"ARCH_DIAGRAM", "ARCH_RATIONALE"} and not any(
            b.diagram for b in config.boundaries
        ):
            gaps.add("missing_diagram_policy")
        if required & {"DOC_DEFAULT", "DOC_GUIDE"} and not config.interfaces:
            gaps.add("missing_interface_policy")
        if required & {"DOC_COMMAND", "DOC_OPTION"} and not any(
            item.command for item in config.interfaces
        ):
            gaps.add("missing_interface_policy")
        if "DOC_CONFIG" in required and not any(
            item.settings for item in config.interfaces
        ):
            gaps.add("missing_interface_policy")
    if "DOC_INSTALL" in config.enforce and not config.release:
        gaps.add("missing_release_metadata")
    if config.release:
        signals.installation(files, config.release, gaps, finding)
    if config.suggestions:
        from collections import Counter

        words = Counter(
            w for text in files.values() if text for w in re.findall(r"\w+", text)
        )
    for path, text in files.items():
        if text is None:
            continue
        if path.endswith(".md"):
            if config.suggestions:
                for part, count in Counter(
                    b.strip() for b in text.split("\n\n")
                ).items():
                    if count > 1 and len(part) > 20 and part[0].isalpha():
                        finding(
                            "DUPLICATE_PROSE",
                            path,
                            text[: text.index(part)].count("\n") + 1,
                            hashlib.sha256(part.encode()).hexdigest(),
                            after=count,
                        )
            anchors[path] = {
                re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-")
                for h in re.findall(r"^#+ (.+)$", text, re.M)
            }
            continue
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            gaps.add("python_parse")
            continue
        trees[path] = {n.name: n for n in tree.body if hasattr(n, "name")}
        if config.suggestions:
            if version >= 2:
                signals.investigate(tree, path, helpers, config.release, finding)
            seen = {}
            for node in tree.body:
                if isinstance(node, ast.FunctionDef) and not node.decorator_list:
                    if node.name.startswith("test_") and not node.args.args:
                        index_test(path, node, seen)
                    elif (
                        node.name.startswith("_")
                        and not node.name.startswith("__")
                        and words[node.name] == 1
                    ):
                        finding("PRIVATE_SYMBOL", path, node.lineno, node.name)
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if words[alias.asname or alias.name] == 1:
                            finding("PACKAGE_REVIEW", path, node.lineno, alias.name)
            for i, line in enumerate(text.splitlines(), 1):
                if re.match(r"\s*#.*(?:workaround|compatibility shim)", line, re.I):
                    finding(
                        "COMPAT_NOTE",
                        path,
                        i,
                        hashlib.sha256(line.encode()).hexdigest(),
                    )
        for owner in [tree, *[c for c in tree.body if isinstance(c, ast.ClassDef)]]:
            for node in owner.body:
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                symbol = (owner.name + "." if owner != tree else "") + node.name
                m = metrics(node)
                functions[path, symbol] = m
                if m["complexity"] > 10 or m["nesting"] > 4:
                    finding("PY_BRANCH", path, node.lineno, symbol, after=m)
    for path in anchors:
        for line, content in enumerate(files[path].splitlines(), 1):
            for link in re.findall(r"\]\(([^)\s]+)\)", content):
                if ":" in link or link.startswith("/"):
                    continue
                name, _, anchor = link.partition("#")
                target = (
                    posixpath.normpath(posixpath.join(posixpath.dirname(path), name))
                    if name
                    else path
                )
                if target not in files or (
                    anchor and anchor not in anchors.get(target, set())
                ):
                    finding("DOC_LINK", path, line, link)
    for interface in config.interfaces:
        guide = interface.guide
        text = files.get(guide)
        if text is None:
            finding("DOC_GUIDE", guide, 1, interface.symbol)
            continue
        if version >= 3:
            text = architecture.visible_guide(text)
        node = trees.get(interface.source, {}).get(interface.symbol)
        if not node:
            finding(
                "DOC_COMMAND" if interface.command else "DOC_CONFIG",
                interface.source,
                1,
                interface.symbol,
            )
            continue
        try:
            values = surface(interface, node, version)
        except (ValueError, TypeError):
            gaps.add("unsupported_interface")
            continue
        facts[interface.source, interface.symbol] = values
        if interface.command:
            if f"`{interface.command}`" not in text:
                finding("DOC_COMMAND", guide, 1, interface.command)
            lines = (
                interfaces.command_lines(text)
                if version >= 3
                else enumerate(text.splitlines(), 1)
            )
            for line, content in lines:
                if version >= 3:
                    commands = interfaces.command_flags(interface.command, content)
                else:
                    commands = (
                        re.findall(r"--[a-z][a-z0-9-]*", args)
                        for args in re.findall(
                            r"(?:^|`)" + re.escape(interface.command) + r" ([^`|]*)",
                            content,
                        )
                    )
                for flags in commands:
                    for flag in flags:
                        key = interface.command + " " + flag
                        if key not in values:
                            finding("DOC_OPTION", guide, line, key)
        else:
            for name in interface.settings:
                if interface.symbol + "." + name not in values:
                    finding(
                        "DOC_CONFIG",
                        interface.source,
                        node.lineno,
                        interface.symbol + "." + name,
                    )
            for example in re.finditer(
                r"^```toml " + re.escape(interface.symbol) + r"\n(.*?)^```",
                text,
                re.M | re.S,
            ):
                try:
                    settings = tomllib.loads(example[1])
                    if any(
                        interface.symbol + "." + k not in values
                        or type(v)
                        is not type(json.loads(values[interface.symbol + "." + k]))
                        for k, v in settings.items()
                    ):
                        raise ValueError
                except ValueError:
                    finding(
                        "DOC_CONFIG",
                        guide,
                        text.count("\n", 0, example.start()) + 1,
                        interface.symbol,
                    )
        for key, value in values.items():
            if value is None:  # Implicit negative spelling of a Boolean option.
                continue
            rows = list(
                re.finditer(
                    r"^\| `" + re.escape(key) + r"` \| `([^`\n]*)` \|", text, re.M
                )
            )
            if len(rows) != 1 or rows[0][1] != value:
                finding(
                    "DOC_DEFAULT",
                    guide,
                    text.count("\n", 0, rows[0].start()) + 1 if rows else 1,
                    key,
                )
    return issues, functions, facts


def compare(repo, owner, base, head, config, digest, version=VERSION):
    # Bound parsing of untrusted source, including deeply nested trees.
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "from software_factory.maintenance.rules import analyze_input; analyze_input()",
        ],
        input=json.dumps(
            [str(repo), owner, base, head, config.model_dump(), digest, version]
        ).encode(),
        capture_output=True,
        timeout=20,
        check=True,
    )
    return json.loads(proc.stdout)


def analyze_input():
    import resource
    from pathlib import Path

    resource.setrlimit(resource.RLIMIT_CPU, (12, 12))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))
    root, owner, base, head, config, digest, version = json.load(sys.stdin)
    json.dump(
        evaluate(
            Path(root),
            owner,
            base,
            head,
            Policy.model_validate(config),
            digest,
            version,
        ),
        sys.stdout,
    )


def path_reviews(config, paths, after):
    """Flag integration and operator impacts that imports cannot establish."""
    for prefix, guide in config.review_paths.items():
        affected = sorted(p for p in paths if p == prefix or p.startswith(prefix + "/"))
        if affected:
            yield dict(
                source=prefix,
                guide=guide,
                paths=affected[:32],
                total=len(affected),
                status="unverified",
                reason="review_behavior_and_trust"
                if after.get(guide)
                else "missing_guide",
            )


def evaluate(repo, owner, base, head, config, digest, version=VERSION):
    after, gaps, excluded = snapshot(repo, head, config)
    current, _, surface_after = analyze(after, gaps, config, version)
    old = {}
    before = None
    surface_before = {}
    scores = {}
    guides = set()
    changed_keys = set()
    if base:
        before, prior_gaps, _ = snapshot(repo, base, config)
        old, scores, surface_before = analyze(before, prior_gaps, config, version)
        gaps.update(prior_gaps)
        # Preserve identity only for unambiguous byte-identical moves.
        for path in before.keys() - after.keys():
            if not path.endswith(".py") or before[path] is None:
                continue
            targets = [
                n
                for n in after.keys() - before.keys()
                if after[n] == before[path] and n.endswith(".py")
            ]
            if len(targets) == 1 and list(before.values()).count(before[path]) == 1:
                for k in list(old):
                    if k[0] == "PY_BRANCH" and k[1] == path:
                        old[k[0], targets[0], k[2]] = old.pop(k)
                        scores[targets[0], k[2]] = scores[path, k[2]]
        for item in config.interfaces:
            key = (item.source, item.symbol)
            if surface_before.get(key) != surface_after.get(key):
                guides.add(item.guide)
                prior = surface_before.get(key, {})
                for name, value in surface_after.get(key, {}).items():
                    if value != prior.get(name):
                        changed_keys.add((item.guide, name))
                        if version >= 3:
                            changed_keys.update((p, name) for p in item.related)
                if before.get(item.guide) == after.get(item.guide):
                    current["DOC_GUIDE", item.guide, item.symbol] = dict(
                        rule="DOC_GUIDE",
                        path=item.guide,
                        line=1,
                        symbol=item.symbol,
                        severity="warning",
                        action=ACTIONS["DOC_GUIDE"],
                    )
    impact = {}
    if version >= 3:
        if base:
            architecture.impact(None, before, config.boundaries, old, gaps)
            interfaces.impact(
                None, before, config, old, gaps, {}, surface_before, mapped_only=True
            )
        impact["interfaces"] = interfaces.impact(
            before, after, config, current, gaps, surface_before, surface_after
        )
        impact["architecture"] = architecture.impact(
            before, after, config.boundaries, current, gaps
        )
        impact["review_status"] = "unverified"
        if config.rubric:
            impact["semantic"] = dict(
                criteria={k: v.risk for k, v in config.rubric.items()},
                human_required=any(c.risk == "high" for c in config.rubric.values()),
                status="unverified",
                reason="not_assessed",
            )
        impact["examples_status"] = "not_run"
        impact["examples"] = [
            dict(
                x.model_dump(exclude={"expected"}),
                status="unverified",
                reason="not_run",
            )
            for x in config.examples
        ]
        paths = after.keys()
        if base:
            # File content alone misses workflow, mode and mapping changes.
            paths = set(
                git(
                    repo,
                    "diff-tree",
                    "--no-renames",
                    "--no-ext-diff",
                    "-r",
                    "--name-only",
                    "-z",
                    base,
                    head,
                )
                .decode()
                .split("\0")[:-1]
            )
            impact["policy_changed"] = CONFIG in paths
        impact["path_reviews"] = list(path_reviews(config, paths, after))
    findings = []
    for key, f in current.items():
        change = (
            "present" if not base else "pre_existing" if key in old else "introduced"
        )
        if f["rule"] == "DOC_DEFAULT" and key[1:] in changed_keys and key in old:
            change = "worsened"
        if (
            f["rule"] in ("DOC_INSTALL", "ARCH_DESIGN")
            and key in old
            and f["after"] != old[key]["after"]
        ):
            change = "worsened"
        if f["rule"] == "ARCH_IMPORT" and key in old and f["after"] > old[key]["after"]:
            change = "worsened"
        if base and f["rule"] == "PY_BRANCH":
            previous = scores.get(key[1:], dict(complexity=0, nesting=0, branches=0))
            f["before"] = previous
            if key in old and any(v > previous[k] for k, v in f["after"].items()):
                change = "worsened"
        findings.append(dict(f, change=change))
    if not gaps:
        for key in sorted(old.keys() - current.keys()):
            findings.append(dict(old[key], change="resolved"))
    for f in findings:
        if version == 1:
            continue
        f["source"] = "deterministic"
        rule = f["rule"]
        f.update(
            recommendation="keep"
            if f["change"] == "resolved"
            else "prune"
            if rule == "DUPLICATE_PROSE"
            else "refactor"
            if rule.startswith(("DOC_", "ARCH_")) or rule == "PY_BRANCH"
            else "keep",
            requirement=None,
            risk="Behavioral equivalence and affected requirements need independent evidence.",
            cause=rule,
            evidence=f"{f['path']}:{f['line']} {f['symbol']}",
        )

        if f["rule"] in config.enforce and f["change"] in (
            "introduced",
            "worsened",
            "present",
        ):
            f["severity"] = "critical"
    new = [f for f in findings if f["change"] in ("introduced", "worsened", "present")]
    stale = any(f["rule"].startswith("DOC_") for f in new)
    documentation = (
        "unverified"
        if gaps
        else "update_required"
        if stale
        else "updated"
        if guides
        else "unaffected"
    )
    unknown = any(
        row["status"] == "unverified" for row in impact.get("interfaces", [])
    ) or bool(impact.get("path_reviews"))
    if unknown and not stale:
        documentation = "unverified"
    blocked = any(f["rule"] in config.enforce for f in new)
    status = "unverified" if gaps else "failed" if blocked else "reported"
    if version >= 3:
        impact["architecture"]["conformance"] = (
            "unverified"
            if gaps or not config.boundaries
            else "contradiction"
            if any(f["rule"].startswith("ARCH_") for f in current.values())
            else "static_checks_passed"
        )
    elif version == 2 and config.boundaries:
        relevant = [
            b
            for b in config.boundaries
            if not base
            or any(before.get(p) != after.get(p) for p in (b.source, b.decision))
        ]
        impact["architecture"] = dict(
            affected=[b.source for b in relevant],
            decisions=sorted({b.decision for b in relevant}),
            conformance="unverified"
            if gaps
            else "contradiction"
            if any(f["rule"].startswith("ARCH_") for f in current.values())
            else "static_checks_passed",
        )
    return dict(
        **impact,
        version=version,
        repository=owner,
        base=base,
        head=head,
        policy=digest,
        documentation=documentation,
        reason=sorted(gaps)
        or [
            dict(
                unverified="unverified_interface_or_behavior",
                unaffected="no_mapped_change",
                updated="guide_and_reference_match",
                update_required="documentation_drift",
            )[documentation]
        ],
        guides=sorted(guides),
        status=status,
        required=config.enforce,
        excluded=excluded,
        findings=findings,
    )
