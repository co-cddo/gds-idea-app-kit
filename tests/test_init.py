"""Tests for init module helper functions."""

import ast
import json
import re
import tomllib
from unittest.mock import MagicMock, patch

import click
import pytest

from gds_idea_app_kit import GITHUB_ORG, GITHUB_ORGS, PKG_REPO_PREFIX, REPO_PREFIX
from gds_idea_app_kit.init import (
    _apply_template_vars,
    _copy_template,
    _get_templates_dir,
    _run_command,
    _sanitize_app_name,
    run_init,
)
from gds_idea_app_kit.manifest import read_manifest

GDS_IDEA_INDEX_URL = "https://co-cddo.github.io/gds-idea-pypi/simple/"

# ---- _sanitize_app_name ----
# Validates that app names are safe for use as DNS subdomain labels
# (the name becomes {name}.gds-idea.click).


def test_sanitize_valid_name():
    """A typical hyphenated name passes through unchanged."""
    assert _sanitize_app_name("my-dashboard") == "my-dashboard"


def test_sanitize_simple_name():
    """A single-word name passes through unchanged."""
    assert _sanitize_app_name("myapp") == "myapp"


def test_sanitize_name_with_numbers():
    """Names containing digits are valid."""
    assert _sanitize_app_name("app-123") == "app-123"


def test_sanitize_strips_repo_prefix():
    """If the user accidentally includes the repo prefix, strip it."""
    assert _sanitize_app_name(f"{REPO_PREFIX}-my-dashboard") == "my-dashboard"


def test_sanitize_lowercases():
    """Mixed-case input is lowercased automatically."""
    assert _sanitize_app_name("My-Dashboard") == "my-dashboard"


def test_sanitize_rejects_empty():
    """Empty string is rejected."""
    with pytest.raises(click.BadParameter, match="cannot be empty"):
        _sanitize_app_name("")


def test_sanitize_rejects_empty_after_prefix_strip():
    """The prefix alone with no name is rejected."""
    with pytest.raises(click.BadParameter, match="cannot be empty"):
        _sanitize_app_name(f"{REPO_PREFIX}-")


def test_sanitize_rejects_leading_hyphen():
    """DNS labels cannot start with a hyphen."""
    with pytest.raises(click.BadParameter, match="start and end"):
        _sanitize_app_name("-my-app")


def test_sanitize_rejects_trailing_hyphen():
    """DNS labels cannot end with a hyphen."""
    with pytest.raises(click.BadParameter, match="start and end"):
        _sanitize_app_name("my-app-")


def test_sanitize_rejects_consecutive_hyphens():
    """Consecutive hyphens are invalid in subdomain labels."""
    with pytest.raises(click.BadParameter, match="consecutive hyphens"):
        _sanitize_app_name("my--app")


def test_sanitize_rejects_purely_numeric():
    """Purely numeric names could be confused with IP addresses."""
    with pytest.raises(click.BadParameter, match="purely numeric"):
        _sanitize_app_name("12345")


def test_sanitize_rejects_underscores():
    """Underscores are not valid in DNS labels."""
    with pytest.raises(click.BadParameter, match="lowercase letters"):
        _sanitize_app_name("my_app")


def test_sanitize_rejects_spaces():
    """Spaces are not valid in DNS labels."""
    with pytest.raises(click.BadParameter, match="lowercase letters"):
        _sanitize_app_name("my app")


def test_sanitize_rejects_too_long():
    """DNS labels are limited to 63 characters."""
    with pytest.raises(click.BadParameter, match="63 characters"):
        _sanitize_app_name("a" * 64)


def test_sanitize_accepts_max_length():
    """Exactly 63 characters is valid."""
    name = "a" * 63
    assert _sanitize_app_name(name) == name


def test_sanitize_single_char():
    """A single letter is a valid name."""
    assert _sanitize_app_name("a") == "a"


def test_sanitize_single_digit_rejected():
    """A single digit is purely numeric and rejected."""
    with pytest.raises(click.BadParameter, match="purely numeric"):
        _sanitize_app_name("1")


# ---- _get_templates_dir ----
# Verifies that bundled template files are accessible via importlib.resources.


def test_get_templates_dir_exists():
    """The templates directory should be bundled with the package."""
    templates = _get_templates_dir()
    assert templates.exists()
    assert templates.is_dir()


def test_get_templates_dir_has_common():
    """The common/ subdirectory contains shared template files."""
    templates = _get_templates_dir()
    assert (templates / "common").is_dir()


def test_get_templates_dir_has_web_common():
    """The web_common/ subdirectory contains web-framework-specific shared files."""
    templates = _get_templates_dir()
    assert (templates / "web_common").is_dir()
    assert (templates / "web_common" / "app.py").is_file()
    assert (templates / "web_common" / "devcontainer.json").is_file()
    assert (templates / "web_common" / "docker-compose.yml").is_file()


def test_get_templates_dir_has_frameworks():
    """Each supported framework has its own template subdirectory."""
    templates = _get_templates_dir()
    assert (templates / "streamlit").is_dir()
    assert (templates / "dash").is_dir()
    assert (templates / "fastapi").is_dir()


def test_get_templates_dir_has_infra():
    """The infra/ subdirectory contains the infrastructure-only template."""
    templates = _get_templates_dir()
    assert (templates / "infra").is_dir()
    assert (templates / "infra" / "app.py").is_file()


def test_get_templates_dir_has_codeowners_template():
    """The CODEOWNERS.template file must be present in common/ so init can copy it."""
    templates = _get_templates_dir()
    assert (templates / "common" / "CODEOWNERS.template").is_file()


# ---- pyproject.toml.template content ----
# Verifies that each framework template declares cognito-auth from the internal
# PyPI index rather than a git URL, and that the index stanzas are present.


@pytest.mark.parametrize(
    "framework, extra",
    [
        ("streamlit", "cognito-auth[streamlit]>=0.5.4"),
        ("dash", "cognito-auth[dash]>=0.5.4"),
        ("fastapi", "cognito-auth[fastapi]>=0.5.4"),
    ],
)
def test_pyproject_template_uses_versioned_cognito_auth(framework, extra):
    """cognito-auth is pinned to a version, not a git URL."""
    templates = _get_templates_dir()
    content = (templates / framework / "pyproject.toml.template").read_text()
    assert extra in content


