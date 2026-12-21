"""Tests for manifest module."""

import hashlib

import pytest

from gds_idea_app_kit.manifest import (
    build_manifest,
    get_tracked_files,
    hash_file,
    read_manifest,
    write_manifest,
)

# ---- fixtures ----


@pytest.fixture()
def sample_file(tmp_path):
    """A simple text file for hashing tests."""
    f = tmp_path / "test.txt"
    f.write_text("hello world")
    return f


@pytest.fixture()
def tracked_project(project_dir):
    """A project directory with all tool-owned files present."""
    (project_dir / "app_src").mkdir()
    (project_dir / "app_src" / "Dockerfile").write_text("FROM python:3.13-slim")
    (project_dir / ".devcontainer").mkdir()
    (project_dir / ".devcontainer" / "devcontainer.json").write_text("{}")
    (project_dir / ".devcontainer" / "docker-compose.yml").write_text("services:")
    (project_dir / ".github" / "workflows").mkdir(parents=True)
    (project_dir / ".github" / "workflows" / "ci_cd_cdk_app.yml").write_text("name: CI/CD")
    (project_dir / ".github" / "workflows" / "ci_pr_cdk_app.yml").write_text("name: CI PR")
    (project_dir / ".github" / "CODEOWNERS").write_text("* @gds-idea-senior-ds")
    (project_dir / ".github" / "dependabot.yml").write_text("version: 2")
    (project_dir / "LICENCE").write_text("MIT")
    (project_dir / "dev_mocks").mkdir()
    (project_dir / "dev_mocks" / "dev_mock_authoriser.json").write_text("{}")
    (project_dir / "dev_mocks" / "dev_mock_user.json").write_text("{}")
    return project_dir


# ---- hash_file ----


def test_hash_file_returns_sha256_prefix(sample_file):
    result = hash_file(sample_file)
    expected = f"sha256:{hashlib.sha256(b'hello world').hexdigest()}"
    assert result == expected


def test_hash_file_different_content_gives_different_hash(tmp_path):
    a = tmp_path / "a.txt"
    a.write_text("content a")
    b = tmp_path / "b.txt"
    b.write_text("content b")
    assert hash_file(a) != hash_file(b)


def test_hash_file_same_content_gives_same_hash(tmp_path):
    a = tmp_path / "a.txt"
    a.write_text("same")
    b = tmp_path / "b.txt"
    b.write_text("same")
    assert hash_file(a) == hash_file(b)


def test_hash_file_empty(tmp_path):
    f = tmp_path / "empty.txt"
    f.write_text("")
    expected = f"sha256:{hashlib.sha256(b'').hexdigest()}"
    assert hash_file(f) == expected


def test_hash_file_binary(tmp_path):
    f = tmp_path / "bin.dat"
    data = b"\x00\x01\x02\xff"
    f.write_bytes(data)
    expected = f"sha256:{hashlib.sha256(data).hexdigest()}"
    assert hash_file(f) == expected


# ---- get_tracked_files ----


@pytest.mark.parametrize("framework", ["streamlit", "dash", "fastapi"])
def test_tracked_files_include_common_destinations(framework):
    tracked = get_tracked_files(framework)
    destinations = set(tracked.values())
    assert ".github/workflows/ci_cd_cdk_app.yml" in destinations
    assert ".github/workflows/ci_pr_cdk_app.yml" in destinations
    assert ".github/CODEOWNERS" in destinations
    assert ".github/dependabot.yml" in destinations
    assert "LICENCE" in destinations
    assert ".devcontainer/devcontainer.json" in destinations
    assert ".devcontainer/docker-compose.yml" in destinations
    assert "dev_mocks/dev_mock_authoriser.json" in destinations
    assert "dev_mocks/dev_mock_user.json" in destinations
    assert "app_src/Dockerfile" in destinations


@pytest.mark.parametrize("framework", ["streamlit", "dash", "fastapi"])
def test_tracked_files_web_sources_use_web_common(framework):
    """Web-only files are sourced from web_common/ directory."""
    tracked = get_tracked_files(framework)
    assert "web_common/devcontainer.json" in tracked
    assert "web_common/docker-compose.yml" in tracked


@pytest.mark.parametrize("framework", ["streamlit", "dash", "fastapi"])
def test_tracked_files_codeowners_source_is_template(framework):
    """CODEOWNERS.template is the source key (not CODEOWNERS) for the .github/CODEOWNERS dest."""
    tracked = get_tracked_files(framework)
    assert "common/CODEOWNERS.template" in tracked
    assert tracked["common/CODEOWNERS.template"] == ".github/CODEOWNERS"


