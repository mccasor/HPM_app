"""Version written by tools/build.py: tag that started the build, or the higher of last tag and code."""
import importlib.util
import subprocess
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("hpm_build", Path(__file__).parent.parent / "tools" / "build.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


@pytest.mark.parametrize("ci_tag,last_tag,base,expected", [
    ("", "v1.1.1", "1.1.5", "1.1.5"),
    ("", "v1.1.10", "1.1.5", "1.1.10"),  # compared as numbers
    ("", "", "1.1.5", "1.1.5"),
    ("v1.1.4", "v1.1.4", "1.1.5", "1.1.4"),  # a release always has the version of its tag
])
def test_version(monkeypatch, ci_tag, last_tag, base, expected):
    monkeypatch.setenv("GITHUB_REF_TYPE", "tag" if ci_tag else "branch")
    monkeypatch.setenv("GITHUB_REF_NAME", ci_tag or "main")
    monkeypatch.setattr(build, "_base_version", lambda: base)
    monkeypatch.setattr(build.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, last_tag + "\n"))
    assert build.resolve_version() == expected
