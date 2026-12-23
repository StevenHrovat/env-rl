# Plan: SHA-256 digests on ReadFile and WriteFile

Status: proposal against `main` at `ebdebe3`. The criteria are rows `SH-1` to `SH-14` of
[acceptance-criteria.md](./acceptance-criteria.md). Issue: #308.

## Goal

Eval harnesses and RL trainers verify file transfers in the same `ReadFile` or `WriteFile` RPC so
they do not re-read files or run a separate `StartProcess` call to hash them.

- CUJ 1: As an eval harness, I should be able to pass `expected_sha256` when writing a task bundle
  so the guest rejects a corrupted transfer with `DATA_LOSS` and leaves any previous file intact.
- CUJ 2: As a trainer author, I should be able to read the SHA-256 of a trajectory or artifact file
  directly from `ReadFile` so I can record the digest with the rollout and verify later replays.
- CUJ 3: As a client writing at a positive `seek_offset`, I should be able to verify the bytes sent
  in that RPC without forcing the guest to re-read the whole file from disk.

## Background

Today `proto/ateenv/v1alpha/guest.proto` defines `ReadFileResponse` with only `chunk`,
`WriteFileRequest` with `path`, `mode`, `seek_offset`, and `chunk`, and `WriteFileResponse` with
only `bytes_written`. `guest/filesystem` streams every byte through `ReadFile` and `WriteFile` in
O(1) memory, and `internal/apiservice` forwards both streams without buffering.

## Design

### Proto fields and digest format

Add three fields in `proto/ateenv/v1alpha/guest.proto`:

- `ReadFileResponse.sha256` (field 2, `string`): lowercase 64-character hexadecimal SHA-256 digest
  (`[0-9a-f]{64}`) of all bytes streamed by that `ReadFile` call. Every data message carries
  `sha256 == ""`. After `f.Read` reaches `io.EOF`, the guest sends one final `ReadFileResponse` with
  an empty `chunk` and `sha256` set. An empty file (0 bytes, including one created by
  `ReadFileRequest.mode != 0`) sends that single final message with
  `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`. Sending the digest on a
  trailing empty-chunk message preserves O(1) streaming without a lookahead buffer, handles empty
  files uniformly, and remains backwards-compatible with existing Go and Python clients that skip
  empty chunks. A mid-stream read error returns that gRPC error and sends no trailing `sha256`
  message.
- `WriteFileRequest.expected_sha256` (field 5, `string`): optional lowercase 64-character
  hexadecimal SHA-256 digest read from the first message only and ignored on subsequent messages,
  matching `path`, `mode`, and `seek_offset`. When empty, the guest skips verification and still
  computes `WriteFileResponse.sha256`. When non-empty and malformed (anything other than 64
  lowercase hex characters `[0-9a-f]{64}`), `WriteFile` fails with `InvalidArgument` before creating
  or modifying the target file or any temporary file.
- `WriteFileResponse.sha256` (field 2, `string`): lowercase 64-character hexadecimal SHA-256 digest
  of all bytes written in that RPC.

### Seek offset and atomicity

- `seek_offset == 0` with `expected_sha256 != ""`: the guest creates a sibling temporary file in the
  target's parent directory (same filesystem and inside the sandbox root), streams chunks into it
  while updating the SHA-256 hasher, closes it, applies the target file mode (`mode` when non-zero,
  `0644` otherwise), and compares the computed digest against `expected_sha256`. On a match, the
  guest atomically renames the temporary file over the target path and returns `WriteFileResponse`.
  On a mismatch, the guest removes the temporary file and returns `DATA_LOSS`, leaving any previous
  target file intact (or leaving no target file when none existed). On a mid-stream error or client
  cancellation before EOF, the guest removes the temporary file and leaves any previous target file
  intact.
- `seek_offset == 0` with `expected_sha256 == ""`: the guest writes as today while computing the
  SHA-256 incrementally and returns `WriteFileResponse.sha256`.
- `seek_offset > 0`: `sha256` and `expected_sha256` cover only the bytes streamed in that RPC,
  avoiding extra disk reads on large files. Writes occur in place. On an `expected_sha256` mismatch,
  the guest returns `DATA_LOSS`. Partial in-place writes are not rolled back; PR 2 documents this
  explicitly in `proto/ateenv/v1alpha/guest.proto` and `docs/api.md`.

### Proxy forwarding and feature advertisement

- `internal/apiservice` forwards `ReadFile` and `WriteFile` streams unchanged without buffering file
  payloads, preserving `sha256`, `expected_sha256`, and `DATA_LOSS` errors from the guest.
- `GetServerInfoResponse.features` lists `"file_sha256"` (`FeatureFileSHA256 = "file_sha256"` in
  `internal/apiservice/serverinfo.go`).
- Compatibility with older guest images: `GetServerInfo` advertises the API server's support. An
  older guest image running behind a newer `ate-env-api` leaves `sha256` empty on responses and
  ignores `expected_sha256`. Callers that require verification check for a non-empty `sha256` in the
  response when talking to mixed-version fleets.

### Clients

- `clients/go` keeps the existing `ReadFile`, `WriteFile`, and `WriteFileAt` signatures intact, adds
  digest-returning and `expected_sha256` support for callers that opt in, and maps `codes.DataLoss`
  through `fromGRPCError`.
- `clients/python` (`ate_env_rl`) keeps existing `read_file`, `read_file_bytes`, and `write_file`
  callers working, exposes the returned `sha256` on reads and writes, accepts `expected_sha256` on
  `write_file` (mapping `DATA_LOSS` through `map_rpc_error`), and exposes `"file_sha256"` via
  `get_server_info`.

## Pull requests

1. These acceptance criteria.
2. Proto fields in `proto/ateenv/v1alpha/guest.proto`, regenerated Go and Python stubs,
   `guest/filesystem` implementation, `FeatureFileSHA256` in `internal/apiservice/serverinfo.go`,
   tests named by criterion, `docs/api.md`, and `CHANGELOG.md`.
3. `clients/go` and `clients/python` (`ate_env_rl`) support with client tests named by criterion.
