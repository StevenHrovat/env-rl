# agent-sandbox driver: acceptance criteria

Status: `AD-1` to `AD-38` are open. The plan is in [README.md](./README.md).

Status values: **met** (on `main`, with the tests named), **open** (planned, no pull request).

Ids are stable. A new criterion takes the next number, thus the ids within a group are not always
consecutive. The letter in a section title names the group and is not part of the id.

## Scope (A)

| ID   | Criterion                                                                                                                                                                                                                                                                                          | Status | Tests |
| ---- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ | ----- |
| AD-1 | `ate_env_rl` imports nothing from `ate_env_agent_sandbox`, at module level or in a function, and `hack/verify/layers.py` passes with the new distribution listed under `integrations/`. The caller passes the driver with `SandboxFleet(driver=...)`, and `FleetConfig.backend` gets no new value. | open   |       |
| AD-2 | `ate_env_agent_sandbox` depends on `ate-env-rl` and `kubernetes` only. It imports no gRPC stub of `ate-env-api` and no other Agent Sandbox client library.                                                                                                                                         | open   |       |
| AD-3 | A contract suite runs the same tests against the mock driver and against `AgentSandboxDriver` on a fake Kubernetes API. Each criterion of groups C and D names a test of that suite.                                                                                                               | open   |       |

## Objects (B)

| ID    | Criterion                                                                                                                                                                                                                                                       | Status | Tests |
| ----- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ | ----- |
| AD-4  | `ensure_template` creates one `SandboxTemplate` and one `SandboxWarmPool` with zero replicas for a run, an image and a sandbox type. A second call with the same inputs creates nothing and returns the same template ID. The fleet does not call it (`AD-25`). | open   |       |
| AD-5  | A different run ID, a different image or a different sandbox type gives a different template ID, from `ensure_template` and from the first-use step of `AD-25`.                                                                                                 | open   |       |
| AD-6  | The rendered pod template has the runtime class, node selector, tolerations, resource limits and extra pod settings of the sandbox type, and the task image in the runtime container.                                                                           | open   |       |
| AD-7  | `warm_pool` and `resize_pool` set the pool's `replicas`; with `wait=True` they return when that many replicas are ready or raise at the timeout. `unwarm_pool` sets zero. `pool_size` returns the ready count.                                                  | open   |       |
| AD-8  | `acquire` creates one `SandboxClaim` on the pool of the template and returns when the claim names a sandbox and its pod is ready. It raises a start error at `timeout_s` and deletes the claim.                                                                 | open   |       |
| AD-9  | `release` deletes the claim. A second `release` of the same instance is not an error. `release(recycle=True)` raises `NotImplementedError` and deletes nothing.                                                                                                 | open   |       |
| AD-10 | Each object the driver creates has the run ID as a label. `reap(run_id)` deletes the claims, pools and derived templates of that run and no object of a different run. `AD-40` covers two runs with the same image.                                             | open   |       |
| AD-11 | `verify_teardown` reports each object of the run that is still there after a reap.                                                                                                                                                                              | open   |       |
| AD-12 | With a time to live, each claim has `lifecycle.shutdownTime`, and the driver renews it while the instance is held. Without one, the claim has no shutdown time.                                                                                                 | open   |       |
| AD-13 | With labels configured, each claim and its pod have the labels.                                                                                                                                                                                                 | open   |       |

## Commands (C)

| ID    | Criterion                                                                                                                                                                                                                                                                                                                | Status | Tests |
| ----- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------ | ----- |
| AD-14 | `exec` returns the exit code of the command, and stdout and stderr as separate strings.                                                                                                                                                                                                                                  | open   |       |
| AD-15 | A command that runs past `timeout_s` returns `timed_out=True`, and its process is not in the pod afterward. `AD-33` to `AD-37` state the mechanism and the limit of each command form.                                                                                                                                   | open   |       |
| AD-16 | `cwd` and `env` apply to the command. A missing `argv[0]` raises `CommandStartError`; a shell string with an unknown command exits 127.                                                                                                                                                                                  | open   |       |
| AD-17 | `stream_process` yields the output of the process in order and ends when the process exits.                                                                                                                                                                                                                              | open   |       |
| AD-18 | When an exec fails to start or its stream ends with no status, and the pod is deleted or replaced under the same name (a different UID than at `acquire`), `exec`, `write_file` and `read_file_bytes` raise a lost-sandbox error. An API server failure raises an infrastructure error. Neither returns an `ExecResult`. | open   |       |

## Files (D)

| ID    | Criterion                                                                                                                                                    | Status | Tests |
| ----- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------ | ----- |
| AD-19 | `write_file` then `read_file_bytes` returns the same bytes for binary content up to the documented limit. Content over the limit raises before any transfer. | open   |       |
| AD-20 | `read_file_bytes` of a missing path raises the same error class as the Substrate runtime.                                                                    | open   |       |

## Unsupported features (E)

| ID    | Criterion                                                                                                                                                                                                                                                                                 | Status | Tests |
| ----- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ | ----- |
| AD-21 | A fleet configuration that needs an egress policy (`FleetConfig.egress_policy`, or a loaded task with a policy) fails at preflight with a message that names the feature. No object is created. This needs `AD-31`. No fleet strategy needs suspend or fork, and `AD-9` covers `recycle`. | open   |       |

## Sandbox types (F)

