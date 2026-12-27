"""Validate documentation decisions against disposable Git snapshots."""

import pytest

from software_factory.maintenance import interfaces, rules
from software_factory.workspace import git

SOURCE = "@app.command()\ndef run(limit=1): pass\n"
GUIDE = "`demo run`\n| `demo run --limit` | `1` |\n"


def snapshot(repo, policy, files):
    for path, text in files.items():
        (repo / path).write_text(text)
    git(repo, "add", ".")
    tree = git(repo, "write-tree").decode().strip()
    files, gaps, _ = rules.snapshot(repo, tree, policy)
    current, _, facts = rules.analyze(files, gaps, policy)
    return files, gaps, current, facts


def compare(repo, changes, *, full=False, settings=False):
    mapping = dict(settings=["jobs"]) if settings else dict(command="demo run")
    symbol = "Options" if settings else "run"
    policy = rules.Policy(
        version=1,
        interfaces=[
            dict(
                source="app.py",
                symbol=symbol,
                guide="Guide.md",
                related=["Tutorial.md"],
                **mapping,
            )
        ],
    )
    start = {
        "app.py": "class Options:\n jobs: int = 1\n" if settings else SOURCE,
        "Guide.md": "| `Options.jobs` | `1` |\n" if settings else GUIDE,
        "Tutorial.md": "Introduction\n",
    }
    before, _, _, prior = snapshot(repo, policy, start)
    after, gaps, current, values = snapshot(repo, policy, changes)
    decisions = interfaces.impact(
        None if full else before,
        after,
        policy,
        current,
        gaps,
        {} if full else prior,
        values,
    )
    return decisions, current, gaps


@pytest.mark.parametrize("full", [False, True])
def test_related_guide_is_optional_evidence_not_another_required_table(repo, full):
    decisions, current, gaps = compare(
        repo,
        {
            "app.py": SOURCE.replace("pass", "return limit"),
            "Guide.md": GUIDE
            + "`demo run --help`\n`demo run --limit 5 && demo check --base x`",
            "Tutorial.md": "`demo run --limit 5 && demo check --base x`\n`demo runner --gone`",
        },
        full=full,
    )
    assert not current and not gaps
    assert [d["status"] for d in decisions] == ["no_update_required"]
    assert decisions[0]["line"] == 2
    assert decisions[0]["before_line"] == (None if full else 2)
    assert dict(path="Guide.md", line=2, rule="DOC_DEFAULT") in decisions[0]["evidence"]


def test_related_guide_checks_only_the_mapped_command_and_literal_aliases(repo):
    decisions, current, gaps = compare(
        repo,
        {
            "app.py": '@app.command("run")\ndef run(base: str = typer.Option(...), as_json: bool = typer.Option(False, "--json")): pass',
            "Guide.md": "`demo run`\n| `demo run --base` | `required` |\n| `demo run --json` | `false` |",
            "Tutorial.md": "`demo run --base HEAD --json` and `demo check --other`",
        },
    )
    assert not current and not gaps
    assert decisions[0]["status"] == "updated"


@pytest.mark.parametrize("path", ["Guide.md", "Tutorial.md"])
@pytest.mark.parametrize(
    "example",
    [
        "demo run \\\n  --limit 1",
        "demo check && demo run --limit 1",
        "demo  run --limit=1",
    ],
)
def test_removed_option_in_simple_shell_examples(repo, path, example):
    changes = {
        "app.py": "@app.command()\ndef run(): pass\n",
        "Guide.md": "`demo run`\n",
    }
    changes[path] = changes.get(path, "Introduction\n") + f"```sh\n{example}\n```\n"
    decisions, current, gaps = compare(repo, changes)
    assert not gaps and decisions[0]["status"] == "update_required"
    assert current["DOC_OPTION", path, "demo run --limit"]["line"] == 3


