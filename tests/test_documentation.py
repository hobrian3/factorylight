"""Check local links and CLI references without executing Markdown as shell input."""

import ast
import json
import posixpath
import re
import subprocess
import tomllib
from pathlib import Path

import pytest
from typer.main import get_command

from software_factory.cli import app

ROOT = Path(__file__).resolve().parents[1]
GUIDES = [
    path
    for pattern in (
        "*.md",
        "docs/**/*.md",
        "benchmarks/**/*.md",
        "scripts/offline/*.md",
        "examples/**/*.md",
        ".agents/skills/*/SKILL.md",
        ".github/releases/*.md",
    )
    for path in ROOT.glob(pattern)
]


def link_findings(files):
    from software_factory.maintenance.rules import Policy, analyze

    issues, *_ = analyze(files, set(), Policy(version=1))

    def explicit_anchor_exists(item):
        # Preserve the previous documentation test's HTML-anchor support.
        # The shipped analyzer currently recognizes heading anchors only.
        name, _, anchor = item["symbol"].partition("#")
        target = (
            posixpath.normpath(posixpath.join(posixpath.dirname(item["path"]), name))
            if name
            else item["path"]
        )
        text = files.get(target) or ""
        return bool(anchor and anchor in re.findall(r'<a id="([^"]+)"', text))

    return [
        item
        for item in issues.values()
        if item["rule"] == "DOC_LINK" and not explicit_anchor_exists(item)
    ]


def test_local_links():
    files = {guide.relative_to(ROOT).as_posix(): guide.read_text() for guide in GUIDES}
    # Index only referenced non-Markdown files, not virtual environments or private state.
    for guide in GUIDES:
        for link in re.findall(
            r"\]\(([^)\s]+)\)", files[guide.relative_to(ROOT).as_posix()]
        ):
            if ":" in link or link.startswith("/"):
                continue
            name = link.partition("#")[0]
            target = (guide.parent / name).resolve() if name else guide
            if target.is_file() and target.is_relative_to(ROOT):
                files.setdefault(target.relative_to(ROOT).as_posix(), None)
    assert not link_findings(files)


def test_local_links_reject_broken_anchor():
    files = {
        "guide.md": "# Start\n[Details](other.md#details)\n",
        "other.md": "# Details\n",
    }
    assert not link_findings(files)
    files["other.md"] = "# Renamed\n"
    assert [(item["path"], item["symbol"]) for item in link_findings(files)] == [
        ("guide.md", "other.md#details")
    ]


def test_local_links_reject_removed_explicit_anchor():
    files = {
        "guide.md": "[Historical entry](other.md#old-name)\n",
        "other.md": '# New name\n<a id="old-name"></a>\n',
    }
    assert not link_findings(files)
    files["other.md"] = "# New name\n"
    assert [(item["path"], item["symbol"]) for item in link_findings(files)] == [
        ("guide.md", "other.md#old-name")
    ]


def check_factory_commands(text, guide="synthetic guide"):
    cli = get_command(app)
    text = text.replace("\\\n", " ")
    for example in re.findall(r"(?:^|`|\$\()factory ([^\n`|]+)", text, re.M):
        words = example.split()
        command = cli
        while hasattr(command, "commands") and words and not words[0].startswith("-"):
            name = words.pop(0)
            assert name in command.commands, (guide, example)
            command = command.commands[name]
        options = {"--help"} | {
            opt for param in command.params for opt in param.opts + param.secondary_opts
        }
        assert set(re.findall(r"--[a-z][a-z0-9-]*", example)) <= options, (
            guide,
            example,
        )


def test_factory_command_examples():
    for guide in GUIDES:
        check_factory_commands(guide.read_text(), guide)


def test_factory_command_examples_reject_stale_option():
    check_factory_commands("factory verify --repo . --json")
    with pytest.raises(AssertionError, match="removed-option"):
        check_factory_commands("factory verify --repo . --removed-option")


def test_published_installation_and_profile_links():
    reference = (ROOT / "docs/reference.md").read_text()
    published = reference.split("### Published v0.6.0 installer")[1].split("### ")[0]
    base = "https://github.com/hobrian3/software-factory/releases/download/v0.6.0/"
    archive = "software-factory-0.6.0-offline-macos-arm64.tar.gz"
    assert base + archive in published and f"archive={archive}" in published
    assert base + "SHA256SUMS" in published
    assert (
        "uv tool install " + base + "software_factory-0.6.0-py3-none-any.whl"
        in published
    )
    assert "\n./install.sh\n" in published and "./install.sh --" not in published
    for profile in ("events/data.toml", "annotations/verification.toml"):
        assert f"](../examples/{profile})" in reference


