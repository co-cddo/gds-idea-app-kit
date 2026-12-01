"""Tests for the update command."""

import os
import re
import urllib.error
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from gds_idea_app_kit import GITHUB_ORG
from gds_idea_app_kit.init import _apply_template_vars, _get_templates_dir
from gds_idea_app_kit.manifest import (
    build_manifest,
    get_tracked_files,
    hash_file,
    read_manifest,
    write_manifest,
)
from gds_idea_app_kit.update import (
    Action,
    FileUpdate,
    _apply_updates,
    _check_version,
    _classify_file,
    _has_zscaler_default_group,
    _parse_version,
    _plan_updates,
    _report_updates,
    _zscaler_projects_to_fix,
    run_update,
)
from gds_idea_app_kit.version import _fetch_latest_version, check_tool_is_current

# ---- fixtures ----


@pytest.fixture()
def update_project(tmp_path):
    """Create a project directory with manifest and all tracked files for streamlit.

    Returns the project directory path.
    """
    framework = "streamlit"
    app_name = "test-app"
    templates_dir = _get_templates_dir()
    tracked = get_tracked_files(framework)
    template_vars = {
        "app_name": app_name,
        "python_version": "3.13",
        "python_version_nodot": "313",
        "year": "2024",
    }

    # Copy all tracked template files into the project
    for template_src, dest_path in tracked.items():
        template_full = templates_dir / template_src
        dest_full = tmp_path / dest_path
        dest_full.parent.mkdir(parents=True, exist_ok=True)
        content = template_full.read_text()
        content = _apply_template_vars(content, template_vars)
        dest_full.write_text(content)

    # Write pyproject.toml with manifest
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "test-app"\nversion = "0.1.0"\n\n[tool]\n')

    manifest = build_manifest(
        framework=framework,
        app_name=app_name,
        tool_version="0.1.0",
        project_dir=tmp_path,
    )
    manifest["python_version"] = "3.13"
    write_manifest(tmp_path, manifest)

    return tmp_path


# ---- _parse_version ----


def test_parse_version_three_part():
    """Parses a standard three-part version string."""
    assert _parse_version("0.1.0") == (0, 1, 0)


def test_parse_version_two_part():
    """Parses a two-part version string."""
    assert _parse_version("1.0") == (1, 0)


def test_parse_version_single():
    """Parses a single-number version string."""
    assert _parse_version("3") == (3,)


def test_parse_version_comparison_minor():
    """Minor version bump compares correctly."""
    assert _parse_version("0.1.0") < _parse_version("0.2.0")


def test_parse_version_comparison_patch():
    """Patch version bump compares correctly."""
    assert _parse_version("0.1.0") < _parse_version("0.1.1")


def test_parse_version_comparison_equal():
    """Equal versions compare as equal."""
    assert _parse_version("1.0.0") == _parse_version("1.0.0")


def test_parse_version_comparison_major_wins():
    """Major version takes precedence over minor and patch."""
    assert _parse_version("2.0.0") > _parse_version("1.9.9")


# ---- _check_version ----


def test_check_version_older_tool_warns(capsys):
    """When installed tool is older than manifest version, prints a warning."""
    with patch("gds_idea_app_kit.update.__version__", "0.1.0"):
        _check_version({"tool_version": "0.2.0"})

    captured = capsys.readouterr()
    assert "0.2.0" in captured.err
    assert "upgrade" in captured.err


def test_check_version_same_version_no_warning(capsys):
    """When versions match, no warning is printed."""
    with patch("gds_idea_app_kit.update.__version__", "0.1.0"):
        _check_version({"tool_version": "0.1.0"})

    captured = capsys.readouterr()
    assert captured.err == ""


def test_check_version_newer_tool_no_warning(capsys):
    """When installed tool is newer, no warning is printed."""
    with patch("gds_idea_app_kit.update.__version__", "0.2.0"):
        _check_version({"tool_version": "0.1.0"})

    captured = capsys.readouterr()
    assert captured.err == ""


# ---- _fetch_latest_version ----

_SIMPLE_INDEX_HTML = b"""
<!DOCTYPE html>
<html>
  <body>
    <a href="gds_idea_app_kit-0.3.0-py3-none-any.whl">gds_idea_app_kit-0.3.0-py3-none-any.whl</a>
    <a href="gds_idea_app_kit-0.3.1-py3-none-any.whl">gds_idea_app_kit-0.3.1-py3-none-any.whl</a>
    <a href="gds_idea_app_kit-0.3.2-py3-none-any.whl">gds_idea_app_kit-0.3.2-py3-none-any.whl</a>
  </body>
</html>
"""


