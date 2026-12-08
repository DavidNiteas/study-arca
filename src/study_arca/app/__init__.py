"""app-session 库：启动契约、代码信任摘要、引用读取、运行态与执行。

A2a 只做**库**（不做 `sa app` CLI、不做 build/publish——那属 A2b / A3）：

- :mod:`study_arca.app.contract`：`__src__/app.json`（`sa.app/1`）读取与校验；
- :mod:`study_arca.app.trust`：`__src__` 工作树摘要 + `__cache__/<app_id>/trust.json`；
- :mod:`study_arca.app.blobs`：本地对象字节 + 被引用的外部 blob（ref，缺失容忍）。

A2b 增加运行态与执行（build / publish 仍属 A3）：

- :mod:`study_arca.app.runtime`：`runtime.json`（`sa.app-runtime/1`）读写与 pid 存活探测；
- :mod:`study_arca.app.runner`：SDK 环境注入、前台运行、后台派生、终止（**唯一** subprocess 出口）；
- :mod:`study_arca.app.launcher`：`launch.cmd` / `launch.sh`（正文一行 `sa app run <session>`）。
"""

from __future__ import annotations

from .blobs import (
    REASON_OBJECT_MISSING,
    REASON_PROJECT_NOT_FOUND,
    REASON_REF_INCOMPLETE,
    REASON_SHA_MISMATCH,
    local_object_bytes,
    read_ref_bytes,
)
from .contract import (
    APP_CONTRACT_NAME,
    APP_ID_RE,
    APP_SCHEMA,
    AppContract,
    AppContractError,
    ArtifactSpec,
    BuildSpec,
    CAPABILITIES,
    EntrySpec,
    RESERVED_PUBLISH_AS,
    SRC_DIR,
    WRITE_SCOPE_CACHE_ONLY,
    load_contract,
    validate_contract,
)
from .launcher import AppLauncherError, write_launcher
from .runner import AppRunError, run_foreground, spawn_background, terminate
from .runtime import (
    RUNTIME_NAME,
    RUNTIME_SCHEMA,
    RuntimeRecord,
    instance_state,
    read_runtime,
    write_runtime,
)
from .trust import (
    TRUST_NAME,
    TRUST_SCHEMA,
    blob_sha,
    confirm,
    is_trusted,
    read_trust,
    src_digest,
    trust_path,
    write_trust,
)

__all__ = [
    "APP_CONTRACT_NAME",
    "APP_ID_RE",
    "APP_SCHEMA",
    "AppContract",
    "AppContractError",
    "AppLauncherError",
    "AppRunError",
    "ArtifactSpec",
    "BuildSpec",
    "CAPABILITIES",
    "EntrySpec",
    "REASON_OBJECT_MISSING",
    "REASON_PROJECT_NOT_FOUND",
    "REASON_REF_INCOMPLETE",
    "REASON_SHA_MISMATCH",
    "RESERVED_PUBLISH_AS",
    "RUNTIME_NAME",
    "RUNTIME_SCHEMA",
    "RuntimeRecord",
    "SRC_DIR",
    "TRUST_NAME",
    "TRUST_SCHEMA",
    "WRITE_SCOPE_CACHE_ONLY",
    "blob_sha",
    "confirm",
    "instance_state",
    "is_trusted",
    "load_contract",
    "local_object_bytes",
    "read_ref_bytes",
    "read_runtime",
    "read_trust",
    "run_foreground",
    "spawn_background",
    "src_digest",
    "terminate",
    "trust_path",
    "validate_contract",
    "write_launcher",
    "write_runtime",
    "write_trust",
]