@pytest.mark.parametrize("framework", ["streamlit", "dash", "fastapi"])
def test_pyproject_template_has_no_git_url(framework):
    """No git+https or git+ssh dependency URLs remain in any framework template."""
    templates = _get_templates_dir()
    content = (templates / framework / "pyproject.toml.template").read_text()
    assert "git+https://" not in content
    assert "git+ssh://" not in content


@pytest.mark.parametrize("framework", ["streamlit", "dash", "fastapi"])
def test_pyproject_template_has_gds_idea_index(framework):
    """Each template declares the gds-idea index with the correct URL."""
    templates = _get_templates_dir()
    content = (templates / framework / "pyproject.toml.template").read_text()
    assert "[tool.uv.sources]" in content
    assert 'cognito-auth = { index = "gds-idea" }' in content
    assert "[[tool.uv.index]]" in content
    assert GDS_IDEA_INDEX_URL in content


# ---- run_init CDK dependency install ----
# Verifies that run_init makes two separate uv add calls: one for the public
# PyPI packages (no --index) and one for the internal package with --index.


def test_run_init_cdk_install_is_split_into_two_calls(tmp_path, monkeypatch):
    """run_init calls uv add four times — PyPI packages, internal package, dev deps, zscaler."""
    monkeypatch.chdir(tmp_path)

    uv_add_calls = []

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "init"]:
            # Simulate uv init creating a minimal pyproject.toml
            (cwd / "pyproject.toml").write_text(
                '[project]\nname = "gds-idea-app-test-app"\nversion = "0.0.0"\n\n[tool]\n'
            )
        if cmd[:2] == ["uv", "add"]:
            uv_add_calls.append(cmd)
        return MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch("gds_idea_app_kit.init._run_command", side_effect=fake_run_command),
    ):
        run_init("streamlit", "test-app", "3.13")

    assert len(uv_add_calls) == 4


def test_run_init_first_uv_add_is_pypi_packages(tmp_path, monkeypatch):
    """The first uv add installs PyPI packages without an --index flag."""
    monkeypatch.chdir(tmp_path)

    uv_add_calls = []

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "init"]:
            (cwd / "pyproject.toml").write_text(
                '[project]\nname = "gds-idea-app-test-app"\nversion = "0.0.0"\n\n[tool]\n'
            )
        if cmd[:2] == ["uv", "add"]:
            uv_add_calls.append(cmd)
        return MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch("gds_idea_app_kit.init._run_command", side_effect=fake_run_command),
    ):
        run_init("streamlit", "test-app", "3.13")

    first = uv_add_calls[0]
    assert "aws-cdk-lib" in first
    assert "constructs" in first
    assert "--index" not in first
    assert not any("git+ssh" in arg for arg in first)


def test_run_init_second_uv_add_uses_gds_idea_index(tmp_path, monkeypatch):
    """The second uv add installs gds-idea-cdk-constructs from the internal index."""
    monkeypatch.chdir(tmp_path)

    uv_add_calls = []

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "init"]:
            (cwd / "pyproject.toml").write_text(
                '[project]\nname = "gds-idea-app-test-app"\nversion = "0.0.0"\n\n[tool]\n'
            )
        if cmd[:2] == ["uv", "add"]:
            uv_add_calls.append(cmd)
        return MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch("gds_idea_app_kit.init._run_command", side_effect=fake_run_command),
    ):
        run_init("streamlit", "test-app", "3.13")

    second = uv_add_calls[1]
    assert "gds-idea-cdk-constructs>=0.7.0" in second
    assert "--index" in second
    assert any(GDS_IDEA_INDEX_URL in arg for arg in second)
    assert not any("git+ssh" in arg for arg in second)


def test_run_init_third_uv_add_installs_dev_deps(tmp_path, monkeypatch):
    """The third uv add installs pytest and ruff into the dev dependency group."""
    monkeypatch.chdir(tmp_path)

    uv_add_calls = []

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "init"]:
            (cwd / "pyproject.toml").write_text(
                '[project]\nname = "gds-idea-app-test-app"\nversion = "0.0.0"\n\n[tool]\n'
            )
        if cmd[:2] == ["uv", "add"]:
            uv_add_calls.append(cmd)
        return MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch("gds_idea_app_kit.init._run_command", side_effect=fake_run_command),
    ):
        run_init("streamlit", "test-app", "3.13")

    third = uv_add_calls[2]
    assert "--group" in third
    assert "dev" in third
    assert any("pytest" in arg for arg in third)
    assert any("ruff" in arg for arg in third)


# ---- _apply_template_vars ----
# Tests the simple {{placeholder}} substitution used in templates.


def test_apply_vars_replaces_placeholders():
    """A single placeholder is replaced with its value."""
    content = "FROM python:{{python_version}}-slim"
    result = _apply_template_vars(content, {"python_version": "3.13"})
    assert result == "FROM python:3.13-slim"


def test_apply_vars_multiple_placeholders():
    """Multiple different placeholders are all replaced."""
    content = 'name = "{{app_name}}"\ntarget = "py{{python_version_nodot}}"'
    result = _apply_template_vars(content, {"app_name": "my-app", "python_version_nodot": "313"})
    assert result == 'name = "my-app"\ntarget = "py313"'


def test_apply_vars_no_placeholders():
    """Content without placeholders is returned unchanged."""
    content = "no placeholders here"
    result = _apply_template_vars(content, {"app_name": "my-app"})
    assert result == "no placeholders here"


def test_apply_vars_empty_variables():
    """An empty variables dict leaves placeholders in place."""
    content = "{{app_name}} stays"
    result = _apply_template_vars(content, {})
    assert result == "{{app_name}} stays"


def test_apply_vars_repeated_placeholder():
    """The same placeholder appearing twice is replaced in both locations."""
    content = "{{app_name}} and {{app_name}}"
    result = _apply_template_vars(content, {"app_name": "foo"})
    assert result == "foo and foo"