def _mock_urlopen(html: bytes = _SIMPLE_INDEX_HTML):
    """Return a context-manager mock that yields a response with the given HTML."""
    mock_response = MagicMock()
    mock_response.read.return_value = html
    mock_response.__enter__ = lambda s: s
    mock_response.__exit__ = MagicMock(return_value=False)
    return mock_response


def test_fetch_latest_version_returns_highest():
    """Returns the highest version found in the index HTML."""
    with patch("urllib.request.urlopen", return_value=_mock_urlopen()):
        result = _fetch_latest_version()
    assert result == "0.3.2"


def test_fetch_latest_version_single_entry():
    """Works when only one version is listed."""
    html = b'<a href="gds_idea_app_kit-0.2.0-py3-none-any.whl">gds_idea_app_kit-0.2.0</a>'
    with patch("urllib.request.urlopen", return_value=_mock_urlopen(html)):
        result = _fetch_latest_version()
    assert result == "0.2.0"


def test_fetch_latest_version_network_error_returns_none():
    """Returns None silently when the network is unavailable."""
    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("unreachable")):
        result = _fetch_latest_version()
    assert result is None


def test_fetch_latest_version_os_error_returns_none():
    """Returns None silently on a generic OS/socket error."""
    with patch("urllib.request.urlopen", side_effect=OSError("timeout")):
        result = _fetch_latest_version()
    assert result is None


def test_fetch_latest_version_empty_html_returns_none():
    """Returns None when the response contains no recognisable version links."""
    with patch("urllib.request.urlopen", return_value=_mock_urlopen(b"<html></html>")):
        result = _fetch_latest_version()
    assert result is None


# ---- check_tool_is_current ----


def test_check_tool_is_current_no_output_when_up_to_date(capsys):
    """Prints nothing when the installed version matches the latest."""
    with (
        patch("gds_idea_app_kit.version.__version__", "0.3.2"),
        patch("gds_idea_app_kit.version._fetch_latest_version", return_value="0.3.2"),
    ):
        check_tool_is_current()

    assert capsys.readouterr().err == ""


def test_check_tool_is_current_no_output_when_ahead(capsys):
    """Prints nothing when the installed version is newer than the index (e.g. dev build)."""
    with (
        patch("gds_idea_app_kit.version.__version__", "0.3.3"),
        patch("gds_idea_app_kit.version._fetch_latest_version", return_value="0.3.2"),
    ):
        check_tool_is_current()

    assert capsys.readouterr().err == ""


def test_check_tool_is_current_no_output_when_fetch_fails(capsys):
    """Prints nothing when the version fetch returns None (network unavailable)."""
    with patch("gds_idea_app_kit.version._fetch_latest_version", return_value=None):
        check_tool_is_current()

    assert capsys.readouterr().err == ""


def test_check_tool_is_current_warns_when_outdated(capsys):
    """Prints the new version number to stderr when a newer version is available."""
    with (
        patch("gds_idea_app_kit.version.__version__", "0.3.1"),
        patch("gds_idea_app_kit.version._fetch_latest_version", return_value="0.3.2"),
        patch("click.confirm", return_value=True),
    ):
        check_tool_is_current()

    assert "0.3.2" in capsys.readouterr().err


def test_check_tool_is_current_shows_idea_tools_command(capsys):
    """The warning includes the idea-tools upgrade command."""
    with (
        patch("gds_idea_app_kit.version.__version__", "0.3.1"),
        patch("gds_idea_app_kit.version._fetch_latest_version", return_value="0.3.2"),
        patch("click.confirm", return_value=True),
    ):
        check_tool_is_current()

    assert "idea-tools upgrade gds-idea-app-kit" in capsys.readouterr().err


def test_check_tool_is_current_shows_uv_command(capsys):
    """The warning includes the full uv tool upgrade command with the index URL."""
    with (
        patch("gds_idea_app_kit.version.__version__", "0.3.1"),
        patch("gds_idea_app_kit.version._fetch_latest_version", return_value="0.3.2"),
        patch("click.confirm", return_value=True),
    ):
        check_tool_is_current()

    err = capsys.readouterr().err
    assert "uv tool upgrade gds-idea-app-kit" in err
    assert "gds-idea-pypi" in err


def test_check_tool_is_current_shows_or_separator(capsys):
    """The warning includes an OR separator between the two upgrade options."""
    with (
        patch("gds_idea_app_kit.version.__version__", "0.3.1"),
        patch("gds_idea_app_kit.version._fetch_latest_version", return_value="0.3.2"),
        patch("click.confirm", return_value=True),
    ):
        check_tool_is_current()

    assert "OR" in capsys.readouterr().err


