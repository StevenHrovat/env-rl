# Provenance: acceptance criteria

Status: describes `main` at `65f6bc1`. All rows are open. The pull request that meets a row adds its
tests and marks it met. The plan is in [README.md](./README.md); issue #307.

## Scope

The `Provenance` message on `Environment` that `ate-env-api` returns from `CreateEnvironment`,
`GetEnvironment`, `ListEnvironments` and `ForkEnvironment`
([internal/apiservice](../../../internal/apiservice)). Unit tests use `internal/internaltest`.

Status values: **open** (planned, no pull request), **PR** (an open pull request meets it), **met**
(on `main`, with the tests named).

## Criteria

| ID   | Criterion                                                                                                                                                                                                                                      | Status | Tests |
| ---- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ | ----- |
| PV-1 | `CreateEnvironment` with `rootfs_image` returns `provenance.rootfs_image` equal to the request and `provenance.template` equal to the derived template it reports. Without `rootfs_image`, `provenance.template` is the resolved template.     | open   |       |
| PV-2 | Each copy from `ForkEnvironment` reports `provenance.source_environment` equal to the source id and `provenance.source_tag` equal to `ForkEnvironmentResponse.source_tag`, and `GetEnvironment` returns the same after `ate-env-api` restarts. | open   |       |
| PV-3 | `provenance.digest` is equal across reads of one environment and for two environments from identical inputs, and differs when any other `Provenance` field differs.                                                                            | open   |       |
| PV-4 | Reading `provenance` through `GetEnvironment` or `ListEnvironments` sends no router request to a suspended environment and does not resume it (as `AE-24`).                                                                                    | open   |       |
| PV-5 | `GetServerInfo.features` lists `"provenance"` exactly when the server fills `Environment.provenance`.                                                                                                                                          | open   |       |