| ID    | Criterion                                                                                                                                                                                                              | Status | Tests |
| ----- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ | ----- |
| AD-22 | Each preset (arm64, Kata, Firecracker, GPU, Windows containers, Android) renders the template settings its page documents, and each page states the isolation of the type.                                             | open   |       |
| AD-23 | A sandbox type with a command form other than `bash -c` runs a string command through that form. `PodExecRuntime` overrides `initialize`, and `init_script` runs through that form too, with no `bash` in the command. | open   |       |
| AD-24 | A sandbox type with a readiness command makes `acquire` wait until the command exits 0, within `timeout_s`.                                                                                                            | open   |       |

## Templates and pools on first use (G)

| ID    | Criterion                                                                                                                                                                                                                                                                                                                                                | Status | Tests |
| ----- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ | ----- |
| AD-25 | With `rootfs_image` set and no earlier `ensure_template` call, `warm_pool`, `resize_pool` with more than zero replicas, and `acquire` create the `SandboxTemplate` and the `SandboxWarmPool` of `(run ID, template_id, rootfs_image, sandbox type)` when they are missing, then do their own work.                                                       | open   |       |
| AD-26 | Repeated calls and concurrent calls with one key create each object one time. `AlreadyExists` from the API server for an object with the run label of this run is not an error. For an object with a different run label or with none, the call raises and changes nothing. After the first success, a call makes no API request for the first-use step. | open   |       |
| AD-27 | `ensure_template(env)` returns the template name that the first-use step gives for the run ID of the driver and `env.image`. A later call with that name as `template_id` and no `rootfs_image` uses the same template and pool.                                                                                                                         | open   |       |
| AD-28 | With no `rootfs_image`, `template_id` names a `SandboxTemplate` that exists. The driver creates the pool only, with the run ID in its name hash and as a label. A missing template raises an error that names it, and the driver creates nothing. `reap` deletes that pool and does not delete that template.                                            | open   |       |
| AD-29 | `unwarm_pool` and `pool_size` for a key with no pool create nothing. `pool_size` returns 0.                                                                                                                                                                                                                                                              | open   |       |
| AD-30 | A first-use step that must create an object, with no run ID in the call and none in the driver, raises before any write.                                                                                                                                                                                                                                 | open   |       |
| AD-39 | A driver instance serves one run: the run ID of the constructor, or of the first call that carries one. A call with a different run ID raises before any write. `resize_pool`, `unwarm_pool`, `pool_size` and `ensure_template` use the run ID of the driver.                                                                                            | open   |       |
| AD-40 | Two drivers with different run IDs, in one namespace, with the same `template_id`, `rootfs_image` and sandbox type, create two templates and two pools. A resize by one run does not change the pool of the other. After `reap` of the first run, the template, the pool and the claims of the second run are there, and its `acquire` works.            | open   |       |

## Preflight (H)

| ID    | Criterion                                                                                                                                                                                                                                                                                                            | Status | Tests |
| ----- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ | ----- |
| AD-31 | Core (PR 1a): the preflight of `SandboxFleet` and of `AsyncSandboxFleet` calls `BackendDriver.check_egress_policy()` when `FleetConfig.egress_policy` is set or a loaded task has a policy, and does not call it otherwise. The default returns, and preflight with the Substrate and mock drivers passes as before. | open   |       |
| AD-32 | A call of `warm_pool`, `resize_pool`, `unwarm_pool`, `pool_size` or `acquire` with `egress_policy` raises an error that names the feature, before any request to the Kubernetes API.                                                                                                                                 | open   |       |

## Backend label (K)

| ID    | Criterion                                                                                                                                                                                                                                                                                                                                                                                                                             | Status | Tests |
| ----- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ | ----- |
| AD-41 | Core (PR 1b): a fleet with `driver=` and a driver whose `backend_name` is not in `ALLOWED_BACKENDS` uses that name as the backend label of its phases and metrics and as the key of `RunReport.environment`, with no `endpoint` entry of Substrate. With `AgentSandboxDriver` the label is `agent-sandbox`. `FleetConfig.backend` accepts the same values as before, and the reports of the Substrate and mock drivers do not change. | open   |       |

## Timeouts (I)

| ID    | Criterion                                                                                                                                                                                                                       | Status | Tests |
| ----- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ | ----- |
| AD-33 | With the `bash -c` form, after a timeout no process of the command's process group is in the pod. This includes a child that the command started in the group.                                                                  | open   |       |
| AD-34 | When the exec returns no status within `timeout_s` plus the grace period, the runtime ends the command through a second exec and returns `timed_out=True`. When the second exec fails, the call raises an infrastructure error. | open   |       |
| AD-35 | A `stream_process` iterator that the caller closes before the process exits ends the process through a second exec.                                                                                                             | open   |       |
| AD-36 | With a Windows command form, after a timeout the command and its child processes are not in the container.                                                                                                                      | open   |       |
| AD-37 | With the Android command form, after a timeout the `adb` client is not in the pod and the command is not in the device's process list.                                                                                          | open   |       |

## Pod identity (J)

| ID    | Criterion                                                                                                                                                     | Status | Tests |
| ----- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ | ----- |
| AD-38 | `exec`, `write_file` and `read_file_bytes` that succeed make no pod read request. A call that fails to start, or whose stream ends with no status, makes one. | open   |       |