def test_check_tool_is_current_exits_when_user_declines():
    """Exits cleanly when the user answers No to the continue prompt."""
    with (
        patch("gds_idea_app_kit.version.__version__", "0.3.1"),
        patch("gds_idea_app_kit.version._fetch_latest_version", return_value="0.3.2"),
        patch("click.confirm", return_value=False),
        pytest.raises(SystemExit) as exc_info,
    ):
        check_tool_is_current()

    assert exc_info.value.code == 0


def test_check_tool_is_current_continues_when_user_accepts(capsys):
    """Does not exit when the user answers Yes to the continue prompt."""
    with (
        patch("gds_idea_app_kit.version.__version__", "0.3.1"),
        patch("gds_idea_app_kit.version._fetch_latest_version", return_value="0.3.2"),
        patch("click.confirm", return_value=True),
    ):
        check_tool_is_current()  # should not raise


# ---- run_update error cases ----


def test_update_no_pyproject(tmp_path, capsys):
    """Exit 1 when no pyproject.toml exists."""
    with pytest.raises(SystemExit):
        os.chdir(tmp_path)
        run_update(dry_run=False)

    captured = capsys.readouterr()
    assert "No pyproject.toml" in captured.err


def test_update_no_manifest(tmp_path, capsys):
    """Exit 1 when pyproject.toml has no manifest section."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "test-app"\n')

    with pytest.raises(SystemExit):
        os.chdir(tmp_path)
        run_update(dry_run=False)

    captured = capsys.readouterr()
    assert "No [tool.gds-idea-app-kit]" in captured.err


# ---- run_update file handling ----


def test_update_unchanged_files_get_overwritten(update_project, capsys):
    """Files whose hash matches the manifest are overwritten with latest template."""
    os.chdir(update_project)
    run_update(dry_run=False)

    captured = capsys.readouterr()
    # All files match their manifest hashes, so all should be updated
    # The key thing is no files show as skipped
    assert "Skipped:" not in captured.out


def test_update_modified_file_writes_new(update_project, capsys):
    """Locally modified files get a .new file written alongside with review instructions."""
    # Modify one tracked file
    dockerfile = update_project / "app_src" / "Dockerfile"
    dockerfile.write_text("# User modified this file\n")

    os.chdir(update_project)
    run_update(dry_run=False)

    captured = capsys.readouterr()
    assert "Skipped: app_src/Dockerfile (locally modified)" in captured.out
    assert "app_src/Dockerfile.new" in captured.out
    assert "diff app_src/Dockerfile app_src/Dockerfile.new" in captured.out


def test_update_modified_file_new_has_template_content(update_project):
    """The .new file contains the latest template content, not the user's version."""
    # Modify one tracked file
    dockerfile = update_project / "app_src" / "Dockerfile"
    dockerfile.write_text("# User modified this file\n")

    os.chdir(update_project)
    run_update(dry_run=False)

    new_file = update_project / "app_src" / "Dockerfile.new"
    assert new_file.exists()
    content = new_file.read_text()
    # Should have template content (Dockerfile starts with a comment header)
    assert "# User modified" not in content
    assert "FROM python:" in content


def test_update_modified_file_original_unchanged(update_project):
    """The original modified file is not overwritten."""
    dockerfile = update_project / "app_src" / "Dockerfile"
    dockerfile.write_text("# User modified this file\n")

    os.chdir(update_project)
    run_update(dry_run=False)

    assert dockerfile.read_text() == "# User modified this file\n"


def test_update_substitutes_year_in_licence(update_project):
    """LICENCE gets a real year substituted, not the literal {{year}} placeholder.

    Regression test: run_update()'s template_vars previously omitted "year",
    so every idea-app update run overwrote LICENCE with a literal "{{year}}"
    instead of the current year.
    """
    os.chdir(update_project)
    run_update(dry_run=False)

    licence = update_project / "LICENCE"
    content = licence.read_text()

    assert "{{year}}" not in content
    assert "Copyright (c)" in content


def test_update_substitutes_org_in_codeowners(update_project):
    """CODEOWNERS gets the real org substituted, not the literal {{org}} placeholder.

    Regression test: run_update()'s template_vars previously omitted "org",
    so every idea-app update run overwrote CODEOWNERS with a literal
    "@{{org}}/gds-idea-senior-ds" instead of "@co-cddo/gds-idea-senior-ds".
    """
    os.chdir(update_project)
    run_update(dry_run=False)

    codeowners = update_project / ".github" / "CODEOWNERS"
    content = codeowners.read_text()

    assert "{{org}}" not in content
    assert f"@{GITHUB_ORG}/gds-idea-senior-ds" in content


