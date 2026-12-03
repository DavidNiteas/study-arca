# archive · 历史开发归档（v0 存量）

本目录是 v0 项目的开发历史冷归档，新体系不再生成。

- `reports/<report-id>/pre-vX.Y-development.zip`：压缩恢复包，默认不进入 Git。
- `reports/<report-id>/pre-vX.Y-development.manifest.json`：文件清单、源 SHA-256、归档 SHA-256。
- `reports/<report-id>/pre-history-rewrite-vX.Y.bundle`：Git 历史重写前的完整仓库恢复包。
- 当前正式发布始终以 `publish/` 为准，本目录不作为当前研究事实来源。

`sa report archive` / `sa report archive --verify` 已退役（调用即报错）。新体系的版本闭合点使用**快照 + 归档切片**（`sa session archive`、`files/archive/vN.json`），清理使用快照链、`aw gc` 与导出；Git 历史重写仍是独立的显式维护动作。
