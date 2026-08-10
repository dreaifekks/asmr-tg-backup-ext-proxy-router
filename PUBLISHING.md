# Publishing

Releases use PyPI Trusted Publishing. The repository does not store a PyPI
username, password, or long-lived API token.

## One-time PyPI setup

Until the project exists on PyPI, add a pending GitHub publisher from the
account-level **Publishing** page with these exact values:

| Field | Value |
| --- | --- |
| PyPI project name | `asmr-tg-backup-ext-proxy-router` |
| GitHub owner | `dreaifekks` |
| GitHub repository | `asmr-tg-backup-ext-proxy-router` |
| Workflow filename | `publish-pypi.yml` |
| Environment | `pypi` |

The first successful upload creates the PyPI project and converts the pending
publisher into a normal project publisher.

## Release

1. Publish the compatible `asmr-tg-backup` core release first.
2. Confirm the version in `pyproject.toml`, package `__version__`, the runtime
   manifest, the changelog, and the trusted core catalog are identical.
3. Commit and push the release changes to `master` and wait for CI to pass.
4. Create and push an annotated version tag, for example:

   ```bash
   git tag -a v0.2.0 -m "Release v0.2.0"
   git push origin v0.2.0
   ```

The tag workflow reruns tests, verifies the tag and package metadata, builds and
smoke-tests the wheel, checks both extension entry points, and publishes with a
short-lived OIDC credential.