def test_update_no_placeholder_remains_in_any_tracked_file(update_project):
    """No tracked file should retain an unsubstituted {{...}} placeholder after update.

    Generic guard against the same class of bug as the {{year}} and {{org}}
    regressions: run_update()'s template_vars must cover every placeholder
    used across all tracked template files.
    """
    os.chdir(update_project)
    run_update(dry_run=False)

    tracked = get_tracked_files("streamlit")
    for dest_path in tracked.values():
        dest_full = update_project / dest_path
        if not dest_full.exists():
            continue
        content = dest_full.read_text()
        assert not re.search(r"{{\s*\w+\s*}}", content), (
            f"{dest_path} still contains an unsubstituted placeholder"
        )


def test_update_year_changes_from_fixture_value(update_project):
    """The fixture bakes in year=2024; after update, it reflects the current year."""
    os.chdir(update_project)

    licence_before = update_project / "LICENCE"
    assert "2024" in licence_before.read_text()

    run_update(dry_run=False)

    licence_after = licence_before.read_text()
    assert str(datetime.now().year) in licence_after


def test_update_modified_summary_count(update_project, capsys):
    """Summary line reports the count of locally modified files."""
    # Modify two tracked files
    dockerfile = update_project / "app_src" / "Dockerfile"
    dockerfile.write_text("# modified\n")
    devcontainer = update_project / ".devcontainer" / "devcontainer.json"
    devcontainer.write_text("// modified\n")

    os.chdir(update_project)
    run_update(dry_run=False)

    captured = capsys.readouterr()
    assert "2 file(s) were locally modified and skipped" in captured.out


def test_update_missing_file_is_created(update_project, capsys):
    """Files missing from the project are created fresh."""
    dockerfile = update_project / "app_src" / "Dockerfile"
    dockerfile.unlink()

    os.chdir(update_project)
    run_update(dry_run=False)

    captured = capsys.readouterr()
    assert "Created: app_src/Dockerfile" in captured.out
    assert dockerfile.exists()


def test_update_creates_ai_review_workflow(update_project, capsys):
    """An existing project without the AI review workflow gets it on update."""
    ai_review = update_project / ".github" / "workflows" / "ci_ai_review.yml"
    ai_review.unlink()

    os.chdir(update_project)
    run_update(dry_run=False)

    assert "Created: .github/workflows/ci_ai_review.yml" in capsys.readouterr().out
    assert ai_review.exists()


def _write_orchestrator_with_ai_review_job(project_dir, *, edited):
    """Write an old orchestrator that still has the ai-review job, and refresh the manifest.

    Args:
        project_dir: Root of the project under test.
        edited: Whether to add a local edit after the manifest records the file's hash.

    Returns:
        Path to the orchestrator file.
    """
    orchestrator = project_dir / ".github" / "workflows" / "ci_pr_cdk_app.yml"
    old_job = (
        "\n  ai-review:\n    if: github.event.label.name == 'ai-review'\n"
        "    uses: co-cddo/gds-idea-workflows-catalogue/.github/workflows/ci_ai_review.yml@main\n"
    )
    orchestrator.write_text(orchestrator.read_text() + old_job)
    manifest = read_manifest(project_dir)
    manifest["files"][".github/workflows/ci_pr_cdk_app.yml"] = hash_file(orchestrator)
    write_manifest(project_dir, manifest)
    if edited:
        orchestrator.write_text(orchestrator.read_text() + "# local edit\n")
    return orchestrator


def test_update_removes_ai_review_job_from_orchestrator(update_project):
    """An unmodified orchestrator loses its old ai-review job on update."""
    orchestrator = _write_orchestrator_with_ai_review_job(update_project, edited=False)

    os.chdir(update_project)
    run_update(dry_run=False)

    assert "ci_ai_review" not in orchestrator.read_text()


def test_update_edited_orchestrator_keeps_job_and_gets_review_file(update_project, capsys):
    """An edited orchestrator gets a .new file, and the AI review workflow is still created."""
    orchestrator = _write_orchestrator_with_ai_review_job(update_project, edited=True)
    ai_review = update_project / ".github" / "workflows" / "ci_ai_review.yml"
    ai_review.unlink()

    os.chdir(update_project)
    run_update(dry_run=False)

    assert "ci_ai_review" in orchestrator.read_text()
    assert orchestrator.with_name("ci_pr_cdk_app.yml.new").exists()
    assert ai_review.exists()


def test_update_dry_run_makes_no_changes(update_project, capsys):
    """Dry run reports what would change but doesn't modify files or write .new files."""
    # Delete a file and modify another
    dockerfile = update_project / "app_src" / "Dockerfile"
    dockerfile.unlink()
    devcontainer = update_project / ".devcontainer" / "devcontainer.json"
    devcontainer.write_text("// modified\n")

    manifest_before = read_manifest(update_project)

    os.chdir(update_project)
    run_update(dry_run=True)

    # Deleted file should still be missing
    assert not dockerfile.exists()
    # No .new file should have been created
    assert not (update_project / ".devcontainer" / "devcontainer.json.new").exists()
    # Manifest should be unchanged
    manifest_after = read_manifest(update_project)
    assert manifest_before == manifest_after

    captured = capsys.readouterr()
    assert "No changes made (dry run)" in captured.out