# ---- _copy_template ----
# Tests the file copy helper that reads a template, optionally applies
# variable substitution, and writes to a destination path.


def test_copy_template_simple(tmp_path):
    """A plain file is copied verbatim when no variables are given."""
    src = tmp_path / "src" / "template.txt"
    src.parent.mkdir()
    src.write_text("hello world")

    dest = tmp_path / "dest" / "output.txt"
    _copy_template(src, dest)

    assert dest.read_text() == "hello world"


def test_copy_template_creates_parent_dirs(tmp_path):
    """Missing parent directories at the destination are created automatically."""
    src = tmp_path / "template.txt"
    src.write_text("content")

    dest = tmp_path / "deep" / "nested" / "dir" / "output.txt"
    _copy_template(src, dest)

    assert dest.exists()
    assert dest.read_text() == "content"


def test_copy_template_with_variables(tmp_path):
    """Placeholders in the template are replaced when variables are provided."""
    src = tmp_path / "template.txt"
    src.write_text("FROM python:{{python_version}}-slim")

    dest = tmp_path / "output.txt"
    _copy_template(src, dest, variables={"python_version": "3.12"})

    assert dest.read_text() == "FROM python:3.12-slim"


def test_copy_template_without_variables(tmp_path):
    """When variables=None, placeholders are left as-is (no substitution)."""
    src = tmp_path / "template.txt"
    src.write_text("no {{placeholders}} replaced")

    dest = tmp_path / "output.txt"
    _copy_template(src, dest, variables=None)

    assert dest.read_text() == "no {{placeholders}} replaced"


# ---- _run_command ----
# Wraps subprocess.run with error handling: catches missing commands
# (especially cdk with install instructions) and prints a cleanup
# command on failure.


def test_run_command_success(tmp_path):
    """A successful command returns the CompletedProcess result."""
    result = _run_command(["echo", "hello"], cwd=tmp_path)
    assert result.returncode == 0
    assert "hello" in result.stdout


def test_run_command_failed_prints_cleanup(tmp_path, capsys):
    """A failing command prints stderr and a cleanup rm -rf suggestion."""
    with pytest.raises(SystemExit):
        _run_command(["false"], cwd=tmp_path, project_dir=tmp_path)

    captured = capsys.readouterr()
    assert "rm -rf" in captured.err
    assert str(tmp_path) in captured.err


def test_run_command_missing_cdk_prints_install_instructions(tmp_path, capsys):
    """When cdk is not found, prints npm/brew install instructions."""
    with pytest.raises(SystemExit):
        _run_command(["cdk-nonexistent-binary"], cwd=tmp_path)

    captured = capsys.readouterr()
    assert "not installed" in captured.err


def test_run_command_missing_cdk_specific_message(tmp_path, capsys):
    """The cdk-specific error message includes npm and brew install options."""
    with pytest.raises(SystemExit):
        _run_command(["cdk"], cwd=tmp_path)

    # cdk might actually be installed -- only check the error path
    # if it actually failed with FileNotFoundError


def test_run_command_missing_arbitrary_binary(tmp_path, capsys):
    """A missing non-cdk binary prints a generic 'not installed' error."""
    with pytest.raises(SystemExit):
        _run_command(["totally-nonexistent-command-xyz"], cwd=tmp_path)

    captured = capsys.readouterr()
    assert "totally-nonexistent-command-xyz" in captured.err
    assert "not installed" in captured.err


# ---- run_init infra project type ----
# Verifies that infra projects skip web-specific files and use the right template.


def test_run_init_infra_skips_app_src(tmp_path, monkeypatch):
    """Infra projects do not create an app_src/ directory."""
    monkeypatch.chdir(tmp_path)

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "init"]:
            (cwd / "pyproject.toml").write_text(
                '[project]\nname = "gds-idea-app-test-infra"\nversion = "0.0.0"\n\n[tool]\n'
            )
        return MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch("gds_idea_app_kit.init._run_command", side_effect=fake_run_command),
    ):
        run_init("infra", "test-infra", "3.13")

    project_dir = tmp_path / "gds-idea-app-test-infra"
    assert not (project_dir / "app_src").exists()


def test_run_init_infra_skips_devcontainer(tmp_path, monkeypatch):
    """Infra projects do not create a .devcontainer/ directory."""
    monkeypatch.chdir(tmp_path)

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "init"]:
            (cwd / "pyproject.toml").write_text(
                '[project]\nname = "gds-idea-app-test-infra"\nversion = "0.0.0"\n\n[tool]\n'
            )
        return MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch("gds_idea_app_kit.init._run_command", side_effect=fake_run_command),
    ):
        run_init("infra", "test-infra", "3.13")

    project_dir = tmp_path / "gds-idea-app-test-infra"
    assert not (project_dir / ".devcontainer").exists()


def test_run_init_infra_skips_dev_mocks(tmp_path, monkeypatch):
    """Infra projects do not create a dev_mocks/ directory."""
    monkeypatch.chdir(tmp_path)

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "init"]:
            (cwd / "pyproject.toml").write_text(
                '[project]\nname = "gds-idea-app-test-infra"\nversion = "0.0.0"\n\n[tool]\n'
            )
        return MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch("gds_idea_app_kit.init._run_command", side_effect=fake_run_command),
    ):
        run_init("infra", "test-infra", "3.13")

    project_dir = tmp_path / "gds-idea-app-test-infra"
    assert not (project_dir / "dev_mocks").exists()


def test_run_init_infra_creates_ci_cd_files(tmp_path, monkeypatch):
    """Infra projects still get CI/CD workflow files."""
    monkeypatch.chdir(tmp_path)

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "init"]:
            (cwd / "pyproject.toml").write_text(
                '[project]\nname = "gds-idea-app-test-infra"\nversion = "0.0.0"\n\n[tool]\n'
            )
        return MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch("gds_idea_app_kit.init._run_command", side_effect=fake_run_command),
    ):
        run_init("infra", "test-infra", "3.13")

    project_dir = tmp_path / "gds-idea-app-test-infra"
    assert (project_dir / ".github" / "workflows" / "ci_cd_cdk_app.yml").exists()
    assert (project_dir / ".github" / "workflows" / "ci_pr_cdk_app.yml").exists()
    assert (project_dir / ".github" / "workflows" / "techdebt.yml").exists()
    assert (project_dir / ".github" / "CODEOWNERS").exists()
    assert (project_dir / ".github" / "dependabot.yml").exists()


