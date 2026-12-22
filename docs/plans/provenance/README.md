# Plan: provenance of an environment

Status: proposal against `main` at `65f6bc1`. The criteria are rows `PV-1` to `PV-19` of
[acceptance-criteria.md](./acceptance-criteria.md). Issue: #307.

## Goal

A caller reads one record that says what an environment started from, and for a fork copy where it
came from, so that an RL or eval run can be reproduced and audited.

- CUJ 1: As a trainer author, I should be able to read the rootfs digest, guest image and initial
  egress policy digest of an environment in one call, so that I can record them with a rollout.
- CUJ 2: As an eval harness, I should be able to read the source environment and snapshot tag of a
  fork copy after the fork response is gone and after the tag is deleted, so that I can link a copy
  back to its source.
- CUJ 3: As a caller comparing runs, I should be able to compare one immutable digest, so that I can
  tell whether two environments started from the same inputs.

## Background

Today a caller collects these facts from several places: `CreateEnvironmentRequest.rootfs_image`,
the derived template name (`<base>-<digest:12>`), the base template's guest image volume,
`GetEnvironmentEgressPolicy`, and `ForkEnvironmentResponse.source_tag`, which only the forking
caller sees. Fork copies start with empty labels.

Substrate persists immutable `Actor.source_tag` and `Tag.source_actor`, so `source_tag` survives a
server restart without a store. However, `proto/ateenv/v1alpha/env.proto` instructs callers to
delete the tag once every copy has suspended or been deleted, after which `Tag.source_actor` cannot
be read. Substrate also keeps only the current egress policy and provides no batch
`ListActorEgressPolicies`, `GetActorTemplate`, or `GetTag` RPCs; reading them per item during
`ListEnvironments` would issue 1,000 to 3,000 extra control-plane RPCs on a full 1,000-item page.

## Design

### Message

Add an optional read-only `Provenance` message on `Environment`:

- `rootfs_image_digest`: canonical `sha256:<64-lowercase-hex>` digest of `Containers[0].Image` on
  the resolved `ActorTemplate`, or `""` when `rootfs_image` was omitted and the base template's
  container image is not pinned by digest. Using the digest matches `getOrCreateImageTemplate`,
  which reuses a derived template across repository aliases with the same digest.
- `guest_image`: image reference of the `GuestVolumeName` image volume on the resolved
  `ActorTemplate`, or `Containers[0].Image` when the template mounts no guest volume.
  `cmd/ate-env-guest` embeds no version flag, so the template's guest image reference is the
  non-waking guest identifier.
- `egress_policy_digest`: create-time (or fork-time) digest of the effective egress policy. `""`
  when no policy is attached; `"sha256:<64-lowercase-hex>"` over the sorted canonical
  `(protocol, hostname, port)` pair set matching `sameEgressAccess`
  (`internal/apiservice/egresspolicy.go`) when a policy is attached, including an empty deny-all
  policy (`Rules: []`). Later `SetEnvironmentEgressPolicy` calls do not change
  `egress_policy_digest` or `digest`.
- `source_environment`: for a fork copy, the immediate source environment ID at fork time (`""` for
  non-forked environments). Identifies the source by ID only and does not track later ID reuse after
  deletion. A chained fork (`A -> B -> C`) records `B`.
- `source_tag`: for a fork copy, `ForkEnvironmentResponse.source_tag` (`""` for non-forked
  environments).
- `digest`: `"v1:" + hex(sha256(canonical_bytes))`, where `canonical_bytes` is
  `"ate-env-provenance-v1\n"` followed by length-prefixed UTF-8 lines `<name>=<byte_len>:<value>\n`
  in fixed order: `template_atespace`, `template_name` (both read from `Environment.template`,
  avoiding a duplicate template field on `Provenance`), `rootfs_image_digest`, `guest_image`,
  `egress_policy_digest`, `source_environment`, and `source_tag`.

### Digest stability

`v1:` hashes those seven fields in that fixed order. Future server versions that add fields to
`Provenance` keep `v1:` digests identical for unchanged environments; incorporating a new field
requires a new scheme prefix (`v2:`).

### Storage and feature gate

Provenance is stored in `internal/envstore` alongside `labels` and `expire_time` (keyed by
`(atespace, id)` and checked against `actor.metadata.uid`), written at `CreateEnvironment` and
`ForkEnvironment` time.

- **Store on (`s.Store != nil`):** `GetServerInfoResponse.features` lists `"provenance"`.
  `CreateEnvironment`, `ForkEnvironment`, and `SetEnvironmentTimeToLive` return the written
  provenance directly without waiting for the informer. `GetEnvironment` and `ListEnvironments` read
  provenance from the store informer (`withMetadata`), adding zero Substrate control-plane RPCs and
  zero router calls. During informer lag, on UID mismatch after ID reuse, or for environments
  created before provenance existed, `Environment.provenance` is unset (`nil`). On partial failure
  during `ForkEnvironment`, `undoFork` removes created copy actors, their store records, and the
  fork tag.
- **Store off (`s.Store == nil`, default `--environment-store=none`):**
  `GetServerInfoResponse.features` does not list `"provenance"`, and `Environment.provenance` is
  unset (`nil`) on all responses.

### Access control and threat model

Authorization in `internal/apiservice/authz.go` is per gRPC method. A principal authorized for
`GetEnvironment` or `ListEnvironments` without `GetEnvironmentEgressPolicy` receives
`provenance.egress_policy_digest`, `source_environment`, and `source_tag`. That lets the principal
detect whether two environments started with the same egress policy and test small rule sets offline
by trial. Provenance stays on `Environment` under the read method's existing atespace check; PR 2
documents this exposure in `docs/security/threat-model.md`.

## Pull requests

1. These acceptance criteria.
2. Proto field, `envstore` persistence, `internal/apiservice` implementation with tests named by
   criterion, `docs/api.md`, `docs/glossary.md`, `docs/security/threat-model.md`, and
   `CHANGELOG.md`.
3. `clients/go` and `clients/python` (`ate_env_rl`) support with client tests named by criterion.
