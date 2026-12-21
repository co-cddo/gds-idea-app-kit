# gds-idea-app-kit

CLI tool for scaffolding and maintaining GDS IDEA web apps on AWS.

Generates projects with:
- **Streamlit**, **Dash**, or **FastAPI** framework, or a **static site** built with Eleventy and GOV.UK styling
- AWS CDK infrastructure (ECS Fargate behind ALB with Cognito auth, or Lambda + S3 for static sites)
- VS Code dev container for local development
- Production-ready multi-stage Dockerfile

## Prerequisites

Install with [Homebrew](https://brew.sh/):

```bash
brew install uv node git docker docker-compose colima aws-cdk
```

`idea-app init` will check all prerequisites are installed before creating a project. If anything is missing, it will tell you what to install.

## Installation

`idea-app` is installed as a global CLI tool, not as a per-project dependency. Install it via the [GDS IDEA package index](https://co-cddo.github.io/gds-idea-pypi/).

**Recommended — using `idea-tools`** (see the [index page](https://co-cddo.github.io/gds-idea-pypi/) for one-time setup):

```bash
idea-tools install gds-idea-app-kit
```

**Alternative — without `idea-tools`:**

```bash
uv tool install gds-idea-app-kit --index gds-idea=https://co-cddo.github.io/gds-idea-pypi/simple/
```

To upgrade to the latest version:

```bash
idea-tools upgrade gds-idea-app-kit
# or without idea-tools:
uv tool upgrade gds-idea-app-kit
```

If you previously installed from a git URL, switch to the index:

```bash
idea-tools install gds-idea-app-kit --reinstall
```

Verify it's working:

```bash
idea-app --version
```

## New project

Scaffold a new project with `idea-app init`:

```bash
idea-app init streamlit my-dashboard
```

This creates a directory `gds-idea-app-my-dashboard/` containing:

- `app.py` -- CDK entry point
- `cdk.json` -- CDK configuration
- `app_src/` -- your application code, Dockerfile, and dependencies
- `.devcontainer/` -- VS Code dev container configuration
- `dev_mocks/` -- mock auth data for local development
- `.gitignore` -- pre-configured for Python, CDK, and dev artifacts

The tool runs `cdk init`, `uv init`, copies template files, installs CDK dependencies, and makes an initial git commit. All of this happens automatically.

The project comes with CI/CD already configured. See the [CI/CD deployment guide](docs/guides/ci_cd_pipeline.md)

### Options

```bash
idea-app init <framework> <app-name> [--python 3.13] [--org co-cddo]
```

- `framework`: `streamlit`, `dash`, `fastapi`, or `static`
- `app-name`: short name for your app (lowercase, hyphens ok). The `gds-idea-app-` prefix is added automatically.
- `--python`: Python version for the project (default: 3.13)
- `--org`: GitHub org to use for repo references and CI/CD workflows (default: `co-cddo`). Must be one of `co-cddo`, `gds-dtx`.

### After init

```bash
cd gds-idea-app-my-dashboard

# Create the GitHub repo (requires gh CLI):
gh repo create co-cddo/gds-idea-app-my-dashboard --private --source . --push

# Or add a remote manually:
git remote add origin git@github.com:co-cddo/gds-idea-app-my-dashboard.git
git push -u origin main
```

The printed commands use `co-cddo` by default. If you scaffolded with `--org gds-dtx`, the commands above (and the repo references in the generated CI/CD workflows) use `gds-dtx` instead.

Then open the project in VS Code and reopen in the dev container when prompted.

## Migrating an existing project

If you have a project created from the [gds-idea-app-templates](https://github.com/co-cddo/gds-idea-app-templates) template repository, migrate it to `idea-app`:

```bash
cd gds-idea-app-my-existing-project
idea-app migrate
```

The command is interactive and will:

1. Read your existing `[tool.webapp]` configuration
2. Ask you to confirm before making changes
3. Build a manifest from your current tracked files
4. Remove old `template/` directory, `[project.scripts]`, and `[build-system]` sections
5. Offer to update your files to the latest templates (with a dry-run preview first)

Run this on a clean branch so you can review the changes:

```bash
git checkout -b migrate-to-idea-app
idea-app migrate
git diff
git add -A && git commit -m "Migrate to idea-app"
```

## Updating template files

When `idea-app` is upgraded with new template changes (Dockerfile improvements, devcontainer updates, etc.), update your project:

```bash
cd gds-idea-app-my-dashboard
idea-app update
```

The update command manages files like the Dockerfile, devcontainer config, and docker-compose. It does not touch your application code, `cdk.json`, or `pyproject.toml`.

### How updates work

Each tracked file is compared against the manifest hash from the last update:

| File state | What happens |
|---|---|
| Unchanged since last update | Overwritten with the latest template |
| Locally modified | Skipped. A `.new` file is written alongside for you to review |
| Missing from project | Created |

When files are skipped, you'll see instructions to compare and merge:

```
diff app_src/Dockerfile app_src/Dockerfile.new
```

### Options

```bash
idea-app update [--dry-run] [--force] [--org co-cddo]
```

- `--dry-run`: show what would change without writing anything
- `--force`: overwrite all files, including ones you've modified locally
- `--org`: GitHub org to use for template references. Defaults to the org recorded in `pyproject.toml` when the project was created, then `co-cddo`. Must be one of `co-cddo`, `gds-dtx`.

## Other commands

### smoke-test

Build and health-check the production Docker image:

```bash
idea-app smoke-test              # build + health check
idea-app smoke-test --build-only # just build, skip health check
idea-app smoke-test --wait       # keep running after health check, press Enter to stop
```

### provide-role

Provide AWS credentials to the dev container by assuming the configured IAM role:

```bash
idea-app provide-role                  # assume role from [tool.webapp.dev]
idea-app provide-role --use-profile    # pass through current AWS profile instead
idea-app provide-role --duration 7200  # session duration in seconds (default: 3600)
```

Configure the role ARN in your project's `pyproject.toml`:

```toml
[tool.webapp.dev]
aws_role_arn = "arn:aws:iam::123456789012:role/your-dev-role"
aws_region = "eu-west-2"
```

## Troubleshooting

### `docker compose` not found / unknown shorthand flag `-f`

If `docker compose version` fails or you see `unknown shorthand flag: 'f' in -f` when running `idea-app smoke-test`, the Docker Compose plugin is not registered with the Docker CLI.

`brew install docker-compose` installs the binary but does not automatically register it as a Docker CLI plugin. You need to tell Docker where to find it.

Add the following to `~/.docker/config.json` (create the file if it doesn't exist):

```json
{
  "cliPluginsExtraDirs": [
    "/opt/homebrew/lib/docker/cli-plugins"
  ]
}
```

Then verify:

```bash
docker compose version
```

This should print something like `Docker Compose version v2.x.x`.

### SSL errors on a Zscaler-managed network persist after `idea-app update`

If you're behind the corporate Zscaler TLS-inspecting proxy and still see
Python `CERTIFICATE_VERIFY_FAILED` errors after taking a template update
that adds the [zscaler-fix](https://github.com/co-cddo/gds-idea-pkg-zscaler-fix)
package to your project, the dev container's `.venv` is most likely
stale. `docker-compose.yml` mounts `/app/.venv` as an anonymous volume so
it survives container restarts - which also means it isn't rebuilt just
because the underlying image changed.

```bash
docker compose down -v   # -v removes the anonymous volume
docker compose up --build
```

## Agent skill

[`skills/idea-app-usage/SKILL.md`](skills/idea-app-usage/SKILL.md) teaches AI coding agents such as
OpenCode when and how to use `idea-app`. Developers receive it through
[`idea-oc`](https://github.com/co-cddo/gds-idea-pkg-oc) (`idea-oc sync`), which installs the team's
approved skills.

The skill describes this tool, so change it in the same pull request as any change to a command, flag,
project type or managed file. `tests/test_skill.py` fails if the skill mentions a command or flag that
no longer exists, accepts or omits a project type that `init` handles differently, lists the wrong
managed files for a project type, or leaves a command out.

## Development

```bash
# Clone and install dev dependencies
git clone git@github.com:co-cddo/gds-idea-app-kit.git
cd gds-idea-app-kit
uv sync

# Run unit tests
uv run pytest

# Run integration tests (requires CDK and network access)
uv run pytest -m integration

# Run all tests
uv run pytest -m ""

# Lint and format
uv run ruff check src/ tests/
uv run ruff format src/ tests/
```