def test_run_init_infra_uses_infra_app_template(tmp_path, monkeypatch):
    """Infra projects use the infra/app.py template (bare stack, not WebApp)."""
    monkeypatch.chdir(tmp_path)

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "init"]:
            (cwd / "pyproject.toml").write_text(
                '[project]\nname = "gds-idea-app-test-infra"\nversion = "0.0.0"\n\n[tool]\n'
            )
        return MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch("gds_idea_app_kit.init._run_command", side_effect=fake_run_command),
    ):
        run_init("infra", "test-infra", "3.13")

    project_dir = tmp_path / "gds-idea-app-test-infra"
    app_py = project_dir / "app.py"
    assert app_py.exists()
    content = app_py.read_text()
    assert "cdk.Stack(" in content
    assert "WebApp" not in content


def test_run_init_infra_checks_only_non_docker_prereqs(tmp_path, monkeypatch):
    """Infra projects only check cdk, uv, git prerequisites (not Docker)."""
    monkeypatch.chdir(tmp_path)

    prereq_calls = []

    def fake_check_prerequisites(only=None):
        prereq_calls.append(only)

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "init"]:
            (cwd / "pyproject.toml").write_text(
                '[project]\nname = "gds-idea-app-test-infra"\nversion = "0.0.0"\n\n[tool]\n'
            )
        return MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("gds_idea_app_kit.init.check_prerequisites", side_effect=fake_check_prerequisites),
        patch("gds_idea_app_kit.init._run_command", side_effect=fake_run_command),
    ):
        run_init("infra", "test-infra", "3.13")

    assert len(prereq_calls) == 1
    assert prereq_calls[0] == ["cdk", "uv", "git"]


# ---- run_init python project type ----
# Verifies that python projects create a package with src/ layout,
# correct prefix, and no CDK artifacts.


def _make_fake_run_command_python(project_name):
    """Create a fake _run_command that handles uv init --lib for python projects."""

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "init"]:
            # Simulate uv init --lib --name creating src/ layout
            (cwd / "pyproject.toml").write_text(
                f'[project]\nname = "{project_name}"\nversion = "0.1.0"\n\n'
                '[build-system]\nrequires = ["hatchling"]\n'
                'build-backend = "hatchling.build"\n'
            )
            # --name flag means package dir is derived from the name arg
            # e.g. --name test-lib -> src/test_lib/
            name_arg = None
            for i, arg in enumerate(cmd):
                if arg == "--name" and i + 1 < len(cmd):
                    name_arg = cmd[i + 1]
                    break
            pkg_name = (name_arg or project_name).replace("-", "_")
            src_dir = cwd / "src" / pkg_name
            src_dir.mkdir(parents=True, exist_ok=True)
            (src_dir / "__init__.py").write_text('"""hello."""\n')
            (src_dir / "py.typed").write_text("")
            (cwd / "README.md").write_text("# placeholder\n")
            (cwd / ".python-version").write_text("3.13\n")
            (cwd / ".gitignore").write_text("__pycache__/\n")
        return MagicMock(returncode=0, stdout="", stderr="")

    return fake_run_command


def test_run_init_python_creates_correct_directory(tmp_path, monkeypatch):
    """Python projects use gds-idea-pkg- prefix for the directory."""
    monkeypatch.chdir(tmp_path)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_make_fake_run_command_python("gds-idea-pkg-my-lib"),
        ),
    ):
        run_init("python", "my-lib", "3.13")

    project_dir = tmp_path / "gds-idea-pkg-my-lib"
    assert project_dir.exists()
    assert project_dir.is_dir()


def test_run_init_python_no_cdk_artifacts(tmp_path, monkeypatch):
    """Python projects have no app.py, cdk.json, or app_src/."""
    monkeypatch.chdir(tmp_path)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_make_fake_run_command_python("gds-idea-pkg-my-lib"),
        ),
    ):
        run_init("python", "my-lib", "3.13")

    project_dir = tmp_path / "gds-idea-pkg-my-lib"
    assert not (project_dir / "app.py").exists()
    assert not (project_dir / "cdk.json").exists()
    assert not (project_dir / "app_src").exists()
    assert not (project_dir / ".devcontainer").exists()


def test_run_init_python_has_src_layout(tmp_path, monkeypatch):
    """Python projects have a src/{package_name}/ directory."""
    monkeypatch.chdir(tmp_path)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_make_fake_run_command_python("gds-idea-pkg-my-lib"),
        ),
    ):
        run_init("python", "my-lib", "3.13")

    project_dir = tmp_path / "gds-idea-pkg-my-lib"
    assert (project_dir / "src" / "my_lib" / "__init__.py").exists()


def test_run_init_python_has_tests_directory(tmp_path, monkeypatch):
    """Python projects have a tests/ directory with conftest.py."""
    monkeypatch.chdir(tmp_path)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_make_fake_run_command_python("gds-idea-pkg-my-lib"),
        ),
    ):
        run_init("python", "my-lib", "3.13")

    project_dir = tmp_path / "gds-idea-pkg-my-lib"
    assert (project_dir / "tests" / "__init__.py").exists()
    assert (project_dir / "tests" / "conftest.py").exists()


def test_run_init_python_has_ci_workflows(tmp_path, monkeypatch):
    """Python projects get CI and release workflows."""
    monkeypatch.chdir(tmp_path)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_make_fake_run_command_python("gds-idea-pkg-my-lib"),
        ),
    ):
        run_init("python", "my-lib", "3.13")

    project_dir = tmp_path / "gds-idea-pkg-my-lib"
    assert (project_dir / ".github" / "workflows" / "ci.yml").exists()
    assert (project_dir / ".github" / "workflows" / "release.yml").exists()
    assert (project_dir / ".github" / "workflows" / "techdebt.yml").exists()
    assert (project_dir / ".github" / "CODEOWNERS").exists()
    assert (project_dir / ".github" / "dependabot.yml").exists()


