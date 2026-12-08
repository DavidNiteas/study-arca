# 05 · blob 分发与 LFS

`__files__/objects/` 里是附件字节，**不进 git**：每个 commit 只带 `manifest.json`（sha 清单）。
所以在另一台机器上 `clone` 之后，文本齐全、**对象字节为空**。本篇讲三件事：字节怎么送
过去（三种传输模式）、怎么切、怎么核对。

## 1. 三种传输模式

模式写在项目 `__record__.json` 的 `blob_transport` 字段，三选一：

| 模式 | 对象在 git | 工作树对象 | 额外占用 | 适用面 |
|---|---|---|---|---|
| `local`（默认） | 不进（`.gitignore` 忽略对象区） | 唯一一份真实字节 | 无 | 不需要宿主传输；用 robocopy / rsync / S3 等带外拷贝 |
| `lfs-swap` | 进（LFS 指针） | 唯一一份真实字节 | `.git/lfs` 缓存再一份（双缓存） | 需要 GitHub 等支持 LFS 的宿主；零去重语义不变 |
| `lfs-dedup` | 进（LFS 指针） | 与 `.git/lfs` **共享字节** | 通常无（CoW 克隆） | macOS / Linux 且文件系统支持 CoW/reflink；想省一份空间 |

- 三种模式的**对象路径完全不变**：`<page>/__files__/objects/ab/cd/<sha256>`。LFS 只改变
  「对象怎么进 git 字节」，不改变布局。
- `local` 是默认，存量与新项目一致；两种 LFS 模式都必须**显式**切换。
- 记录的字段缺失 → 按 `local` 处理；字段值非法 → **fail-closed**（诊断报错，不猜）。
- 宿主必须支持 LFS（`git lfs` 已安装；远端能接 LFS）。无 LFS 的远端，push 指针会失败。
- 工具**从不读 `.git/lfs`**：对它的全部感知只来自工作树（指针文本 / `st_nlink` / 跟踪状态）。

## 2. 切换与迁移：`sa blob switch`

```powershell
sa blob switch <project> local
sa blob switch <project> lfs-swap
sa blob switch <project> lfs-dedup [--allow-unsupported]
```

一条命令改这些地方（都只改工作树与索引，**不自动 commit**）：

| 方向 | 改动 |
|---|---|
| `local → lfs-swap` / `local → lfs-dedup` | `.gitattributes` 增 `**/__files__/objects/** filter=lfs diff=lfs merge=lfs -text`；`.gitignore` 移除对象区忽略；`git add` 对象路径（生成 LFS 指针，回读校验确为指针）；`__record__.json` 写模式 |
| `lfs-* → local` | `git rm --cached` 对象路径（移出索引）；移除 `.gitattributes` 的 LFS 规则；`.gitignore` 恢复对象区忽略；写模式 |
| `lfs-swap → lfs-dedup` | 只改 `__record__.json`（落地形态相同） |

- **不自动 commit**：配置/记录会一并 staged；确认后自己 `git commit`（`sa` 从不提交）。
- **幂等**：已是目标模式 → `changed=false`，不写任何字节；往返 `local ⇄ lfs-swap` 后
  三个 dotfile 的字节与初始完全一致。
- **事务**：迁移前快照 dotfile、索引里的对象区/dotfile 条目与本机排除文件；任一步失败
  整体回滚（「迁移失败，已回滚到迁移前状态」），不会留下「record 已变但对象已按 LFS 入库」
  的半套状态。
- `git lfs dedup` **不是**切换的一部分：它是显式动作（见 §4）。
- git-lfs 首次把对象写进索引时，会把自己的转发 hook 装进 `core.hooksPath`（本项目是
  `.arca/hooks/`）；这些机器产物记在本机 `.git/info/exclude`，**不**进版本化的 `.gitignore`。

## 3. 平台前提（`lfs-dedup` 的重点）

`lfs-dedup` 依赖**写时复制（CoW / reflink）**字节共享，因此：

- **仅 macOS / Linux 生效**（APFS、btrfs、xfs 等支持 reflink 的文件系统）。
- **Windows 不支持**：`git lfs dedup` 在 Windows 上直接非 0 退出。`sa blob switch <project>
  lfs-dedup` 会**默认拒绝**并建议改用 `lfs-swap`。
- exFAT / FAT32 既无 CoW 也无硬链接 → 必然拒绝。
- 切换前会**实测机制**：在同卷临时仓库真跑一次 `git lfs dedup`（探测后清理干净），
  不按平台名或文件系统名猜。
- `--allow-unsupported` 只是**显式覆盖**：放行一个拿不到空间收益的 dedup 模式（典型用途：
  确有既有字节共享数据、只想让校验别再报 nlink 违约）。回执一定带 warning 说明
  「本平台 dedup 机制不可用、无空间收益」。
- `lfs-swap` 与平台无关，只要求 `git lfs` 可用。

## 4. 诊断与运维

### `sa blob status <project>`

按项目 manifest 统计四态（复用承载层 integrity，不重复实现字节探测）：