def test_related_guide_blocks_false_updated_decision(repo):
    changes = {
        "app.py": SOURCE.replace("=1", "=2"),
        "Guide.md": GUIDE.replace("`1`", "`2`"),
    }
    changes["Tutorial.md"] = "Example\n`demo run --gone`\n" + GUIDE
    decisions, current, gaps = compare(repo, changes)
    assert not gaps and decisions[0]["status"] == "update_required"
    assert current["DOC_OPTION", "Tutorial.md", "demo run --gone"]["line"] == 2
    assert current["DOC_DEFAULT", "Tutorial.md", "demo run --limit"]["line"] == 4
    assert {e["path"] for e in decisions[0]["evidence"]} == {"Tutorial.md"}
    changes["Tutorial.md"] = "Introduction\n"
    decisions, current, gaps = compare(repo, changes)
    assert not current and not gaps and decisions[0]["status"] == "updated"


@pytest.mark.parametrize(
    "registration", ["", '@app.command("ship")\n', '@app.command(name="ship")\n']
)
def test_removed_registration_or_renamed_command(repo, registration):
    decisions, current, gaps = compare(
        repo,
        {
            "app.py": registration + "def run(limit=1): pass",
            "Tutorial.md": "Example\ndemo run --limit 3",
        },
    )
    assert not gaps and decisions[0]["status"] == "update_required"
    assert current["DOC_COMMAND", "Tutorial.md", "demo run"]["line"] == 2
    assert ("DOC_COMMAND", "app.py", "run") in current


def mapped_scan(source, previous=None):
    policy = rules.Policy(
        version=1,
        interfaces=[
            dict(source="app.py", symbol="run", command="demo run", guide="Guide.md")
        ],
    )
    before = {"app.py": previous, "Guide.md": GUIDE} if previous else None
    after = {"app.py": source, "Guide.md": GUIDE}
    gaps = set()
    prior = rules.analyze(before, gaps, policy)[2] if before else {}
    current, _, values = rules.analyze(after, gaps, policy)
    decisions = interfaces.impact(before, after, policy, current, gaps, prior, values)
    return decisions[0], current, gaps


@pytest.mark.parametrize(
    "old,new",
    [
        ("", "run_id: str, "),
        ("run_id: str, ", ""),
        ("run_id: str, ", "run_id: int, "),
        ("a, b, ", "b, a, "),
        ("", "run_id: str, /, "),
    ],
)
def test_changed_positional_signature_needs_review(old, new):
    row, _, gaps = mapped_scan(
        SOURCE.replace("limit", new + "limit"), SOURCE.replace("limit", old + "limit")
    )
    assert row["status"] == "unverified"
    assert "unsupported_interface" in gaps


def test_full_scan_cannot_confirm_registration_from_function_alone():
    plain = "def run(limit=1): pass"
    row, _, _ = mapped_scan(plain)
    assert row["status"] == "unverified"
    assert row["reason"] == "unsupported_registration"
    row, current, gaps = mapped_scan(plain.replace("pass", "return limit"), plain)
    assert not current and not gaps and row["status"] == "no_update_required"


@pytest.mark.parametrize("enforce", [False, True])
def test_full_registration_enforcement(monkeypatch, enforce):
    files = {"app.py": "def run(limit=1): pass", "Guide.md": GUIDE}
    policy = rules.Policy(
        version=1,
        enforce=["DOC_COMMAND"] if enforce else [],
        interfaces=[
            dict(source="app.py", symbol="run", command="demo run", guide="Guide.md")
        ],
    )
    monkeypatch.setattr(rules, "snapshot", lambda *_: (files, set(), []))
    report = rules.evaluate(None, "owner", None, "head", policy, "digest")
    if enforce:
        assert report["status"] == "failed"
        assert report["interfaces"][0]["status"] == "update_required"
        assert any(
            f["rule"] == "DOC_COMMAND" and f["severity"] == "critical"
            for f in report["findings"]
        )
    else:
        assert report["status"] == "reported" and not report["findings"]
        assert report["documentation"] == "unverified"


@pytest.mark.parametrize("full", [False, True])
def test_stable_required_positional_does_not_invalidate_options(full):
    source = SOURCE.replace("limit", "run_id: str, limit")
    row, current, gaps = mapped_scan(
        source.replace("pass", "return limit"), None if full else source
    )
    assert not current and not gaps and row["status"] == "no_update_required"


