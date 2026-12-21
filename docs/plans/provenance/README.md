# Plan: provenance of an environment

Status: proposal against `main` at `65f6bc1`. The criteria are rows `PV-1` to `PV-5` of
[acceptance-criteria.md](./acceptance-criteria.md). Issue: #307.

## Goal

A caller reads one record that says what an environment runs, and for a fork copy where it came
from, so that an RL or eval run can be reproduced and audited.

- CUJ 1: As a trainer author, I should be able to read the template, rootfs image, guest build and
  egress policy of an environment in one call, so that I can record them with a rollout.
- CUJ 2: As an eval harness, I should be able to read the source environment and snapshot tag of a
  fork copy after the fork response is gone, so that I can link a copy back to its source.
- CUJ 3: As a caller comparing runs, I should be able to compare one digest, so that I can tell
  whether two environments started from the same inputs.

## Background

Today a caller collects these facts from several places: the `CreateEnvironmentRequest`, the derived
template name (`<base>-<digest:12>`), the base template's guest, `GetEnvironmentEgressPolicy`, and
`ForkEnvironmentResponse.source_tag`, which only the forking caller sees. Fork copies start with
empty labels.

## Design

A read-only `Provenance` message on `Environment`, filled by the server: `template`, `rootfs_image`,
`guest_version`, `egress_policy_digest`, `source_environment`, `source_tag` and `digest` (sha256
over a canonical encoding of the other fields). `GetServerInfo` lists `"provenance"`. No new RPC.
Callers cannot write it.

## Open questions

1. The environment store as the home of fork lineage.
2. Whether `egress_policy_digest` follows `SetEnvironmentEgressPolicy`.
3. Reading the guest version without waking a suspended environment.

## Pull requests

1. These criteria.
2. The proto field and the server, with tests named by criterion, and `docs/api.md`.
3. The Go and Python clients.