def test_update_manifest_is_refreshed_after_changes(update_project):
    """After updating files, the manifest hashes are refreshed."""
    dockerfile = update_project / "app_src" / "Dockerfile"
    dockerfile.unlink()

    os.chdir(update_project)
    run_update(dry_run=False)

    manifest = read_manifest(update_project)
    assert "app_src/Dockerfile" in manifest.get("files", {})
    assert hash_file(dockerfile) == manifest["files"]["app_src/Dockerfile"]


# ---- run_update --force ----


def test_update_force_overwrites_modified_file(update_project, capsys):
    """Force mode overwrites locally modified files instead of writing .new."""
    dockerfile = update_project / "app_src" / "Dockerfile"
    dockerfile.write_text("# User modified this file\n")

    os.chdir(update_project)
    run_update(dry_run=False, force=True)

    captured = capsys.readouterr()
    # Should show as updated, not skipped
    assert "Updated: app_src/Dockerfile" in captured.out
    assert "Skipped:" not in captured.out
    # No .new file should be created
    assert not (update_project / "app_src" / "Dockerfile.new").exists()
    # Original should be overwritten with template content
    assert "# User modified" not in dockerfile.read_text()
    assert "FROM python:" in dockerfile.read_text()


def test_update_force_no_new_files_created(update_project):
    """Force mode never creates .new files."""
    # Modify all tracked files
    for dest_path in get_tracked_files("streamlit").values():
        dest_full = update_project / dest_path
        if dest_full.exists():
            dest_full.write_text("# modified\n")

    os.chdir(update_project)
    run_update(dry_run=False, force=True)

    # No .new files anywhere
    new_files = list(update_project.rglob("*.new"))
    assert new_files == []


def test_update_force_updates_manifest(update_project):
    """Force mode updates the manifest with new hashes after overwriting."""
    dockerfile = update_project / "app_src" / "Dockerfile"
    dockerfile.write_text("# User modified this file\n")

    os.chdir(update_project)
    run_update(dry_run=False, force=True)

    manifest = read_manifest(update_project)
    assert hash_file(dockerfile) == manifest["files"]["app_src/Dockerfile"]


# ---- _classify_file ----


def test_classify_missing_file_returns_create(tmp_path):
    """A file that doesn't exist on disk is classified as CREATE."""
    dest_full = tmp_path / "missing.txt"
    action = _classify_file(dest_full, {}, "missing.txt", force=False)
    assert action == Action.CREATE


def test_classify_unchanged_file_returns_update(tmp_path):
    """A file whose hash matches the manifest is classified as UPDATE."""
    dest_full = tmp_path / "file.txt"
    dest_full.write_text("original content")
    file_hash = hash_file(dest_full)

    action = _classify_file(dest_full, {"file.txt": file_hash}, "file.txt", force=False)
    assert action == Action.UPDATE


def test_classify_modified_file_returns_skip(tmp_path):
    """A file whose hash differs from the manifest is classified as SKIP."""
    dest_full = tmp_path / "file.txt"
    dest_full.write_text("modified content")

    action = _classify_file(dest_full, {"file.txt": "old-hash"}, "file.txt", force=False)
    assert action == Action.SKIP


def test_classify_modified_file_with_force_returns_force(tmp_path):
    """A modified file with --force is classified as FORCE, not SKIP."""
    dest_full = tmp_path / "file.txt"
    dest_full.write_text("modified content")

    action = _classify_file(dest_full, {"file.txt": "old-hash"}, "file.txt", force=True)
    assert action == Action.FORCE


def test_classify_file_not_in_manifest_returns_update(tmp_path):
    """A file that exists but has no manifest entry is classified as UPDATE."""
    dest_full = tmp_path / "file.txt"
    dest_full.write_text("some content")

    action = _classify_file(dest_full, {}, "file.txt", force=False)
    assert action == Action.UPDATE


# ---- _plan_updates ----


