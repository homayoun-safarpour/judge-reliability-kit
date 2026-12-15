"""The version is written in three files, and the old name must not come back."""

import re
import sys
from pathlib import Path

import judge_reliability_kit

if sys.version_info >= (3, 11):
    import tomllib
else:  # Python 3.10 has no tomllib; read the one line this test needs.
    tomllib = None

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def _pyproject_version() -> str:
    if tomllib is not None:
        return tomllib.loads(PYPROJECT)["project"]["version"]
    return re.search(r'^version = "([^"]+)"$', PYPROJECT, flags=re.MULTILINE).group(1)


def test_package_version_matches_pyproject():
    assert judge_reliability_kit.__version__ == _pyproject_version()


def test_citation_version_matches_pyproject():
    text = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    found = re.findall(r'^version: "([^"]+)"$', text, flags=re.MULTILINE)
    assert found == [_pyproject_version()]


def test_command_and_package_do_not_use_the_taken_name():
    assert 'judge-reliability-kit = "judge_reliability_kit.cli:main"' in PYPROJECT
    assert 'packages = ["src/judge_reliability_kit"]' in PYPROJECT
    assert not (ROOT / "src" / "judgekit").exists()
    scripts = PYPROJECT.split("[project.scripts]", 1)[1].split("[", 1)[0]
    assert [ln.split("=")[0].strip() for ln in scripts.strip().splitlines()] == ["judge-reliability-kit"]
    files = [p for d in ("src", "tests", "examples") for p in sorted((ROOT / d).rglob("*.py"))]
    for path in files:
        if path.name == "test_release_version.py":
            continue
        text = path.read_text(encoding="utf-8")
        assert "import judgekit" not in text, path
        assert "from judgekit" not in text, path


def test_publish_workflow_checks_before_it_uploads():
    text = (ROOT / ".github" / "workflows" / "publish.yml").read_text(encoding="utf-8")
    lines = [ln.strip() for ln in text.splitlines()]
    upload_at = next(i for i, ln in enumerate(lines) if "upload-artifact@" in ln)
    for needed in (
        'test "$TAG" = "v$version"',
        "run: git merge-base --is-ancestor HEAD origin/main",
        'test "$code" -eq 1',
        "python -m pytest -q",
    ):
        assert needed in lines[:upload_at], needed
    assert "url: https://pypi.org/p/judge-reliability-kit" in lines
    assert "workflow_dispatch" not in text


def test_readme_gives_the_pypi_install_line():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "`python -m pip install judge-reliability-kit`" in text