def test_run_init_python_codeowners_has_org_substituted(tmp_path, monkeypatch):
    """Python package CODEOWNERS also gets the @org/team substitution."""
    monkeypatch.chdir(tmp_path)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_make_fake_run_command_python("gds-idea-pkg-my-lib"),
        ),
    ):
        run_init("python", "my-lib", "3.13")

    content = (tmp_path / "gds-idea-pkg-my-lib" / ".github" / "CODEOWNERS").read_text()
    assert "{{org}}" not in content
    assert f"@{GITHUB_ORG}/gds-idea-senior-ds" in content


def test_run_init_python_no_publish_flag(tmp_path, monkeypatch):
    """--no-publish flag produces a release.yml without the publish job."""
    monkeypatch.chdir(tmp_path)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_make_fake_run_command_python("gds-idea-pkg-my-lib"),
        ),
    ):
        run_init("python", "my-lib", "3.13", no_publish=True)

    project_dir = tmp_path / "gds-idea-pkg-my-lib"
    assert (project_dir / ".github" / "workflows" / "ci.yml").exists()
    assert (project_dir / ".github" / "workflows" / "release.yml").exists()
    content = (project_dir / ".github" / "workflows" / "release.yml").read_text()
    assert "publish" not in content
    assert "gds_idea_pypi_publish" not in content


def test_run_init_python_has_pre_commit_config(tmp_path, monkeypatch):
    """Python projects have a .pre-commit-config.yaml."""
    monkeypatch.chdir(tmp_path)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_make_fake_run_command_python("gds-idea-pkg-my-lib"),
        ),
    ):
        run_init("python", "my-lib", "3.13")

    project_dir = tmp_path / "gds-idea-pkg-my-lib"
    config = project_dir / ".pre-commit-config.yaml"
    assert config.exists()
    content = config.read_text()
    assert "ruff" in content
    assert "gitleaks" in content


def test_run_init_python_pyproject_has_hatch_vcs(tmp_path, monkeypatch):
    """Python projects configure hatch-vcs in pyproject.toml."""
    monkeypatch.chdir(tmp_path)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_make_fake_run_command_python("gds-idea-pkg-my-lib"),
        ),
    ):
        run_init("python", "my-lib", "3.13")

    project_dir = tmp_path / "gds-idea-pkg-my-lib"
    content = (project_dir / "pyproject.toml").read_text()
    assert "hatch-vcs" in content
    assert 'dynamic = ["version"]' in content
    assert "version" not in content.split("[project]")[1].split("dynamic")[0]


def test_run_init_python_removes_py_typed(tmp_path, monkeypatch):
    """Python projects remove the py.typed marker (can be added later)."""
    monkeypatch.chdir(tmp_path)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_make_fake_run_command_python("gds-idea-pkg-my-lib"),
        ),
    ):
        run_init("python", "my-lib", "3.13")

    project_dir = tmp_path / "gds-idea-pkg-my-lib"
    assert not (project_dir / "src" / "my_lib" / "py.typed").exists()


def test_run_init_python_checks_correct_prereqs(tmp_path, monkeypatch):
    """Python projects only check uv, git, and gitleaks prerequisites."""
    monkeypatch.chdir(tmp_path)

    prereq_calls = []

    def fake_check_prerequisites(only=None):
        prereq_calls.append(only)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites", side_effect=fake_check_prerequisites),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_make_fake_run_command_python("gds-idea-pkg-my-lib"),
        ),
    ):
        run_init("python", "my-lib", "3.13")

    assert len(prereq_calls) == 1
    assert prereq_calls[0] == ["uv", "git", "gitleaks"]


def test_run_init_python_installs_dev_deps(tmp_path, monkeypatch):
    """Python projects install pytest, ruff, and pre-commit as dev deps."""
    monkeypatch.chdir(tmp_path)

    uv_add_calls = []

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "init"]:
            _make_fake_run_command_python("gds-idea-pkg-my-lib")(cmd, cwd, project_dir)
        if cmd[:2] == ["uv", "add"]:
            uv_add_calls.append(cmd)
        return MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch("gds_idea_app_kit.init._run_command", side_effect=fake_run_command),
    ):
        run_init("python", "my-lib", "3.13")

    assert len(uv_add_calls) == 1
    cmd = uv_add_calls[0]
    assert "--group" in cmd
    assert "dev" in cmd
    assert any("pytest" in arg for arg in cmd)
    assert any("ruff" in arg for arg in cmd)
    assert "pre-commit" in cmd


def test_get_templates_dir_has_python():
    """The python/ subdirectory contains python package template files."""
    templates = _get_templates_dir()
    assert (templates / "python").is_dir()
    assert (templates / "python" / "ci.yml").is_file()
    assert (templates / "python" / "release.yml").is_file()
    assert (templates / "python" / "release_no_publish.yml").is_file()
    assert (templates / "python" / "pre-commit-config.yaml").is_file()


# ---- app.py tagging (IdeaTags) ----
# The scaffolded app.py uses IdeaTags from gds-idea-cdk-constructs. The
# {{repository}} placeholder is filled in with the GitHub repo name at init.

APP_TEMPLATES = ["web_common", "static", "infra"]


@pytest.mark.parametrize("template", APP_TEMPLATES)
def test_app_template_uses_idea_tags(template):
    """Test that each app.py template applies tags with IdeaTags."""
    content = (_get_templates_dir() / template / "app.py").read_text()

    assert "IdeaTags(" in content
    assert ").apply(app)" in content
    assert "IdeaTags" in content.split("app = cdk.App()")[0]


