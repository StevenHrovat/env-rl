# File SHA-256: acceptance criteria

Status: describes `main` at `ebdebe3`. All rows are open. The pull request that meets a row adds its
tests and marks it met. The plan is in [README.md](./README.md); issue #308.

## Scope

The `sha256` and `expected_sha256` fields on `ReadFileResponse`, `WriteFileRequest`, and
`WriteFileResponse` in [guest/filesystem](../../../guest/filesystem), unbuffered proxy forwarding
and `"file_sha256"` feature advertisement in [internal/apiservice](../../../internal/apiservice),
and client exposure in [clients/go](../../../clients/go) and
[clients/python](../../../clients/python).

Status values: **open** (planned, no pull request), **PR** (an open pull request meets it), **met**
(on `main`, with the tests named).

## Criteria

| ID    | Criterion                                                                                                                                                                                                                                              | Status | Tests                                                                          |
| ----- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------ | ------------------------------------------------------------------------------ |
| SH-1  | `ReadFile` sends data chunks with `sha256 == ""` and finishes with one trailing `ReadFileResponse` carrying empty `chunk` and `sha256` equal to the lowercase 64-character hex SHA-256 of all bytes read, for both single-chunk and multi-chunk files. | open   | `guest/filesystem`: `TestSH1ReadFileReportsSHA256`                             |
| SH-2  | `ReadFile` on a 0-byte file (including one created by `ReadFileRequest.mode != 0`) sends one final `ReadFileResponse` with empty `chunk` and `sha256 == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"`.                           | open   | `guest/filesystem`: `TestSH2ReadFileEmptyReportsSHA256`                        |
| SH-3  | `ReadFile` that fails on open (`NotFound`, `PermissionDenied`, `InvalidArgument`) or mid-stream returns that gRPC error and sends no trailing `sha256` message.                                                                                        | open   | `guest/filesystem`: `TestSH3ReadFileErrorOmitsSHA256`                          |
| SH-4  | `WriteFile` with `seek_offset == 0` and `expected_sha256 == ""` writes the file and returns `WriteFileResponse.sha256` equal to the lowercase 64-character hex SHA-256 of all bytes written, including 0-byte writes.                                  | open   | `guest/filesystem`: `TestSH4WriteFileReportsSHA256`                            |
| SH-5  | `WriteFile` with `seek_offset == 0` and a matching `expected_sha256` writes to a sibling temporary file in the target directory, applies the target mode, renames it into place on match, leaves no temporary file behind, and returns `sha256`.       | open   | `guest/filesystem`: `TestSH5WriteFileExpectedSHA256MatchAtomicRename`          |
| SH-6  | `WriteFile` with `seek_offset == 0` and a mismatching `expected_sha256` returns `DATA_LOSS`, removes the sibling temporary file, and leaves any previous target file intact (or leaves no target file when none existed).                              | open   | `guest/filesystem`: `TestSH6WriteFileExpectedSHA256MismatchPreservesTarget`    |
| SH-7  | `WriteFile` with `seek_offset == 0` and non-empty `expected_sha256` that ends early on client cancel or stream error removes the sibling temporary file and leaves any previous target file intact.                                                    | open   | `guest/filesystem`: `TestSH7WriteFileEarlyCancelCleansUpTempFile`              |
| SH-8  | `WriteFile` with `seek_offset > 0` computes `WriteFileResponse.sha256` over only the bytes streamed in that RPC, leaving bytes outside the written range unhashed.                                                                                     | open   | `guest/filesystem`: `TestSH8WriteFileSeekOffsetHashesStreamedBytesOnly`        |
| SH-9  | `WriteFile` with `seek_offset > 0` and a matching `expected_sha256` succeeds with the streamed-bytes digest; with a mismatching `expected_sha256` it returns `DATA_LOSS` without rolling back the in-place write.                                      | open   | `guest/filesystem`: `TestSH9WriteFileSeekOffsetExpectedSHA256`                 |
| SH-10 | `WriteFile` reads `expected_sha256` from the first message only and ignores it on subsequent messages; a non-empty `expected_sha256` that is not 64 lowercase hex characters fails with `InvalidArgument` before creating or modifying any file.       | open   | `guest/filesystem`: `TestSH10WriteFileExpectedSHA256ValidationAndFirstMsgOnly` |
| SH-11 | `internal/apiservice` proxies `ReadFile` and `WriteFile` forwarding `sha256`, `expected_sha256`, and `DATA_LOSS` unchanged without buffering file payloads.                                                                                            | open   | `internal/apiservice`: `TestSH11ProxyForwardsFileSHA256AndDataLoss`            |
| SH-12 | `GetServerInfoResponse.features` lists `"file_sha256"`.                                                                                                                                                                                                | open   | `internal/apiservice`: `TestSH12GetServerInfoListsFileSHA256`                  |
| SH-13 | `clients/go` exposes `sha256` on file reads and writes, sends `expected_sha256` on writes, maps `DATA_LOSS` on mismatch, and preserves existing `ReadFile`, `WriteFile`, and `WriteFileAt` behavior.                                                   | open   | `clients/go`: `TestSH13ClientFileSHA256`                                       |
| SH-14 | `clients/python` (`ate_env_rl`) exposes `sha256` on file reads and writes, accepts `expected_sha256` on `write_file` (surfacing `DATA_LOSS` on mismatch), preserves existing callers, and exposes `"file_sha256"` via `get_server_info`.               | open   | `clients/python`: `test_sh14_file_sha256`                                      |