@pytest.mark.parametrize(
    "field,expected",
    [
        ("int = Field(default=512, le=2048)", "unverified"),
        ("float = Field(default=512, le=4096)", "unverified"),
        ("int = 512", "unverified"),
        ("int = Field(512, le=4096)", "no_update_required"),
        ("int = Field(default=256, le=4096)", "updated"),
    ],
)
def test_setting_constraints_are_not_default_evidence(field, expected):
    policy = rules.Policy(
        version=1,
        interfaces=[
            dict(
                source="app.py",
                symbol="Runtime",
                settings=["memory_mb"],
                guide="Guide.md",
            )
        ],
    )
    before = {
        "app.py": "class Runtime:\n memory_mb: int = Field(default=512, le=4096)",
        "Guide.md": "| `Runtime.memory_mb` | `512` |",
    }
    after = {**before, "app.py": f"class Runtime:\n memory_mb: {field}"}
    if expected == "updated":
        after["Guide.md"] = before["Guide.md"].replace("512", "256")
    gaps = set()
    prior = rules.analyze(before, gaps, policy)[2]
    current, _, values = rules.analyze(after, gaps, policy)
    (row,) = interfaces.impact(before, after, policy, current, gaps, prior, values)
    assert not current and row["status"] == expected
    assert gaps == ({"unsupported_interface"} if expected == "unverified" else set())


@pytest.mark.parametrize("path", ["Guide.md", "Tutorial.md"])
@pytest.mark.parametrize(
    "declaration,value,valid",
    [
        ("classify: bool = False", "false", True),
        ("classify = False", "false", True),
        ("classify: bool | None = None", "null", True),
        ("classify: None | bool = False", "false", True),
        ("classify: Optional[bool] = False", "false", True),
        ("classify: bool = typer.Option(True)", "true", True),
        ("classify: Annotated[bool, typer.Option()] = False", "false", True),
        ('classify: bool = typer.Option(False, "--classify")', "false", False),
        (
            'classify: Annotated[bool, typer.Option(default="--classify")] = False',
            "false",
            False,
        ),
        (
            'classify: Annotated[bool, typer.Option("--classify")] = False',
            "false",
            False,
        ),
        ("classify: int = 0", "0", False),
    ],
)
def test_negative_flag_requires_implicit_boolean(repo, path, declaration, value, valid):
    changes = {
        "app.py": f"@app.command()\ndef run({declaration}): pass",
        "Guide.md": f"`demo run`\n| `demo run --classify` | `{value}` |\n",
    }
    changes[path] = changes.get(path, "") + "`demo run --no-classify`\n"
    decisions, current, gaps = compare(repo, changes, full=True)
    assert not gaps
    assert set(current) == (
        set() if valid else {("DOC_OPTION", path, "demo run --no-classify")}
    )
    assert decisions[0]["status"] == (
        "no_update_required" if valid else "update_required"
    )


@pytest.mark.parametrize("path", ["Guide.md", "Tutorial.md"])
def test_unknown_annotated_flag_declaration_needs_review(repo, path):
    changes = {
        "app.py": 'from typer import Option as Opt\n@app.command()\ndef run(classify: Annotated[bool, Opt("--classify")] = False): pass',
        "Guide.md": "`demo run`\n| `demo run --classify` | `false` |\n",
    }
    changes[path] = changes.get(path, "") + "`demo run --no-classify`\n"
    decisions, _, gaps = compare(repo, changes, full=True)
    assert "unsupported_interface" in gaps
    assert decisions[0]["status"] == "unverified"


def test_unmapped_settings_and_stale_setting_row(repo):
    decisions, current, gaps = compare(
        repo,
        {
            "app.py": "class Options:\n jobs: int = 1\n retries: int = 2",
            "Tutorial.md": "| `Options.jobs` | `3` |",
        },
        settings=True,
    )
    assert not gaps and ("DOC_DEFAULT", "Tutorial.md", "Options.jobs") in current
    assert [(d["symbol"], d["status"]) for d in decisions] == [
        ("Options", "update_required"),
        ("Options.retries", "unverified"),
    ]


