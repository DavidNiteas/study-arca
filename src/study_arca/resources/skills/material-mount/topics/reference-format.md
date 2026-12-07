# 引用格式（materials 段）

`{#materials}` 段落回答「这个 session 用了哪些材料、为什么相关」。推荐一行一材料：

```markdown
## 材料 {#materials}

- `demo-conflicts.json`（FileId `file_01M8…`；sha256 `9040dda6…`）｜源 analysis/findings/conflicts.json｜矛盾与口径登记
- `demoengine-storyline-snapshot.json`（sha256 `d3f1…`）｜源 synthesis/snapshots/storyline-aligned-v1/｜基线凭证
- 其余大批来源原文：量大且需按内容分组 → 见材料库组件「来源材料库」
```

## 推荐细则

- **三种引用坐标，按可得性选**：
  1. `sha256`（最稳）：内容寻址，改名不影响；network `refs.kind=file` 只认这个；
  2. `FileId`（受管身份）：同一次落盘内稳定，跨库/跨工具传递时参考；
  3. 文件名（人读）：必须与 `__files__/` 里的真实 basename 一致。
- **「为何相关」不能省**：一行只写文件名等于没写；至少一句「这份材料支撑哪条结论/哪个段落」。
- **不复制正文**：段落里放定位与摘要，不贴大段原文（正文进 File；摘录放组件 `__index__.md`）。
- **大数量不下清单**：超过约 30 份时，段落只写「见组件 + 分区方式 + 检索入口」，
  逐份说明放组件 `__index__.md`。
- **外部只读来源**（如迁移前的旧工作区）写明「只读来源」路径：材料是引用的字节，
  不是复制过来就变成自己的。
- **模型/数据产物**（`document.json`、`model.json`、`snapshot.json`）同样按材料处理：
  它们是重建产物的输入，不是「正文的一部分」。
