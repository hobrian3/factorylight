"""Exercise the actual Ubuntu collection step with local Actions artifacts."""

import hashlib
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest


@pytest.mark.skipif(
    not shutil.which("sha256sum"), reason="Ubuntu collection needs sha256sum"
)
@pytest.mark.parametrize(
    "fault",
    [
        None,
        "missing-linux-amd64",
        "missing-macos-arm64",
        "wrong-wheel",
        "bad-archive",
        "extra-row",
    ],
)
def test_release_collection(tmp_path, fault):
    workflow = Path(__file__).parents[1] / ".github/workflows/release.yml"
    step = workflow.read_text().split("- name: Combine verified release files\n")[1]
    script = textwrap.dedent(step.split("run: |\n")[1].split("\n      - uses:")[0])
    artifacts = tmp_path / "artifacts"
    standard = artifacts / "standard"
    standard.mkdir(parents=True)

    def artifact(directory, name):
        data = name.encode()
        (directory / name).write_bytes(data)
        return f"{hashlib.sha256(data).hexdigest()}  {name}\n"

    sums = artifact(standard, "software_factory-1.2.3-py3-none-any.whl")
    sums += artifact(standard, "software_factory-1.2.3.tar.gz")
    (standard / "SHA256SUMS").write_text(sums)
    expected = sums
    for target in ("linux-amd64", "macos-arm64"):
        if fault == f"missing-{target}":
            continue
        native = artifacts / f"offline-{target}"
        native.mkdir()
        name = f"software-factory-1.2.3-offline-{target}.tar.gz"
        row = artifact(native, name)
        expected += row
        manifest = sums + row
        if fault == "wrong-wheel":
            manifest = "0" * 64 + manifest[64:]
        if fault == "bad-archive":
            (native / name).write_bytes(b"changed")
        if fault == "extra-row":
            manifest += row
        (native / "SHA256SUMS").write_text(manifest)

    # Emulate both named downloads and the original wildcard download.
    stub = """
    gh() {
      if [ "$6" = -p ]; then
        mkdir "$9"
        cp -r artifacts/offline-* "$9/"
      else
        cp -r "artifacts/$7" "$9"
      fi
    }
    """
    result = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", stub + script],
        cwd=tmp_path,
        env={
            "GITHUB_REF_NAME": "v1.2.3",
            "GITHUB_RUN_ID": "123",
            "GITHUB_REPOSITORY": "org/repo",
        },
    )
    if fault:
        assert result.returncode != 0
    else:
        assert result.returncode == 0
        assert (tmp_path / "dist/SHA256SUMS").read_text() == expected