@pytest.fixture()
def plan_project(tmp_path):
    """Create a minimal project with templates for plan testing.

    Returns a dict with project_dir, templates_dir, tracked, template_vars,
    and manifest_hashes for use in _plan_updates calls.
    """
    framework = "streamlit"
    templates_dir = _get_templates_dir()
    tracked = get_tracked_files(framework)
    template_vars = {
        "app_name": "test-app",
        "python_version": "3.13",
        "python_version_nodot": "313",
    }

    # Copy all tracked files into the project
    for template_src, dest_path in tracked.items():
        template_full = templates_dir / template_src
        dest_full = tmp_path / dest_path
        dest_full.parent.mkdir(parents=True, exist_ok=True)
        content = template_full.read_text()
        content = _apply_template_vars(content, template_vars)
        dest_full.write_text(content)

    # Build manifest hashes from the files we just wrote
    manifest_hashes = {}
    for _, dest_path in tracked.items():
        dest_full = tmp_path / dest_path
        if dest_full.exists():
            manifest_hashes[dest_path] = hash_file(dest_full)

    return {
        "project_dir": tmp_path,
        "tracked": tracked,
        "templates_dir": templates_dir,
        "template_vars": template_vars,
        "manifest_hashes": manifest_hashes,
    }


def test_plan_all_unchanged_returns_all_update(plan_project):
    """When all files match manifest hashes, every item is ACTION.UPDATE."""
    plan = _plan_updates(**plan_project, force=False)

    assert len(plan) > 0
    assert all(item.action == Action.UPDATE for item in plan)


def test_plan_missing_file_returns_create(plan_project):
    """A file deleted from the project is planned as CREATE."""
    dockerfile = plan_project["project_dir"] / "app_src" / "Dockerfile"
    dockerfile.unlink()

    plan = _plan_updates(**plan_project, force=False)

    create_items = [item for item in plan if item.action == Action.CREATE]
    assert any(item.dest_path == "app_src/Dockerfile" for item in create_items)


def test_plan_modified_file_returns_skip(plan_project):
    """A locally modified file is planned as SKIP."""
    dockerfile = plan_project["project_dir"] / "app_src" / "Dockerfile"
    dockerfile.write_text("# user modified\n")

    plan = _plan_updates(**plan_project, force=False)

    skipped = [item for item in plan if item.action == Action.SKIP]
    assert any(item.dest_path == "app_src/Dockerfile" for item in skipped)


def test_plan_modified_file_with_force_returns_force(plan_project):
    """A locally modified file with force=True is planned as FORCE."""
    dockerfile = plan_project["project_dir"] / "app_src" / "Dockerfile"
    dockerfile.write_text("# user modified\n")

    plan = _plan_updates(**plan_project, force=True)

    forced = [item for item in plan if item.action == Action.FORCE]
    assert any(item.dest_path == "app_src/Dockerfile" for item in forced)
    # No SKIP items when force is used
    assert not any(item.action == Action.SKIP for item in plan)


def test_plan_contains_rendered_content(plan_project):
    """Plan items contain the rendered template content with variables substituted."""
    plan = _plan_updates(**plan_project, force=False)

    dockerfile_item = next(item for item in plan if item.dest_path == "app_src/Dockerfile")
    # Template variables should be substituted in the content
    assert "{{app_name}}" not in dockerfile_item.new_content
    assert "{{python_version}}" not in dockerfile_item.new_content


def test_plan_skips_missing_templates(plan_project):
    """Template files that don't exist in the package are silently excluded."""
    # Add a fake entry to tracked that has no template file
    plan_project["tracked"]["nonexistent/template.txt"] = "nonexistent/output.txt"

    plan = _plan_updates(**plan_project, force=False)

    assert not any(item.dest_path == "nonexistent/output.txt" for item in plan)


def test_plan_items_have_correct_dest_full(plan_project):
    """Each plan item has dest_full pointing to the absolute path in the project."""
    plan = _plan_updates(**plan_project, force=False)

    for item in plan:
        expected = plan_project["project_dir"] / item.dest_path
        assert item.dest_full == expected


# ---- _apply_updates ----


def test_apply_create_writes_file(tmp_path):
    """CREATE action writes the file to disk."""
    dest_full = tmp_path / "new_file.txt"
    plan = [FileUpdate("new_file.txt", dest_full, "hello world", Action.CREATE)]

    _apply_updates(plan)

    assert dest_full.exists()
    assert dest_full.read_text() == "hello world"


def test_apply_create_makes_parent_dirs(tmp_path):
    """CREATE action creates parent directories if needed."""
    dest_full = tmp_path / "deep" / "nested" / "file.txt"
    plan = [FileUpdate("deep/nested/file.txt", dest_full, "content", Action.CREATE)]

    _apply_updates(plan)

    assert dest_full.exists()
    assert dest_full.read_text() == "content"


def test_apply_update_overwrites_file(tmp_path):
    """UPDATE action overwrites an existing file."""
    dest_full = tmp_path / "file.txt"
    dest_full.write_text("old content")
    plan = [FileUpdate("file.txt", dest_full, "new content", Action.UPDATE)]

    _apply_updates(plan)

    assert dest_full.read_text() == "new content"


