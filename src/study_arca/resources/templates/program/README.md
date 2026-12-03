# Program template（v0 存量）

> 新体系请用 arca / Space / Project：`sa arca init` → `sa space create` → `sa project new`。本模板只服务尚未迁移的 v0 项目。

Program 是只引用子节点的 Git superproject，不保存工作区事实。直接子节点使用 Git submodule 挂载到 `nodes/<node-id>/`；版本由 program 提交中的 gitlink 固定。Program 应位于用户选择的产品目录之外；产品仓不包含默认数据根。

v0 存量操作（部分入口已被弃用）：

```powershell
python -m study_arca program status <program>
python -m study_arca program check <program>
```

`program init` / `program attach` / `program clone` / `program bundle` 等入口已退役（调用即报错并给替代说明）；新分发走三 wheel + skill 发布链。

初始化后的 `bin/program.ps1` / `bin/program.sh` 是薄启动壳；脚本优先使用 `SA_HOME`，否则向上寻找 Study Arca 的源码入口。
