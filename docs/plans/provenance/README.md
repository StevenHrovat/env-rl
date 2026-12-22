# Plan: provenance of an environment

Status: proposal against `main` at `65f6bc1`. The criteria are rows `PV-1` to `PV-20` of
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
be read. Substrate also keeps only the current egress policy. Substrate `v1.1.0` has `ListTags` and
`ListActorTemplates`, but egress policies have no list RPC, so reading the policy during
`ListEnvironments` costs one RPC per item, and a tag read fails once the caller deletes the tag.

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
  policy (`Rules: []`). When `CreateEnvironmentRequest.egress_policy` is omitted and
  `s.DefaultEgressPolicy != nil`, the effective policy is `s.DefaultEgressPolicy`
  (`internal/apiservice/server.go`), so the digest is not `""`. Later `SetEnvironmentEgressPolicy`
  calls do not change `egress_policy_digest` or `digest`.
- Egress pair encoding: the digest is `"sha256:" + hex(sha256(bytes))`, where `bytes` is
  `"ate-env-egress-v1\n"` followed by one line per distinct pair,
  `<len>:<protocol><len>:<hostname><len>:<port>\n`, with each `<len>` the decimal UTF-8 byte length
  of the value after it. `<protocol>` is `http`, `https` or `tls_passthrough` (the `EgressRule`
  oneof field name). `<hostname>` is the hostname as accepted by `checkEgressHostnames`. `<port>` is
  the decimal port number without leading zeros (`80` and `443` for an omitted `Ports` on `http` and
  `https`), or the fixed token `*` for `Ports.all`. Lines are sorted by byte order. The encoding
  does not depend on the internal `egressPortKey` type, so server versions produce the same bytes
  for the same policy.
- `source_environment`: for a fork copy, the immediate source environment ID at fork time (`""` for
  non-forked environments). Identifies the source by ID only and does not track later ID reuse after
  deletion. A chained fork (`A -> B -> C`) records `B`.
- `source_tag`: for a fork copy, `ForkEnvironmentResponse.source_tag` (`""` for non-forked
  environments).
- Fork copies: `rootfs_image_digest` and `guest_image` are copied from the source's store record at
  fork time, not read from the template, because a copy resumes from the source's snapshot and an
  operator can register a base template again under the same name with a new guest image. When the
  source has no record (created before provenance was on, informer lag, or UID mismatch), the copy's
  record is still written with lineage and `egress_policy_digest`, and `rootfs_image_digest` and
  `guest_image` are `""`.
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

Provenance is opt-in with a new boolean flag `--environment-provenance` (default off). The server
refuses to start when the flag is set and `--environment-store` is empty. "Provenance on" means
`s.Store != nil` and the flag set. This keeps the met criterion `EM-3`
(`docs/plans/ate-env-api/acceptance-criteria.md`: no store object for an environment with no labels
and no time to live) and its tests `TestNoTimeToLiveMakesNoKubernetesCall` and
`TestNoLabelsMakesNoKubernetesCall` intact by default. With provenance on, `EM-3` does not apply:
every `CreateEnvironment` writes one store object and makes at most one `GetActorTemplate` call, and
every `ForkEnvironment` writes one store object per copy (up to 64). PR 2 states this exception in
`docs/plans/ate-env-api/acceptance-criteria.md` and `environment-metadata.md`.

- **Provenance on:** `GetServerInfoResponse.features` lists `"provenance"`. `CreateEnvironment`,
  `ForkEnvironment`, and `SetEnvironmentTimeToLive` return the written provenance directly without
  waiting for the informer. `GetEnvironment` and `ListEnvironments` read provenance from the store
  informer (`withMetadata`), adding zero Substrate control-plane RPCs and zero router calls. During
  informer lag, on UID mismatch after ID reuse, or for environments created before provenance was
  on, `Environment.provenance` is unset (`nil`). On partial failure during `ForkEnvironment`,
  `undoFork` removes created copy actors, their store records, and the fork tag.
- **Provenance off (default: `--environment-store` empty, or `--environment-provenance` unset):**
  `GetServerInfoResponse.features` does not list `"provenance"`, `Environment.provenance` is unset
  (`nil`) on all responses, and no provenance is written.

### Access control and threat model

Authorization in `internal/apiservice/authz.go` is per gRPC method. A principal authorized for
`GetEnvironment` or `ListEnvironments` without `GetEnvironmentEgressPolicy` receives
`provenance.egress_policy_digest`, `source_environment`, and `source_tag`. That lets the principal
detect whether two environments started with the same egress policy and test small rule sets offline
by trial. Provenance stays on `Environment` under the read method's existing atespace check; PR 2
documents this exposure in `docs/security/threat-model.md`.

## Pull requests

1. These acceptance criteria.
2. Proto field, `--environment-provenance` flag, `envstore` persistence, `internal/apiservice`
   implementation with tests named by criterion, `docs/api.md`, `docs/glossary.md`,
   `docs/security/threat-model.md`, the `EM-3` exception in `docs/plans/ate-env-api`, and
   `CHANGELOG.md`.
3. `clients/go` and `clients/python` (`ate_env_rl`) support with client tests named by criterion.
