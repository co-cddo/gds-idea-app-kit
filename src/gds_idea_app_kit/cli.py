"""CLI entry point for idea-app."""

import click

from gds_idea_app_kit import DEFAULT_PYTHON_VERSION, GITHUB_ORGS, __version__

# Allow underscores as aliases for hyphenated commands, so that both
# ``idea-app smoke-test`` and ``idea-app smoke_test`` work.
_ALIASES: dict[str, str] = {
    "smoke_test": "smoke-test",
    "provide_role": "provide-role",
}


def _validate_org(ctx: click.Context, param: click.Parameter, value: str | None) -> str | None:
    """Validate that --org, if given, is one of the supported GITHUB_ORGS."""
    if value is not None and value not in GITHUB_ORGS:
        raise click.BadParameter(
            f"'{value}' is not a supported org. Choose from: {', '.join(GITHUB_ORGS)}."
        )
    return value


_org_option = click.option(
    "--org",
    default=None,
    callback=_validate_org,
    help=f"GitHub org to use (default: GITHUB_ORG). Must be one of: {', '.join(GITHUB_ORGS)}.",
)


class AliasGroup(click.Group):
    """Click group that silently resolves underscore command aliases."""

    def get_command(self, ctx: click.Context, cmd_name: str) -> click.Command | None:
        cmd_name = _ALIASES.get(cmd_name, cmd_name)
        return super().get_command(ctx, cmd_name)


@click.group(cls=AliasGroup)
@click.version_option(version=__version__, prog_name="idea-app")
def cli():
    """GDS IDEA App Kit - scaffold and maintain CDK projects on AWS."""


@cli.command()
@click.argument(
    "framework",
    type=click.Choice(["streamlit", "dash", "fastapi", "static", "infra", "python"]),
)
@click.argument("app_name")
@click.option(
    "--python",
    "python_version",
    default=DEFAULT_PYTHON_VERSION,
    show_default=True,
    help="Python version for the project.",
)
@click.option(
    "--no-publish",
    is_flag=True,
    help="Skip the gds-idea-pypi publish workflow (python projects only).",
)
@_org_option
def init(framework: str, app_name: str, python_version: str, no_publish: bool, org: str | None):
    """Scaffold a new project: idea-app init <framework|infra|python> <app-name>."""
    from gds_idea_app_kit.init import run_init

    run_init(
        framework=framework,
        app_name=app_name,
        python_version=python_version,
        no_publish=no_publish,
        org=org,
    )


@cli.command()
@click.option("--dry-run", is_flag=True, help="Show what would change without applying.")
@click.option("--force", is_flag=True, help="Overwrite locally modified files.")
@_org_option
def update(dry_run: bool, force: bool, org: str | None):
    """Update tool-owned files in an existing project."""
    from gds_idea_app_kit.update import run_update

    run_update(dry_run=dry_run, force=force, org=org)


@cli.command("smoke-test")
@click.option("--build-only", is_flag=True, help="Only build the Docker image, skip health check.")
@click.option("--wait", is_flag=True, help="Keep container running until Enter is pressed.")
def smoke_test(build_only: bool, wait: bool):
    """Build and health-check the production Docker image."""
    from gds_idea_app_kit.smoke_test import run_smoke_test

    run_smoke_test(build_only=build_only, wait=wait)


@cli.command("provide-role")
@click.option("--use-profile", is_flag=True, help="Use current AWS profile directly.")
@click.option(
    "--duration",
    type=int,
    default=3600,
    show_default=True,
    help="Session duration in seconds for role assumption.",
)
def provide_role(use_profile: bool, duration: int):
    """Provide AWS credentials to the dev container."""
    from gds_idea_app_kit.provide_role import run_provide_role

    run_provide_role(use_profile=use_profile, duration=duration)


@cli.command()
def migrate():
    """Migrate an existing project from the old template to idea-app."""
    from gds_idea_app_kit.migrate import run_migrate

    run_migrate()


@cli.command()
@click.option(
    "--no-publish",
    is_flag=True,
    help="Skip the gds-idea-pypi publish workflow (python packages only).",
)
@_org_option
def adopt(no_publish: bool, org: str | None):
    """Add CI/CD and config to an existing project (CDK or Python package)."""
    from gds_idea_app_kit.adopt import run_adopt

    run_adopt(no_publish=no_publish, org=org)