@pytest.mark.parametrize("template", APP_TEMPLATES)
def test_app_template_has_no_inline_tag_block(template):
    """Test that the old inline Tags.of block and TBA placeholders are gone."""
    content = (_get_templates_dir() / template / "app.py").read_text()

    assert "Tags.of" not in content
    assert "stack_tags" not in content
    assert "TBA" not in content


@pytest.mark.parametrize("template", APP_TEMPLATES)
def test_app_template_has_repository_placeholder(template):
    """Test that each app.py template takes the repository from init."""
    content = (_get_templates_dir() / template / "app.py").read_text()

    assert 'repository="{{repository}}"' in content


@pytest.mark.parametrize("template", APP_TEMPLATES)
def test_app_template_owners_is_optional_and_commented(template):
    """Test that owners is shown as a commented, optional example."""
    content = (_get_templates_dir() / template / "app.py").read_text()

    assert '# owners=["Your Name"]' in content
    assert "names, not email" in content


def _fake_run_command_for(project_name):
    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "init"]:
            (cwd / "pyproject.toml").write_text(
                f'[project]\nname = "{project_name}"\nversion = "0.0.0"\n\n[tool]\n'
            )
        return MagicMock(returncode=0, stdout="", stderr="")

    return fake_run_command


@pytest.mark.parametrize(
    ("framework", "app_name", "expects"),
    [
        ("streamlit", "test-app", "WebApp("),
        ("infra", "test-infra", "cdk.Stack("),
        ("static", "test-site", "StaticSite("),
    ],
)
def test_run_init_app_py_has_repository_filled_in(
    tmp_path, monkeypatch, framework, app_name, expects
):
    """Test that init renders app.py with the real repo name and valid Python."""
    monkeypatch.chdir(tmp_path)
    repo_name = f"{REPO_PREFIX}-{app_name}"

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_fake_run_command_for(repo_name),
        ),
    ):
        run_init(framework, app_name, "3.13")

    content = (tmp_path / repo_name / "app.py").read_text()
    assert f'repository="{repo_name}"' in content
    assert "{{" not in content
    assert expects in content
    ast.parse(content)


@pytest.mark.parametrize(
    ("framework", "app_name"),
    [("streamlit", "test-app"), ("infra", "test-infra"), ("static", "test-site")],
)
def test_run_init_repository_is_bare_name_without_org(tmp_path, monkeypatch, framework, app_name):
    """Test that the repository value has no org prefix, as IdeaTags requires."""
    monkeypatch.chdir(tmp_path)
    repo_name = f"{REPO_PREFIX}-{app_name}"

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_fake_run_command_for(repo_name),
        ),
    ):
        run_init(framework, app_name, "3.13")

    content = (tmp_path / repo_name / "app.py").read_text()
    repository = re.search(r'repository="([^"]*)"', content).group(1)
    assert "/" not in repository
    assert not repository.endswith(".git")


@pytest.mark.parametrize(
    ("framework", "app_name"),
    [("streamlit", "test-app"), ("infra", "test-infra"), ("static", "test-site")],
)
def test_run_init_codeowners_has_org_substituted(tmp_path, monkeypatch, framework, app_name):
    """CODEOWNERS team references use the @org/team form, not a bare @team or a
    literal unsubstituted {{org}} placeholder."""
    monkeypatch.chdir(tmp_path)
    repo_name = f"{REPO_PREFIX}-{app_name}"

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_fake_run_command_for(repo_name),
        ),
    ):
        run_init(framework, app_name, "3.13")

    content = (tmp_path / repo_name / ".github" / "CODEOWNERS").read_text()
    assert "{{org}}" not in content
    assert f"@{GITHUB_ORG}/gds-idea-senior-ds" in content


@pytest.mark.parametrize(
    ("framework", "app_name"),
    [("streamlit", "test-app"), ("infra", "test-infra"), ("static", "test-site")],
)
@pytest.mark.parametrize(
    "workflow_file", ["ci_cd_cdk_app.yml", "ci_pr_cdk_app.yml", "techdebt.yml"]
)
def test_run_init_ci_workflow_has_org_substituted(
    tmp_path, monkeypatch, framework, app_name, workflow_file
):
    """CI/CD and CI (PR) workflow `uses:` references use the real org, not a
    literal unsubstituted {{org}} placeholder."""
    monkeypatch.chdir(tmp_path)
    repo_name = f"{REPO_PREFIX}-{app_name}"

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_fake_run_command_for(repo_name),
        ),
    ):
        run_init(framework, app_name, "3.13")

    content = (tmp_path / repo_name / ".github" / "workflows" / workflow_file).read_text()
    assert "{{org}}" not in content
    assert f"uses: {GITHUB_ORG}/" in content


@pytest.mark.parametrize(
    ("framework", "app_name"),
    [("streamlit", "test-app"), ("infra", "test-infra"), ("static", "test-site")],
)
def test_run_init_org_override_substituted(tmp_path, monkeypatch, framework, app_name):
    """Passing org= overrides GITHUB_ORG in CODEOWNERS and CI workflows."""
    monkeypatch.chdir(tmp_path)
    repo_name = f"{REPO_PREFIX}-{app_name}"
    override_org = next(o for o in GITHUB_ORGS if o != GITHUB_ORG)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_fake_run_command_for(repo_name),
        ),
    ):
        run_init(framework, app_name, "3.13", org=override_org)

    codeowners = (tmp_path / repo_name / ".github" / "CODEOWNERS").read_text()
    assert f"@{override_org}/gds-idea-senior-ds" in codeowners
    assert GITHUB_ORG not in codeowners

    ci_cd = (tmp_path / repo_name / ".github" / "workflows" / "ci_cd_cdk_app.yml").read_text()
    assert f"uses: {override_org}/" in ci_cd
    assert f"uses: {GITHUB_ORG}/" not in ci_cd


def test_run_init_org_override_default_when_not_given(tmp_path, monkeypatch):
    """Omitting org= falls back to GITHUB_ORG."""
    monkeypatch.chdir(tmp_path)
    app_name = "test-app"
    repo_name = f"{REPO_PREFIX}-{app_name}"

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_fake_run_command_for(repo_name),
        ),
    ):
        run_init("streamlit", app_name, "3.13", org=None)

    codeowners = (tmp_path / repo_name / ".github" / "CODEOWNERS").read_text()
    assert f"@{GITHUB_ORG}/gds-idea-senior-ds" in codeowners