@pytest.mark.parametrize("framework", ["streamlit", "dash", "fastapi"])
def test_tracked_files_dockerfile_source_matches_framework(framework):
    tracked = get_tracked_files(framework)
    assert f"{framework}/Dockerfile" in tracked


def test_tracked_files_differ_across_frameworks():
    streamlit = get_tracked_files("streamlit")
    fastapi = get_tracked_files("fastapi")
    assert "streamlit/Dockerfile" in streamlit
    assert "streamlit/Dockerfile" not in fastapi
    assert "fastapi/Dockerfile" in fastapi


def test_tracked_files_infra_has_common_only():
    """Infra projects only track common files (no web, no Dockerfile)."""
    tracked = get_tracked_files("infra")
    destinations = set(tracked.values())
    assert ".github/workflows/ci_cd_cdk_app.yml" in destinations
    assert ".github/workflows/ci_pr_cdk_app.yml" in destinations
    assert ".github/CODEOWNERS" in destinations
    assert ".github/dependabot.yml" in destinations
    assert "LICENCE" in destinations
    # Should NOT have web-specific files
    assert ".devcontainer/devcontainer.json" not in destinations
    assert ".devcontainer/docker-compose.yml" not in destinations
    assert "dev_mocks/dev_mock_authoriser.json" not in destinations
    assert "dev_mocks/dev_mock_user.json" not in destinations
    assert "app_src/Dockerfile" not in destinations


def test_tracked_files_infra_count():
    """Infra projects track exactly 6 common files."""
    tracked = get_tracked_files("infra")
    assert len(tracked) == 6


def test_tracked_files_web_count():
    """Web projects track 15 files (6 common + 7 web + 2 per-framework)."""
    tracked = get_tracked_files("streamlit")
    assert len(tracked) == 15


@pytest.mark.parametrize("framework", ["streamlit", "dash", "fastapi"])
def test_tracked_files_include_dev_container_additions(framework):
    tracked = get_tracked_files(framework)
    assert tracked[f"{framework}/tasks.json"] == "app_src/.vscode/tasks.json"
    assert tracked["web_common/Dockerfile.dockerignore"] == "app_src/Dockerfile.dockerignore"
    assert tracked["web_common/devcontainer-README.md"] == ".devcontainer/README.md"
    assert tracked["web_common/aws-dev-README.md"] == ".aws-dev/README.md"


@pytest.mark.parametrize("framework", ["infra", "static", "python"])
def test_tracked_files_non_web_exclude_dev_container_additions(framework):
    destinations = set(get_tracked_files(framework).values())
    assert "app_src/.vscode/tasks.json" not in destinations
    assert "app_src/Dockerfile.dockerignore" not in destinations
    assert ".aws-dev/README.md" not in destinations


@pytest.mark.parametrize("framework", ["streamlit", "dash", "fastapi"])
def test_tracked_file_templates_exist(framework):
    from gds_idea_app_kit.init import _get_templates_dir

    templates = _get_templates_dir()
    for source in get_tracked_files(framework):
        assert (templates / source).is_file(), source


# ---- read_manifest ----


def test_read_manifest_missing_pyproject(tmp_path):
    assert read_manifest(tmp_path) == {}


def test_read_manifest_no_manifest_section(project_dir):
    assert read_manifest(project_dir) == {}


def test_read_manifest_existing(project_with_manifest):
    result = read_manifest(project_with_manifest)
    assert result["framework"] == "streamlit"
    assert result["app_name"] == "test-app"
    assert result["tool_version"] == "0.1.0"
    assert result["files"]["app_src/Dockerfile"] == "sha256:abc123"
    assert result["files"][".devcontainer/devcontainer.json"] == "sha256:def456"


# ---- write_manifest ----


@pytest.fixture()
def sample_manifest():
    return {
        "framework": "fastapi",
        "app_name": "my-api",
        "tool_version": "0.2.0",
        "files": {"app_src/Dockerfile": "sha256:aaa111"},
    }


def test_write_manifest_creates_section(project_dir, sample_manifest):
    write_manifest(project_dir, sample_manifest)
    result = read_manifest(project_dir)
    assert result["framework"] == "fastapi"
    assert result["app_name"] == "my-api"
    assert result["files"]["app_src/Dockerfile"] == "sha256:aaa111"


def test_write_manifest_preserves_existing_content(project_dir, sample_manifest):
    write_manifest(project_dir, sample_manifest)
    content = (project_dir / "pyproject.toml").read_text()
    assert 'name = "test-app"' in content
    assert 'version = "0.1.0"' in content


