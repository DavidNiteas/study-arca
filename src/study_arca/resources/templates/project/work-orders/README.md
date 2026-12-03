# Workspace work orders（v0 存量）

> 新体系不再创建工单文件：任务由 `task-` session 承接（`goal/progress/conclusions` 段落 + network 依赖）。见 docs/15 §5。本节只服务尚未迁移的 v0 项目。

本目录保存属于当前工作区的本地工单。每个 `wo-*.json` 使用 `sa.work-order/1`，并显式记录唯一 `owner_workspace`。

```powershell
sa work new <project> --title "任务标题" --goal "目标"
sa work list <project>
```

其他工作区可以引用这些工单，但引用方必须保存不可变副本；工单正文仍以本工作区为权威。