def test_apply_force_overwrites_file(tmp_path):
    """FORCE action overwrites an existing file."""
    dest_full = tmp_path / "file.txt"
    dest_full.write_text("user modified")
    plan = [FileUpdate("file.txt", dest_full, "template content", Action.FORCE)]

    _apply_updates(plan)

    assert dest_full.read_text() == "template content"


def test_apply_skip_writes_new_file(tmp_path):
    """SKIP action writes a .new file alongside, leaving the original untouched."""
    dest_full = tmp_path / "file.txt"
    dest_full.write_text("user modified")
    plan = [FileUpdate("file.txt", dest_full, "template content", Action.SKIP)]

    _apply_updates(plan)

    assert dest_full.read_text() == "user modified"
    new_file = tmp_path / "file.txt.new"
    assert new_file.exists()
    assert new_file.read_text() == "template content"


def test_apply_mixed_actions(tmp_path):
    """Multiple actions in a single plan are all applied correctly."""
    create_file = tmp_path / "created.txt"
    update_file = tmp_path / "updated.txt"
    update_file.write_text("old")
    skip_file = tmp_path / "skipped.txt"
    skip_file.write_text("user version")

    plan = [
        FileUpdate("created.txt", create_file, "new file", Action.CREATE),
        FileUpdate("updated.txt", update_file, "new version", Action.UPDATE),
        FileUpdate("skipped.txt", skip_file, "template version", Action.SKIP),
    ]

    _apply_updates(plan)

    assert create_file.read_text() == "new file"
    assert update_file.read_text() == "new version"
    assert skip_file.read_text() == "user version"
    assert (tmp_path / "skipped.txt.new").read_text() == "template version"


# ---- _report_updates ----


def test_report_created_files(capsys):
    """Created files are reported with 'Created:' prefix."""
    plan = [FileUpdate("app_src/Dockerfile", Path("/fake"), "", Action.CREATE)]

    _report_updates(plan, dry_run=False)

    captured = capsys.readouterr()
    assert "Created: app_src/Dockerfile" in captured.out


def test_report_updated_files(capsys):
    """Updated files are reported with 'Updated:' prefix."""
    plan = [FileUpdate("app_src/Dockerfile", Path("/fake"), "", Action.UPDATE)]

    _report_updates(plan, dry_run=False)

    captured = capsys.readouterr()
    assert "Updated: app_src/Dockerfile" in captured.out


def test_report_forced_files_show_as_updated(capsys):
    """FORCE actions are reported as 'Updated:', not 'Forced:'."""
    plan = [FileUpdate("app_src/Dockerfile", Path("/fake"), "", Action.FORCE)]

    _report_updates(plan, dry_run=False)

    captured = capsys.readouterr()
    assert "Updated: app_src/Dockerfile" in captured.out


def test_report_skipped_files_with_review_instructions(capsys):
    """Skipped files show the path, .new path, and diff command."""
    plan = [FileUpdate("app_src/Dockerfile", Path("/fake"), "", Action.SKIP)]

    _report_updates(plan, dry_run=False)

    captured = capsys.readouterr()
    assert "Skipped: app_src/Dockerfile (locally modified)" in captured.out
    assert "app_src/Dockerfile.new" in captured.out
    assert "diff app_src/Dockerfile app_src/Dockerfile.new" in captured.out


def test_report_skipped_summary_count(capsys):
    """Summary reports the count of skipped files."""
    plan = [
        FileUpdate("file1.txt", Path("/fake1"), "", Action.SKIP),
        FileUpdate("file2.txt", Path("/fake2"), "", Action.SKIP),
    ]

    _report_updates(plan, dry_run=False)

    captured = capsys.readouterr()
    assert "2 file(s) were locally modified and skipped" in captured.out


def test_report_skipped_summary_not_shown_in_dry_run(capsys):
    """Dry run does not show the 'locally modified and skipped' summary."""
    plan = [FileUpdate("file.txt", Path("/fake"), "", Action.SKIP)]

    _report_updates(plan, dry_run=True)

    captured = capsys.readouterr()
    assert "locally modified and skipped" not in captured.out


def test_report_empty_plan(capsys):
    """Empty plan reports 'Nothing to update.'."""
    _report_updates([], dry_run=False)

    captured = capsys.readouterr()
    assert "Nothing to update." in captured.out


def test_report_dry_run_footer(capsys):
    """Dry run shows 'No changes made (dry run).' footer."""
    plan = [FileUpdate("file.txt", Path("/fake"), "", Action.UPDATE)]

    _report_updates(plan, dry_run=True)

    captured = capsys.readouterr()
    assert "No changes made (dry run)." in captured.out