def test_write_manifest_overwrites_previous(project_with_manifest, sample_manifest):
    write_manifest(project_with_manifest, sample_manifest)
    result = read_manifest(project_with_manifest)
    assert result["framework"] == "fastapi"
    assert result["app_name"] == "my-api"
    assert ".devcontainer/devcontainer.json" not in result["files"]


# ---- build_manifest ----


def test_build_manifest_hashes_all_tracked_files(tracked_project):
    result = build_manifest(
        framework="streamlit",
        app_name="test-app",
        tool_version="0.1.0",
        project_dir=tracked_project,
    )
    assert result["framework"] == "streamlit"
    assert result["app_name"] == "test-app"
    assert result["tool_version"] == "0.1.0"
    assert len(result["files"]) == 10
    for file_hash in result["files"].values():
        assert file_hash.startswith("sha256:")


def test_build_manifest_skips_missing_files(project_dir):
    (project_dir / "app_src").mkdir()
    (project_dir / "app_src" / "Dockerfile").write_text("FROM python:3.13-slim")

    result = build_manifest(
        framework="streamlit",
        app_name="test-app",
        tool_version="0.1.0",
        project_dir=project_dir,
    )
    assert "app_src/Dockerfile" in result["files"]
    assert ".devcontainer/devcontainer.json" not in result["files"]


def test_build_manifest_hash_matches_content(project_dir):
    content = "FROM python:3.13-slim AS base"
    (project_dir / "app_src").mkdir()
    (project_dir / "app_src" / "Dockerfile").write_text(content)

    result = build_manifest(
        framework="streamlit",
        app_name="test-app",
        tool_version="0.1.0",
        project_dir=project_dir,
    )
    expected = f"sha256:{hashlib.sha256(content.encode()).hexdigest()}"
    assert result["files"]["app_src/Dockerfile"] == expected


def test_build_manifest_infra_tracks_common_files_only(project_dir):
    """Building manifest for infra project only tracks common files."""
    (project_dir / ".github" / "workflows").mkdir(parents=True)
    (project_dir / ".github" / "workflows" / "ci_cd_cdk_app.yml").write_text("name: CI/CD")
    (project_dir / ".github" / "workflows" / "ci_pr_cdk_app.yml").write_text("name: CI PR")
    (project_dir / ".github" / "CODEOWNERS").write_text("* @gds-idea-senior-ds")
    (project_dir / ".github" / "dependabot.yml").write_text("version: 2")
    (project_dir / "LICENCE").write_text("MIT")

    result = build_manifest(
        framework="infra",
        app_name="test-infra",
        tool_version="0.1.0",
        project_dir=project_dir,
    )
    assert len(result["files"]) == 5
    assert "app_src/Dockerfile" not in result["files"]
    assert ".devcontainer/devcontainer.json" not in result["files"]


# ---- round-trip ----


def test_build_write_read_roundtrip(tracked_project):
    """build_manifest -> write_manifest -> read_manifest gives consistent data."""
    manifest = build_manifest(
        framework="streamlit",
        app_name="roundtrip-app",
        tool_version="0.1.0",
        project_dir=tracked_project,
    )
    write_manifest(tracked_project, manifest)
    result = read_manifest(tracked_project)

    assert result["framework"] == manifest["framework"]
    assert result["app_name"] == manifest["app_name"]
    assert result["tool_version"] == manifest["tool_version"]
    assert dict(result["files"]) == manifest["files"]


# ---- techdebt caller ----


@pytest.mark.parametrize(
    "project_type", ["streamlit", "dash", "fastapi", "static", "infra", "python"]
)
def test_every_project_type_tracks_the_techdebt_caller(project_type):
    tracked = get_tracked_files(project_type)
    assert tracked["common/techdebt.yml"] == ".github/workflows/techdebt.yml"


# ---- org ----


def test_build_manifest_records_org(tracked_project):
    """build_manifest stores the org when given, so update can reuse it."""
    manifest = build_manifest(
        framework="streamlit",
        app_name="org-app",
        tool_version="0.1.0",
        project_dir=tracked_project,
        org="gds-dtx",
    )
    assert manifest["org"] == "gds-dtx"


def test_build_manifest_omits_org_when_not_given(tracked_project):
    """build_manifest leaves org out when none is given."""
    manifest = build_manifest(
        framework="streamlit",
        app_name="org-app",
        tool_version="0.1.0",
        project_dir=tracked_project,
    )
    assert "org" not in manifest