def test_unmapped_command_discovery_is_static(repo):
    decisions, current, gaps = compare(
        repo,
        {
            "more.py": 'raise AssertionError\n@app.command(name="add")\ndef create(): pass\n@app.command(name=lookup())\ndef rename(): pass'
        },
    )
    assert not current and not gaps
    assert [(d["symbol"], d["command"], d["status"]) for d in decisions] == [
        ("create", "add", "unverified"),
        ("rename", None, "unverified"),
    ]


def test_dynamic_mapped_command_requires_review(repo):
    decisions, _, gaps = compare(
        repo, {"app.py": SOURCE.replace("command()", "command(lookup())")}
    )
    assert decisions[0]["status"] == "unverified"
    assert "unsupported_interface" in gaps


def test_nested_registration_and_retained_obsolete_row(repo):
    decisions, current, gaps = compare(
        repo,
        {
            "app.py": "@app.command()\ndef run(): pass\n",
            "more.py": 'def install():\n @group.command(name="add-user")\n def create(): pass\n',
            "Guide.md": "`demo run`",
            "Tutorial.md": GUIDE,
        },
    )
    assert not gaps
    assert current["DOC_OPTION", "Tutorial.md", "demo run --limit"]["line"] == 2
    assert [(d["symbol"], d["command"], d["status"]) for d in decisions] == [
        ("run", "demo run", "update_required"),
        ("install.create", "add-user", "unverified"),
    ]


@pytest.mark.parametrize(
    "source,expected",
    [
        ("def run(limit=1): pass", "run"),
        ('@app.command("new")\ndef run(limit=1): pass', "new"),
        (SOURCE.replace("pass", "return limit"), None),
    ],
)
def test_unmapped_registration_diff(repo, source, expected):
    policy = rules.Policy(version=1)
    before, _, _, _ = snapshot(repo, policy, {"app.py": SOURCE})
    after, gaps, current, _ = snapshot(repo, policy, {"app.py": source})
    decisions = interfaces.impact(before, after, policy, current, gaps, {}, {})
    assert not gaps and not current
    assert [d["command"] for d in decisions] == ([expected] if expected else [])


def test_baseline_index_only_parses_mapped_sources(repo, monkeypatch):
    policy = rules.Policy(
        version=1,
        interfaces=[
            dict(
                source="app.py",
                symbol="run",
                command="demo run",
                guide="Guide.md",
                related=["Tutorial.md"],
            )
        ],
    )
    files, gaps, findings, facts = snapshot(
        repo,
        policy,
        {
            "app.py": SOURCE + "@app.command()\ndef other(): pass",
            "more.py": "@app.command()\ndef extra(): pass",
            "Guide.md": GUIDE,
            "Tutorial.md": "`demo run --old`",
        },
    )
    full = findings.copy()
    rows = interfaces.impact(None, files, policy, full, gaps, {}, facts)
    assert {row["symbol"] for row in rows} == {"run", "extra", "other"}
    parse = interfaces._nodes

    def mapped(files, path, gaps):
        assert path == "app.py"
        return parse(files, path, gaps)

    monkeypatch.setattr(interfaces, "_nodes", mapped)
    rows = interfaces.impact(
        None, files, policy, findings, gaps, {}, facts, mapped_only=True
    )
    assert [row["symbol"] for row in rows] == ["run"]
    assert not gaps and findings == full
    assert ("DOC_OPTION", "Tutorial.md", "demo run --old") in findings


def test_command_discovery_is_bounded():
    files = {
        "app.py": "".join(f"@app.command()\ndef run_{i}(): pass\n" for i in range(2001))
    }
    gaps = set()
    rows = interfaces.impact(None, files, rules.Policy(version=1), {}, gaps, {}, {})
    assert len(rows) == 2000 and "finding_limit" in gaps