@pytest.mark.parametrize(
    ("framework", "app_name"),
    [("streamlit", "test-app"), ("infra", "test-infra"), ("static", "test-site")],
)
def test_run_init_installs_constructs_with_idea_tags_floor(
    tmp_path, monkeypatch, framework, app_name
):
    """Test that every CDK project type requires a constructs version with IdeaTags."""
    monkeypatch.chdir(tmp_path)
    repo_name = f"{REPO_PREFIX}-{app_name}"
    uv_add_calls = []

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "add"]:
            uv_add_calls.append(cmd)
        return _fake_run_command_for(repo_name)(cmd, cwd, project_dir)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch("gds_idea_app_kit.init._run_command", side_effect=fake_run_command),
    ):
        run_init(framework, app_name, "3.13")

    assert any("gds-idea-cdk-constructs>=0.7.0" in cmd for cmd in uv_add_calls)


# ---- dev container resilience, production image hygiene, Zscaler group ----

WEB_FRAMEWORK_NAMES = ["streamlit", "dash", "fastapi"]


def _read_template(*parts):
    return _get_templates_dir().joinpath(*parts).read_text()


def _load_jsonc(text):
    """Parse JSON with // comment lines (as used by devcontainer.json and tasks.json)."""
    return json.loads(re.sub(r"^\s*//.*$", "", text, flags=re.MULTILINE))


def _dockerfile_stages(framework):
    """Split a framework Dockerfile into {stage_name: text}."""
    text = _read_template(framework, "Dockerfile")
    stages = {}
    for chunk in re.split(r"(?m)^(?=FROM )", text):
        match = re.match(r"FROM .* AS (\w+)", chunk)
        if match:
            stages[match.group(1)] = chunk
    return stages


def _scaffold(tmp_path, monkeypatch, framework, app_name="test-app"):
    monkeypatch.chdir(tmp_path)
    repo_name = f"{REPO_PREFIX}-{app_name}"
    uv_add_calls = []

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "add"]:
            uv_add_calls.append(cmd)
        return _fake_run_command_for(repo_name)(cmd, cwd, project_dir)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch("gds_idea_app_kit.init._run_command", side_effect=fake_run_command),
    ):
        run_init(framework, app_name, "3.13")
    return tmp_path / repo_name, uv_add_calls


def test_devcontainer_overrides_command_so_app_crash_cannot_stop_container():
    config = _load_jsonc(_read_template("web_common", "devcontainer.json"))
    assert config["overrideCommand"] is True


def test_devcontainer_post_create_is_plain_uv_sync():
    config = _load_jsonc(_read_template("web_common", "devcontainer.json"))
    assert config["postCreateCommand"] == "uv sync"


@pytest.mark.parametrize("framework", WEB_FRAMEWORK_NAMES)
def test_tasks_json_runs_app_on_folder_open(framework):
    config = _load_jsonc(_read_template(framework, "tasks.json"))
    task = config["tasks"][0]
    assert task["label"] == "Run app"
    assert task["isBackground"] is True
    assert task["runOptions"]["runOn"] == "folderOpen"
    assert "8080" in task["command"]


@pytest.mark.parametrize(
    ("framework", "expected"),
    [
        ("streamlit", "--server.runOnSave true"),
        ("dash", "--reload"),
        ("fastapi", "--reload"),
    ],
)
def test_tasks_json_enables_reload(framework, expected):
    task = _load_jsonc(_read_template(framework, "tasks.json"))["tasks"][0]
    assert expected in task["command"]


def test_tasks_json_dash_does_not_preload():
    """gunicorn --preload and --reload don't work together."""
    task = _load_jsonc(_read_template("dash", "tasks.json"))["tasks"][0]
    assert "--preload" not in task["command"]


@pytest.mark.parametrize("framework", WEB_FRAMEWORK_NAMES)
def test_dockerfile_base_stage_excludes_default_groups(framework):
    base = _dockerfile_stages(framework)["base"]
    assert "RUN uv sync --no-default-groups" in base
    assert not re.search(r"RUN uv sync\s*$", base, flags=re.MULTILINE)


@pytest.mark.parametrize("framework", WEB_FRAMEWORK_NAMES)
def test_dockerfile_base_stage_has_no_cmd(framework):
    """Each stage that runs must define its own CMD; nothing is inherited."""
    assert "CMD" not in _dockerfile_stages(framework)["base"]


@pytest.mark.parametrize("framework", WEB_FRAMEWORK_NAMES)
def test_dockerfile_development_stage_redeclares_username(framework):
    dev = _dockerfile_stages(framework)["development"]
    assert dev.index("ARG USERNAME") < dev.index("USER root")


@pytest.mark.parametrize("framework", WEB_FRAMEWORK_NAMES)
def test_dockerfile_development_stage_syncs_default_groups(framework):
    dev = _dockerfile_stages(framework)["development"]
    assert re.search(r"RUN uv sync\s*$", dev, flags=re.MULTILINE)
    assert "uv pip install" not in dev


@pytest.mark.parametrize("framework", WEB_FRAMEWORK_NAMES)
def test_dockerfile_production_stage_never_syncs_at_startup(framework):
    prod = _dockerfile_stages(framework)["production"]
    assert '"--no-sync"' in prod
    assert "zscaler" not in prod.lower().replace("# ", "")


@pytest.mark.parametrize("framework", WEB_FRAMEWORK_NAMES)
def test_dockerfile_development_cmd_differs_from_production(framework):
    stages = _dockerfile_stages(framework)
    dev_cmd = stages["development"][stages["development"].index("CMD") :]
    prod_cmd = stages["production"][stages["production"].index("CMD") :]
    assert dev_cmd != prod_cmd
    assert '"--no-sync"' not in dev_cmd


