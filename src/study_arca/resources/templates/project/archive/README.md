# archive · 历史开发归档（存量）

本目录是旧格式项目的开发历史冷归档，新体系不再生成。

- `reports/<report-id>/pre-vX.Y-development.zip`：压缩恢复包，默认不进入 Git。
- `reports/<report-id>/pre-vX.Y-development.manifest.json`：文件清单、源 SHA-256、归档 SHA-256。
- `reports/<report-id>/pre-history-rewrite-vX.Y.bundle`：Git 历史重写前的完整仓库恢复包。
- 当前正式发布始终以 `publish/` 为准，本目录不作为当前研究事实来源。

`sa report archive` / `sa report archive --verify` 已删除（无等价命令）。新体系的版本 = 项目 git 的 commit；报告交付物进 Page 对象区，不再使用 `__files__/archive/vN.json` 或 `sa session archive`。Git 历史重写仍是独立的显式维护动作。