# ---- new dev container files are delivered to existing projects ----


@pytest.mark.parametrize(
    "dest",
    [
        "app_src/.vscode/tasks.json",
        "app_src/Dockerfile.dockerignore",
        ".devcontainer/README.md",
        ".aws-dev/README.md",
    ],
)
def test_update_creates_dev_container_files_missing_from_existing_project(
    update_project, capsys, dest
):
    """Projects scaffolded before these files existed get them on update."""
    (update_project / dest).unlink()

    os.chdir(update_project)
    run_update(dry_run=False)

    assert f"Created: {dest}" in capsys.readouterr().out
    assert (update_project / dest).exists()


# ---- Zscaler default-group check ----

ZSCALER_GROUPS = """\
[dependency-groups]
dev = ["pytest"]
zscaler = ["gds-idea-pkg-zscaler-fix>=0.1.2"]

[tool.uv]
default-groups = ["dev", "zscaler"]
"""

ZSCALER_PYPROJECT = '[project]\nname = "x"\nversion = "0.0.0"\n\n' + ZSCALER_GROUPS


def test_has_zscaler_default_group_true(tmp_path):
    f = tmp_path / "pyproject.toml"
    f.write_text(ZSCALER_PYPROJECT)
    assert _has_zscaler_default_group(f) is True


def test_has_zscaler_default_group_false_without_group(tmp_path):
    f = tmp_path / "pyproject.toml"
    f.write_text('[project]\nname = "x"\nversion = "0.0.0"\n')
    assert _has_zscaler_default_group(f) is False


def test_has_zscaler_default_group_false_when_not_default(tmp_path):
    """A group that plain `uv sync` doesn't install gets removed/omitted, so it doesn't count."""
    f = tmp_path / "pyproject.toml"
    f.write_text(ZSCALER_PYPROJECT.replace('default-groups = ["dev", "zscaler"]', ""))
    assert _has_zscaler_default_group(f) is False


def test_has_zscaler_default_group_false_for_unparseable_file(tmp_path):
    f = tmp_path / "pyproject.toml"
    f.write_text("not [valid toml")
    assert _has_zscaler_default_group(f) is False


def test_zscaler_projects_to_fix_lists_app_and_root(update_project):
    (update_project / "app_src" / "pyproject.toml").write_text(
        '[project]\nname = "x"\nversion = "0.0.0"\n'
    )
    assert _zscaler_projects_to_fix(update_project, "streamlit") == ["app_src", "."]


def test_zscaler_projects_to_fix_skips_projects_that_have_it(update_project):
    (update_project / "app_src" / "pyproject.toml").write_text(ZSCALER_PYPROJECT)
    assert _zscaler_projects_to_fix(update_project, "streamlit") == ["."]


def test_zscaler_projects_to_fix_skips_missing_app_pyproject(tmp_path):
    (tmp_path / "pyproject.toml").write_text(ZSCALER_PYPROJECT)
    assert _zscaler_projects_to_fix(tmp_path, "fastapi") == []


def test_zscaler_projects_to_fix_static_and_infra_check_root_only(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "0.0.0"\n')
    assert _zscaler_projects_to_fix(tmp_path, "static") == ["."]
    assert _zscaler_projects_to_fix(tmp_path, "infra") == ["."]


def test_zscaler_projects_to_fix_ignores_python_packages(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "0.0.0"\n')
    assert _zscaler_projects_to_fix(tmp_path, "python") == []


def test_update_warns_when_zscaler_group_missing(update_project, capsys):
    (update_project / "app_src").mkdir(exist_ok=True)
    (update_project / "app_src" / "pyproject.toml").write_text(
        '[project]\nname = "x"\nversion = "0.0.0"\n'
    )

    os.chdir(update_project)
    run_update(dry_run=False)

    out = capsys.readouterr().out
    assert "Action needed" in out
    assert "uv add --group zscaler" in out
    assert "gds-idea-pkg-zscaler-fix>=0.1.2" in out
    assert 'default-groups = ["dev", "zscaler"]' in out
    assert "cd app_src" in out


def test_update_warns_about_zscaler_in_dry_run(update_project, capsys):
    os.chdir(update_project)
    run_update(dry_run=True)
    assert "Action needed" in capsys.readouterr().out


def test_update_no_zscaler_warning_when_groups_present(update_project, capsys):
    (update_project / "app_src").mkdir(exist_ok=True)
    (update_project / "app_src" / "pyproject.toml").write_text(ZSCALER_PYPROJECT)
    root = update_project / "pyproject.toml"
    root.write_text(root.read_text() + "\n" + ZSCALER_GROUPS)

    os.chdir(update_project)
    run_update(dry_run=False)

    assert "Action needed" not in capsys.readouterr().out
