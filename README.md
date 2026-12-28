# sharkops-io/.github

Shared GitHub Actions for every sharkops-io repo. Each repo's own workflow is a
short caller; no build steps are copied into repos.

| Workflow | Does | Ported from (GitLab) |
|---|---|---|
| `secret-scan.yml` | gitleaks over a pull request's own commits, and over the full history of the checked-out commit on any other event (never other refs), with the hex-credential and YAML name/value rules; optional `runs-on` input (default `ubuntu-latest`) | `security/secret-scan.yml` |
| `go.yml` | golangci-lint + `go test -race` | `go/ci.yml` |
| `image.yml` | Buildx build for amd64 and arm64; push to GHCR on main (`:main`, `:sha-*`) and tags (`:vX`, `:latest`) | `docker/build.yml` |
| `chart.yml` | helm lint/template, examples, helm-unittest; on a `X.Y.Z` (or `vX.Y.Z`) tag pushes to `oci://ghcr.io/sharkops-io/charts`; `path` input for a chart outside the repo root | each chart's `.gitlab-ci.yml` |
| `python.yml` | `python -m unittest discover` in the `tests` input directory, standard library only | (new) |
| `promtool.yml` | `promtool check/test` on `examples/rules.yaml` when present | `prometheus/rules.yml` |
| `sign.yml` | cosign keyless signature of a pushed image by digest (Sigstore, logged in public Rekor), then a verify; a caller job after the build, given `image` and `digest` from `image.yml` or `exporter.yml` | (new) |
| `exporter.yml` | The whole exporter pipeline: secret-scan, go, promtool, then image. Each exporter's `ci.yml` is one call to it | (new) |

A caller, for an exporter:

```yaml
name: ci
on:
  pull_request:
  push:
    branches: [main]
    tags: ["v*"]
jobs:
  secret-scan:
    uses: sharkops-io/.github/.github/workflows/secret-scan.yml@main
  go:
    uses: sharkops-io/.github/.github/workflows/go.yml@main
  rules:
    uses: sharkops-io/.github/.github/workflows/promtool.yml@main
  image:
    needs: [secret-scan, go, rules]
    uses: sharkops-io/.github/.github/workflows/image.yml@main
    permissions: { contents: read, packages: write }
  sign:
    needs: [image]
    if: github.event_name != 'pull_request'
    uses: sharkops-io/.github/.github/workflows/sign.yml@main
    permissions: { contents: read, packages: write, id-token: write }
    with:
      image: ${{ needs.image.outputs.image }}
      digest: ${{ needs.image.outputs.digest }}
```

Images are signed keyless: verify with `cosign verify <image>@<digest>
--certificate-identity https://github.com/sharkops-io/.github/.github/workflows/sign.yml@refs/heads/main
--certificate-oidc-issuer https://token.actions.githubusercontent.com`.

## Releasing

Every repo here releases from a version tag on its default branch. The tags come
from [`releases.yaml`](releases.yaml), one line per repo:

1. Merge the change in its own repo and let its checks finish.
2. Raise the repo's version in `releases.yaml` in a pull request here. The
   `releases` check lists the commits that would go out, and fails when the
   version is not newer, nothing changed, or a check failed on that commit.
3. Merge it. `releases.yml` tags the newest commit of that repo's default
   branch, and the tag starts the repo's release build. `shark-ng-table` gets a
   GitHub release instead, which publishes to npm; its `package.json` must
   already carry the version. A pre-release is still made by hand.

The tags are made by the organization's private GitHub App "SharkOps Releases",
which has `contents: write` on those repos. No key is stored anywhere: the App
trusts `releases.yml` of this repo, on `main`, on a push. A new repo needs a line
in `releases.yaml` and the App installed on it.

## License

Apache License 2.0. See [LICENSE](LICENSE).
