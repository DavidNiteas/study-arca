"""app-session 库：启动契约、代码信任摘要、引用读取。

A2a 只做**库**（不做 `sa app` CLI、不做 build/publish——那属 A2b / A3）：

- :mod:`study_arca.app.contract`：`__src__/app.json`（`sa.app/1`）读取与校验；
- :mod:`study_arca.app.trust`：`__src__` 工作树摘要 + `__cache__/<app_id>/trust.json`；
- :mod:`study_arca.app.blobs`：本地对象字节 + 被引用的外部 blob（ref，缺失容忍）。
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
    "ArtifactSpec",
    "BuildSpec",
    "CAPABILITIES",
    "EntrySpec",
    "REASON_OBJECT_MISSING",
    "REASON_PROJECT_NOT_FOUND",
    "REASON_REF_INCOMPLETE",
    "REASON_SHA_MISMATCH",
    "RESERVED_PUBLISH_AS",
    "SRC_DIR",
    "TRUST_NAME",
    "TRUST_SCHEMA",
    "WRITE_SCOPE_CACHE_ONLY",
    "blob_sha",
    "confirm",
    "is_trusted",
    "load_contract",
    "local_object_bytes",
    "read_ref_bytes",
    "read_trust",
    "src_digest",
    "trust_path",
    "validate_contract",
    "write_trust",
]