| 状态 | 含义 |
|---|---|
| `present` | 字节在位且 sha 与 manifest 一致 |
| `not_fetched` | 落点是未拉取的 LFS 指针（`git lfs pull` 可恢复，**不是损坏**） |
| `folded` | 字节已折叠（`folds.json` 的可信 `drop` 锚点） |
| `missing` | 字节缺失或与声明不符（`broken` 也归此态，`reason` 保留原判） |

- 只按**本项目**收敛：同 Space 其它项目的坏页/坏 manifest 不降级本项目（进 `space_errors`
  单列）；无法归属的 Space 级错误也只列出。
- 回执带 `mode` 与 `allow_hardlinks`。`lfs-*` 模式下指针 = `not_fetched`（可恢复）；
  `local` 模式下出现指针 = `degraded` / `state=error`（local 没有 LFS 可拉，提交后对象
  永久缺失）。
- 退出码：有 `missing` 或 `state=error` → `1`；仅 `not_fetched` → `0`（附 `git lfs pull` 提示）。
- `--json` 输出完整回执（含逐条明细与 `reference-only` 计数）。

### `sa verify <project>`

版本链侦查里的 objects 口径：

- **受跟踪的 LFS 指针允许**（`lfs-*` 模式），计入 `objects_tracked_pointers`；
- **真实字节被跟踪 → error**（`objects_tracked`）——对象字节永远不进 git；
- `local` 模式下**受跟踪指针也是 error**（没有 LFS 可拉）；
- `not_fetched` 只提示（`~ 对象未拉取`），不判 error；有未拉取时回执附 `git lfs pull` 提示。

### `sa blob dedup` / `sa blob prune`

| 命令 | 适用 | 做什么 |
|---|---|---|
| `sa blob dedup` | 仅 `lfs-dedup` | 在项目根执行 `git lfs dedup`（显式动作，不自动 commit）。`lfs-swap` 有意保持零去重，`local` 没有 LFS，二者直接拒绝。 |
| `sa blob prune` | 两种 LFS 模式 | 执行 `git lfs prune` 回收 `.git/lfs` 缓存；`local` 没有缓存可回收，拒绝。 |

两者都是「执行 LFS 自己的命令 + 回执」，不改变 `.gitignore` / 索引 / 记录。

## 5. `local` 模式的带外分发配方

`local` 下对象区是普通文件，任何拷贝工具都能搬。**只拷对象区**（其余文本由 git 负责）：

```powershell
# Windows：把源 Space 的 objects 子树镜像到目标 Space
robocopy .\src-arca\research .\dst-arca\research /E /XC /XN /XO `
  /IF __files__\objects /XD .git __cache__ __temp__
```

```bash
# macOS / Linux
rsync -a --include='*/' --include='__files__/objects/***' --exclude='*' \
  src-arca/research/ dst-arca/research/
```

```powershell
# 对象进对象存储（按 sha 分片天然免重名）
aws s3 sync .\src-arca\research s3://demo-bucket/research `
  --exclude "*" --include "*__files__/objects/*"
```

拷完**一定**跑校验（缺什么、哪个页缺都会列出）：

```powershell
sa blob status <project>
sa verify <project>
```

- `present` 全满 + `state=ok` 才算字节到位。
- 拷贝只按路径对齐，不重新计算地址：sha 不符会被 `blob status` 判 `missing`、被
  `sa verify` 报「对象字节与 manifest 不符」。
- 反向同理：从对象存储拉回来也是先落回同样的 `objects/ab/cd/<sha>` 位置，再校验。

## 6. 风险与运维

| 风险 | 说明与处置 |
|---|---|
| 指针误伤真实字节 | 指针判据是「首行严格为 `version https://git-lfs.github.com/spec/v1`，且 1024 字节内出现 `oid sha256:<64 hex>`」。真实字节恰好长这样会被判 `not_fetched`；概率极低，可用 `git lfs pull --force` 或按 sha 重新写回纠正。 |
| 半套提交 | 只提交指针、索引里却缺对象区 LFS 属性时，`git lfs pull` 会静默无效（rc 0 无输出）。pre-commit hook 会拒绝这类提交（缺规则 / 真实字节被跟踪），不会让它进历史。 |
| 双写（`lfs-dedup`） | 工作树对象与缓存共享字节。CoW 下写入自动分叉；硬链接形态下，产物保存普遍 temp+rename 断链，只有**无锁原位写**才会同时改缓存与共享者。真发生时 `sa verify` 按 sha 检出：先 `git lfs pull --force` 重拉真实字节，再重跑 `git lfs dedup` 重建共享。 |
| `git lfs prune` | 回收 `.git/lfs` 缓存：`lfs-swap` 下工作树是独立副本、不受影响；`lfs-dedup` 下 CoW 形态工作树同样独立，硬链接形态会解除缓存链接（工作树仍持有数据），下次拉取重建。 |
| 宿主依赖 | 没有 LFS 服务的远端无法接指针。`local` 不依赖宿主，代价是自己搬字节。 |

**边界**：工具不做自建 blob 协议、不做 `git lfs migrate`（历史重写）、不引入跨项目全局缓存；
也不替你 `git commit`、不自动 `git lfs dedup`。