def test_documented_example_files():
    for guide in GUIDES:
        for path in re.findall(r"(?<![\w/])examples/[\w./-]+", guide.read_text()):
            if "/.demo" not in path:
                assert (ROOT / path.rstrip(".")).exists(), (guide, path)


def test_reusable_demo(tmp_path):
    import shutil
    import subprocess

    for name in ("events", "annotations"):
        base = ROOT / "examples" / name
        sample = tmp_path / name
        shutil.copytree(base / "repo", sample / "repo")
        setup = sample / "setup.sh"
        shutil.copy(base / "setup.sh", setup)
        subprocess.run(["sh", setup], check=True)
        subprocess.run(["sh", setup], check=True)
        demo = sample / ".demo"
        edit = demo / "untracked"
        edit.write_text("local work")
        assert subprocess.run(["sh", setup]).returncode == 1
        assert edit.read_text() == "local work"
        demo.rename(sample / "original")
        demo.symlink_to("original")
        assert subprocess.run(["sh", setup]).returncode == 1


@pytest.mark.parametrize("name", ["README.md", "docs/README.md"])
def test_first_paths_precede_installation(name):
    guide = ROOT / name
    text = guide.read_text()
    start = text.split("## Install", 1)[0]
    links = re.findall(r"\]\(([^):\s]+)\)", start)
    prefix = "docs/" if guide.parent == ROOT else ""
    for path in (
        "getting-started.md",
        "onboarding.md",
        "downstream.md#start-with-read-only-verification",
    ):
        assert prefix + path in links
    assert "#local-issue-review-with-pi" not in text


def test_install_choices_and_offline_transfer():
    readme = (ROOT / "README.md").read_text()
    assert "docs/reference.md#offline-installation" in readme
    reference = (ROOT / "docs/reference.md").read_text()
    current = reference.split("## Offline installation")[1].split(
        "### Published v0.6.0 installer"
    )[0]
    from software_factory.distribution import TARGETS

    assert "/releases/latest)" in current
    assert set(re.findall(r"`software-factory-([^\s`]+)\.tar\.gz", current)) == {
        f"VERSION-offline-{target}" for target in TARGETS.values()
    }
    assert "/releases/tag/" not in current
    assert (
        current.index("shasum -a 256 -c -")
        < current.index("tar -xzf")
        < current.index("./install.sh")
    )
    assert "SHA256SUMS" in current
    procedure = reference.split("## Offline verification")[1].split(
        "## Offline installation"
    )[0]
    steps = [
        "sh scripts/build-python-image.sh",
        "sh examples/invoices/build-image.sh",
        "docker image save",
        "sha256sum check-images.tar >",
        "sha256sum -c check-images.tar.sha256 && docker image load",
        "factory doctor --repo .",
        "factory verify --repo .",
    ]
    positions = [procedure.index(step) for step in steps]
    assert positions == sorted(positions)
    assert (
        "python:3.12-slim software-factory-python:local invoices-check:local"
        in procedure
    )
    assert 'factory status --out "$state"' in reference


def test_offline_checksum_failure_stops_before_extraction(tmp_path):
    reference = (ROOT / "docs/reference.md").read_text()
    archive = "software-factory-0.23.0-offline-linux-amd64.tar.gz"
    (tmp_path / archive).touch()
    (tmp_path / "SHA256SUMS").write_text(f"{'0' * 64}  {archive}\n")
    stubs = r"""
    tar() { echo extraction >> calls; return 1; }
    docker() { echo load >> calls; return 1; }
    uv() { echo uv >> calls; return 1; }
    sha256sum() { echo "$FACTORY_OFFLINE/$UV_OFFLINE" >> calls; return 1; }
    """
    for section in ("## Offline installation", "### Disconnected image load"):
        block = reference.split(section, 1)[1].split("```sh\n", 1)[1].split("```", 1)[0]
        result = subprocess.run(
            ["/bin/sh"],
            input=stubs + block,
            cwd=tmp_path,
            text=True,
            env={"PATH": "/usr/bin:/bin", "FACTORY_OFFLINE": "1", "UV_OFFLINE": "1"},
        )
        assert result.returncode != 0
        assert (tmp_path / "calls").read_text() == "1/1\n"
        (tmp_path / "calls").unlink()


