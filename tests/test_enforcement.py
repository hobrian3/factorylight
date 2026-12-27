import pytest

from software_factory.maintenance import rules


@pytest.mark.parametrize(
    ("rule", "unrelated", "applicable"),
    [
        ("DOC_COMMAND", {"settings": ["jobs"]}, {"command": "demo run"}),
        ("DOC_OPTION", {"settings": ["jobs"]}, {"command": "demo run"}),
        ("DOC_CONFIG", {"command": "demo run"}, {"settings": ["jobs"]}),
    ],
)
def test_enforced_rule_needs_matching_interface(rule, unrelated, applicable):
    mapping = dict(source="demo.py", guide="guide.md")
    for fields, missing in [([unrelated], True), ([unrelated, applicable], False)]:
        policy = rules.Policy(
            version=1,
            enforce=[rule],
            interfaces=[
                dict(mapping, symbol="run" if "command" in item else "Options", **item)
                for item in fields
            ],
        )
        gaps = set()
        rules.analyze({}, gaps, policy)
        assert ("missing_interface_policy" in gaps) is missing


def test_enforced_import_needs_forbidden_prefix():
    boundary = dict(
        source="demo.py",
        decision="decision.md",
        sha256="a" * 64,
        diagram="diagram.md",
        component="Demo",
        relationships={"store": "Store"},
    )
    for forbidden in ([], ["blocked"]):
        policy = rules.Policy(
            version=1,
            enforce=["ARCH_IMPORT"],
            boundaries=[dict(boundary, forbidden=forbidden)],
        )
        gaps = set()
        rules.analyze({"demo.py": "pass"}, gaps, policy)
        assert ("missing_architecture_policy" in gaps) is (not forbidden)