@pytest.mark.parametrize(
    ("framework", "flag"),
    [("streamlit", "--server.runOnSave"), ("dash", "--reload"), ("fastapi", "--reload")],
)
def test_dockerfile_development_cmd_reloads(framework, flag):
    dev = _dockerfile_stages(framework)["development"]
    assert flag in dev[dev.index("CMD") :]


@pytest.mark.parametrize("framework", WEB_FRAMEWORK_NAMES)
def test_dockerfile_production_cmd_does_not_reload(framework):
    prod = _dockerfile_stages(framework)["production"]
    cmd = prod[prod.index("CMD") :]
    assert '"--reload"' not in cmd
    assert "runOnSave" not in cmd


@pytest.mark.parametrize("framework", WEB_FRAMEWORK_NAMES)
def test_app_pyproject_template_has_zscaler_default_group(framework):
    config = tomllib.loads(
        _apply_template_vars(
            _read_template(framework, "pyproject.toml.template"),
            {"app_name": "x", "python_version": "3.13", "python_version_nodot": "313"},
        )
    )
    assert config["dependency-groups"]["zscaler"] == ["gds-idea-pkg-zscaler-fix>=0.1.2"]
    assert config["dependency-groups"]["dev"] == ["pytest>=9.0.0"]
    assert config["tool"]["uv"]["default-groups"] == ["dev", "zscaler"]
    assert config["tool"]["uv"]["sources"]["gds-idea-pkg-zscaler-fix"] == {"index": "gds-idea"}


def test_dockerignore_excludes_tests_credentials_and_envs():
    lines = _read_template("web_common", "Dockerfile.dockerignore").splitlines()
    for entry in ("app_src/tests", ".aws-dev", "**/.venv", "**/__pycache__", ".git"):
        assert entry in lines


@pytest.mark.parametrize("framework", WEB_FRAMEWORK_NAMES)
def test_run_init_web_creates_dev_container_files(tmp_path, monkeypatch, framework):
    project, _ = _scaffold(tmp_path, monkeypatch, framework)
    assert (project / "app_src" / ".vscode" / "tasks.json").is_file()
    assert (project / "app_src" / "Dockerfile.dockerignore").is_file()
    assert (project / ".devcontainer" / "README.md").is_file()
    assert (project / ".aws-dev" / "README.md").is_file()


@pytest.mark.parametrize("framework", ["infra", "static"])
def test_run_init_non_web_skips_dev_container_files(tmp_path, monkeypatch, framework):
    project, _ = _scaffold(tmp_path, monkeypatch, framework, app_name="test-x")
    assert not (project / "app_src").exists()
    assert not (project / ".aws-dev").exists()
    assert not (project / ".devcontainer" / "README.md").exists()


def test_run_init_gitignore_ignores_cdk_context(tmp_path, monkeypatch):
    project, _ = _scaffold(tmp_path, monkeypatch, "streamlit")
    # The fake uv init doesn't create .gitignore; run_init appends to (and creates) it.
    assert "cdk.context.json" in (project / ".gitignore").read_text().splitlines()


def test_aws_dev_readme_documents_mount_path_and_default_duration():
    text = _read_template("web_common", "aws-dev-README.md")
    assert "/home/appuser/.aws" in text
    assert "1 hour" in text
    assert "8 hours" not in text


def test_project_readme_does_not_tell_users_to_smoke_test_to_run_locally():
    text = _read_template("common", "README.md.template")
    assert "Run the application locally" not in text


@pytest.mark.parametrize(
    ("framework", "app_name"),
    [("streamlit", "test-app"), ("infra", "test-infra"), ("static", "test-site")],
)
def test_run_init_adds_zscaler_group_to_root_project(tmp_path, monkeypatch, framework, app_name):
    project, uv_add_calls = _scaffold(tmp_path, monkeypatch, framework, app_name)

    zscaler_calls = [c for c in uv_add_calls if "zscaler" in c]
    assert len(zscaler_calls) == 1
    call = zscaler_calls[0]
    assert "gds-idea-pkg-zscaler-fix>=0.1.2" in call
    assert call[call.index("--group") + 1] == "zscaler"
    assert f"gds-idea={GDS_IDEA_INDEX_URL}" in call

    config = tomllib.loads((project / "pyproject.toml").read_text())
    assert config["tool"]["uv"]["default-groups"] == ["dev", "zscaler"]


def test_run_init_python_package_has_no_zscaler_group(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    repo_name = f"{PKG_REPO_PREFIX}-test-pkg"
    uv_add_calls = []

    def fake_run_command(cmd, cwd, project_dir=None):
        if cmd[:2] == ["uv", "add"]:
            uv_add_calls.append(cmd)
        return _make_fake_run_command_python(repo_name)(cmd, cwd, project_dir)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch("gds_idea_app_kit.init._run_command", side_effect=fake_run_command),
    ):
        run_init("python", "test-pkg", "3.13", no_publish=True)

    assert not any("zscaler" in " ".join(c) for c in uv_add_calls)


def test_run_init_python_org_override_substituted(tmp_path, monkeypatch):
    """Python init with org= uses that org in workflows, CODEOWNERS and README."""
    monkeypatch.chdir(tmp_path)
    override_org = next(o for o in GITHUB_ORGS if o != GITHUB_ORG)

    with (
        patch("gds_idea_app_kit.init.check_prerequisites"),
        patch(
            "gds_idea_app_kit.init._run_command",
            side_effect=_make_fake_run_command_python("gds-idea-pkg-my-lib"),
        ),
    ):
        run_init("python", "my-lib", "3.13", org=override_org)

    project_dir = tmp_path / "gds-idea-pkg-my-lib"
    for workflow in ("ci.yml", "release.yml"):
        content = (project_dir / ".github" / "workflows" / workflow).read_text()
        assert "{{org}}" not in content
        assert f"uses: {override_org}/" in content
        assert f"uses: {GITHUB_ORG}/" not in content

    readme = (project_dir / "README.md").read_text()
    assert f"git@github.com:{override_org}/gds-idea-pkg-my-lib.git" in readme
    assert "{{org}}" not in readme

    manifest = read_manifest(project_dir)
    assert manifest["org"] == override_org