@pytest.mark.parametrize(
    "scenario, diagnostic",
    [
        ("ready", ""),
        ("missing", "transfer python:3.12-slim"),
        ("import", "pytest"),
        ("connected", ""),
    ],
)
def test_shipping_preparation(tmp_path, scenario, diagnostic):
    guide = (ROOT / "docs/getting-started.md").read_text().split("## 2.")[0]
    offline, connected = guide.split("### Connected preparation")
    connected, shared = connected.split("### Local checks")
    blocks = re.findall(
        r"```sh\n(.*?)```",
        (connected if scenario == "connected" else offline) + shared,
        re.S,
    )
    # No executable search path. Only the documented local operations may succeed.
    stubs = r"""
    record() { echo "$FACTORY_OFFLINE/$UV_OFFLINE $*" >> calls; }
    factory() { record factory "$@"; [ "$*" = --help ]; }
    docker() {
        record docker "$@"
        case "$*" in
            'image inspect python:3.12-slim') [ "$scenario" != missing ] && [ "$prepared" = yes ] ;;
            'image inspect software-factory-python:local') return 0 ;;
            'pull python:3.12-slim') [ "$scenario" = connected ] ;;
            'run --rm --pull=never --network=none '*) [ "$scenario" != import ] ;;
            *) return 99 ;;
        esac
    }
    sh() { record sh "$@"; [ "$scenario:$*" = connected:scripts/build-python-image.sh ]; }
    """
    online = scenario == "connected"
    result = subprocess.run(
        ["/bin/sh", "-eu"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={
            "PATH": "",
            "scenario": scenario,
            "prepared": "no" if online else "yes",
            "FACTORY_OFFLINE": "0" if online else "1",
            "UV_OFFLINE": "0" if online else "1",
        },
        input=stubs + "\nprepared=yes\n".join(blocks),
    )
    assert result.returncode == int(bool(diagnostic)), result.stderr
    assert diagnostic in result.stderr
    calls = (tmp_path / "calls").read_text().splitlines()
    if online:
        assert calls[:3] == [
            "0/0 docker image inspect python:3.12-slim",
            "0/0 docker pull python:3.12-slim",
            "0/0 sh scripts/build-python-image.sh",
        ]
        calls = calls[3:]
    assert calls[:2] == [
        "1/1 factory --help",
        "1/1 docker image inspect python:3.12-slim",
    ]
    if scenario == "missing":
        assert len(calls) == 2
    else:
        assert len(calls) == 4
        assert calls[2] == "1/1 docker image inspect software-factory-python:local"
        assert calls[3].startswith("1/1 docker run --rm --pull=never --network=none ")


def public_paths(group, prefix=""):
    for name, command in getattr(group, "commands", {}).items():
        if not command.hidden:
            yield prefix + name
            yield from public_paths(command, prefix + name + " ")


def documented(index):
    paths = set()
    for row in index.strip().splitlines():
        parent, *commands = row.split()
        if parent != ".":
            paths.add(parent)
        paths.update(
            name if parent == "." else parent + " " + name for name in commands
        )
    return paths


def test_public_index():

    cli = get_command(app)
    text = (ROOT / "docs/reference.md").read_text().split("### Public command index")[1]
    index = text.split("```text")[1].split("```")[0]
    assert set(public_paths(cli)) == documented(index)
    cli.add_command(cli.commands["verify"], "unlisted")
    assert set(public_paths(cli)) - documented(index) == {"unlisted"}
    assert set(public_paths(cli)) == documented(index.strip() + "\n. unlisted")


def test_issue_role_guide():
    import tomllib

    from software_factory.agents.roles import ROLES
    from software_factory.issue_delivery import Grant

    guide = (ROOT / "docs/reference.md").read_text()
    catalog = guide.split("### Issue agents")[1].split("### ")[0]
    for name, roles in ROLES.items():
        assert f"| {name} | {', '.join(roles)} |" in catalog
    compatibility = guide.split("### Local issue review with Pi")[1].split("### ")[0]
    assert "Deprecated" in compatibility
    assert "fresh authorization" in compatibility
    assert "never substitutes providers" in compatibility
    fragment = tomllib.loads(compatibility.split("```toml")[1].split("```")[0])
    parsed = Grant(
        host="github.com",
        target="a/b",
        repository_id=1,
        base="trunk",
        checkout="example",
        state="state",
        verification="checks",
        allowed_paths=["sample.py"],
        acceptance_criteria=["correct"],
        **fragment,
    )
    assert parsed.agents.reviewer.agent == "pi"
    assert parsed.agents.reviewer.profile == "plain"
    assert not (parsed.publish or parsed.merge)


def test_operator_guides():
    import tomllib

    from software_factory.issue_delivery import Grant
    from software_factory.maintenance.operations import Plan
    from software_factory.maintenance.rules import Policy

    def examples(name):
        text = (ROOT / "docs" / name).read_text()
        return [
            tomllib.loads(raw) for raw in re.findall(r"```toml\n(.*?)```", text, re.S)
        ]

    delivery = examples("github-delivery.md")
    policy = next(item for item in delivery if "checkout" in item)
    gates = next(item for item in delivery if "decision_actions" in item)
    overrides = next(item for item in delivery if "issue_agents" in item)
    grant = Grant.model_validate(policy | overrides)
    assert not grant.decision_actions
    configured = Grant.model_validate(policy | overrides | gates)
    assert configured.decision_actions == ["execute", "create", "merge"]
    assert not configured.enforce_decisions
    from software_factory.decision_rules import Policy as Actions

    actions = next(t for t in examples("reference.md") if "gates" in t)
    assert Actions.model_validate(actions).expected.requirements[0].id == "R1"
    assert not (grant.execute or grant.publish or grant.merge)
    assert grant.issue_agents["200"]["reviewer"].agent == "copilot"
    from software_factory.harness.config import Harness
    from software_factory.maintenance.comparison import Experiment

    maintenance = examples("maintenance.md")
    mapping = next(item for item in maintenance if "interfaces" in item)
    verification = next(item for item in maintenance if "harness" in item)
    experiment = next(item for item in maintenance if "component" in item)
    plan = Experiment.model_validate(experiment)
    profile = Harness.model_validate(verification["harness"])
    assert (
        profile.data.command == ["python", "-B", plan.path]
        and profile.test_integrity.mode == "enforce"
    )
    assert Policy.model_validate(mapping).interfaces[0].guide == "Guide.md"
    (cleanup,) = examples("cleanup.md")
    assert [r.name for r in Plan.model_validate(cleanup).removals] == [
        "test_duplicate",
        "test_preview",
    ]
    readme = (ROOT / "README.md").read_text()
    assert re.search(r"automatic merg(?:e|ing).*off by default", readme, re.I)
    assert "never merges" not in readme.lower()


@pytest.mark.parametrize("guide", GUIDES, ids=lambda path: str(path.relative_to(ROOT)))
def test_structured_examples_parse(guide):
    for block in re.finditer(
        r"^```(toml|json)(?: [^\n]+)?\n(.*?)^```", guide.read_text(), re.M | re.S
    ):
        parser = tomllib.loads if block[1] == "toml" else json.loads
        parser(block[2])


def test_mapped_documentation_defaults_and_examples():
    """Reuse the shipped static checker against current, not committed, sources."""
    from software_factory.maintenance.rules import Policy, analyze

    policy = Policy.model_validate(
        tomllib.loads((ROOT / ".factory/maintenance.toml").read_text())
    )
    files = {
        path: (ROOT / path).read_text()
        for interface in policy.interfaces
        for path in (interface.source, interface.guide)
    }
    issues, *_ = analyze(files, set(), Policy(version=1, interfaces=policy.interfaces))
    rules = {"DOC_COMMAND", "DOC_OPTION", "DOC_CONFIG", "DOC_DEFAULT", "DOC_GUIDE"}
    assert not [item for item in issues.values() if item["rule"] in rules]


@pytest.mark.parametrize("default", ["2", '"1"'])
def test_mapped_documentation_rejects_stale_or_wrong_type_defaults(default):
    from software_factory.maintenance.rules import Policy, analyze

    policy = Policy(
        version=1,
        interfaces=[
            dict(
                source="options.py",
                symbol="Options",
                settings=["jobs"],
                guide="guide.md",
            )
        ],
    )
    files = {
        "options.py": "class Options:\n    jobs: int = 1\n",
        "guide.md": f"| `Options.jobs` | `{default}` |\n```toml Options\njobs = 1\n```\n",
    }
    issues, *_ = analyze(files, set(), policy)
    assert {item["rule"] for item in issues.values()} == {"DOC_DEFAULT"}


def test_mapped_documentation_rejects_wrong_type_toml():
    from software_factory.maintenance.rules import Policy, analyze

    policy = Policy(
        version=1,
        interfaces=[
            dict(
                source="options.py",
                symbol="Options",
                settings=["jobs"],
                guide="guide.md",
            )
        ],
    )
    files = {
        "options.py": "class Options:\n    jobs: int = 1\n",
        "guide.md": '| `Options.jobs` | `1` |\n```toml Options\njobs = "1"\n```\n',
    }
    issues, *_ = analyze(files, set(), policy)
    assert {item["rule"] for item in issues.values()} == {"DOC_CONFIG"}


def test_current_self_profiles_match_package_version():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    config = tomllib.loads((ROOT / ".factory/config.toml").read_text())
    images = {item["image"] for item in config["harness"]["commands"]}
    for name in ("discovery-check.toml", "metrics-check.toml"):
        profile = tomllib.loads((ROOT / "benchmarks/self" / name).read_text())
        images.add(profile["image"])
    assert images == {f"software-factory-self:{version}"}


def test_release_asset_mapping_matches_current_installation_section():
    from software_factory.maintenance.rules import Policy, analyze

    policy = Policy.model_validate(
        tomllib.loads((ROOT / ".factory/maintenance.toml").read_text())
    )
    guide = policy.release.guide
    files = {guide: (ROOT / guide).read_text()}
    issues, *_ = analyze(files, set(), Policy(version=1, release=policy.release))
    assert not [item for item in issues.values() if item["rule"] == "DOC_INSTALL"]
    # A stale archive inside the authoritative current section must be detected.
    files[guide] = files[guide].replace(
        policy.release.heading,
        policy.release.heading + "\nsoftware-factory-0.0.1-offline-linux-amd64.tar.gz",
        1,
    )
    issues, *_ = analyze(files, set(), Policy(version=1, release=policy.release))
    assert any(item["rule"] == "DOC_INSTALL" for item in issues.values())


def test_maintenance_maps_onboarding_reader_actions():
    policy = tomllib.loads((ROOT / ".factory/maintenance.toml").read_text())
    interfaces = {item["symbol"]: item for item in policy["interfaces"]}
    assert "docs/onboarding.md" in interfaces["onboard"]["related"]
    assert "docs/onboarding.md" in interfaces["doctor"]["related"]
    for guide in policy["review_paths"].values():
        assert (ROOT / guide).is_file()
    for example in policy["examples"]:
        assert (ROOT / example["file"]).read_text().count(example["heading"]) == 1


def test_onboarding_lists_repository_configuration_ownership():
    guide = (ROOT / "docs/onboarding.md").read_text()
    configuration_paths = {
        node.value
        for source in (ROOT / "src/software_factory").rglob("*.py")
        for node in ast.walk(ast.parse(source.read_text()))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and re.fullmatch(r"\.factory/[a-z_-]+\.toml", node.value)
    }
    assert configuration_paths
    row_names = [row.split("|")[1] for row in guide.splitlines() if row.startswith("|")]
    for path in configuration_paths:
        assert any(f"`{path}`" in cell for cell in row_names), path


def stale_publication_claim(text, version):
    return bool(
        re.search(rf"\bv?{re.escape(version)}\b[^.!?]*\bunpublished\b", text, re.I)
    )


@pytest.mark.parametrize(
    "text",
    [
        "v0.21.2 remains unpublished",
        "v0.21.2 is unpublished.",
        "0.21.2 remains\nunpublished",
    ],
)
def test_published_baseline_guard_rejects_stale_claim(text):
    assert stale_publication_claim(text, "0.21.2")
    assert not stale_publication_claim("v0.21.2 was published on 2026-12-30.", "0.21.2")
    assert not stale_publication_claim("v0.22.0 is unpublished.", "0.21.2")


@pytest.mark.parametrize(
    "path, anchor",
    [
        ("AGENTS.md", "working-on-software-factory"),
        ("docs/README.md", "software-factory-documentation"),
        (
            "scripts/offline/README.md",
            "software-factory-offline-installation-and-upgrades",
        ),
    ],
)
def test_rebranded_guides_preserve_historical_anchors(path, anchor):
    files = {
        "compatibility.md": f"[Historical entry]({path}#{anchor})",
        path: (ROOT / path).read_text(),
    }
    assert not [
        item for item in link_findings(files) if item["path"] == "compatibility.md"
    ]


def test_published_baseline_is_not_labeled_unpublished():
    policy = tomllib.loads((ROOT / ".factory/maintenance.toml").read_text())
    published = policy["release"]["version"]
    for name in (
        "README.md",
        "docs/README.md",
        "docs/downstream.md",
        "docs/downstream-pilot.md",
    ):
        text = (ROOT / name).read_text()
        assert not stale_publication_claim(text, "0.21.2"), name
        assert not stale_publication_claim(text, published), name
        if name.endswith("README.md"):
            assert f"v{published}" in text, name
