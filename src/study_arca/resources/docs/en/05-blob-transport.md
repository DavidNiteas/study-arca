# 05 · Blob transport and LFS

Bytes under `__files__/objects/` are **not committed to git**: every commit carries only
`manifest.json` (the sha list). After a `clone` the text is complete and the **object bytes are
absent**. This chapter covers three things: how to move the bytes (three transport modes), how to
switch, and how to verify.

## 1. Three transport modes

The mode lives in the project's `__record__.json` under `blob_transport`; pick one of three:

| Mode | Objects in git | Working-tree objects | Extra space | Fits when |
|---|---|---|---|---|
| `local` (default) | no (object area is gitignored) | one real copy | none | no host-side transfer needed; copy out of band with robocopy / rsync / S3 |
| `lfs-swap` | yes (LFS pointers) | one real copy | a second copy in `.git/lfs` (double cache) | a host that supports LFS (GitHub etc.); zero-dedup semantics unchanged |
| `lfs-dedup` | yes (LFS pointers) | **shares bytes** with `.git/lfs` | usually none (CoW clone) | macOS / Linux with a CoW/reflink filesystem; one copy less |

- The **object path is identical in all three modes**: `<page>/__files__/objects/ab/cd/<sha256>`.
  LFS changes only how object bytes enter git, never the layout.
- `local` is the default for both existing and new projects; both LFS modes must be enabled
  **explicitly**.
- A missing record field means `local`; an invalid value **fails closed** (diagnostics report it,
  nothing is guessed).
- The host must support LFS (`git lfs` installed; the remote accepts LFS). Pushing pointers to a
  remote without LFS fails.
- The tool **never reads `.git/lfs`**: everything it knows comes from the working tree (pointer
  text / `st_nlink` / tracked state).

## 2. Switching and migration: `sa blob switch`

```powershell
sa blob switch <project> local
sa blob switch <project> lfs-swap
sa blob switch <project> lfs-dedup [--allow-unsupported]
```

One command touches the following (working tree and index only, **never auto-commits**):

| Direction | Changes |
|---|---|
| `local → lfs-swap` / `local → lfs-dedup` | `.gitattributes` gains `**/__files__/objects/** filter=lfs diff=lfs merge=lfs -text`; `.gitignore` drops the object-area ignore rule; `git add` on object paths (generates LFS pointers, read back to confirm they are pointers); `__record__.json` records the mode |
| `lfs-* → local` | `git rm --cached` on object paths (out of the index); the LFS rule is removed from `.gitattributes`; `.gitignore` restores the object-area ignore rule; mode recorded |
| `lfs-swap → lfs-dedup` | record only (on-disk shape is identical) |

- **No auto-commit**: config/record are staged together; run `git commit` yourself (`sa` never
  commits).
- **Idempotent**: already in the target mode → `changed=false`, nothing is written; a full
  `local ⇄ lfs-swap` round trip leaves all three dotfiles byte-identical to the start.
- **Transactional**: before migrating it snapshots the dotfiles, the index entries for object
  paths/dotfiles and the local exclude file; any failure rolls everything back
  ("migration failed, rolled back to the pre-migration state"). It never leaves a half state
  such as "record says LFS but objects went in as real bytes".
- `git lfs dedup` is **not** part of switching: it is an explicit action (see §4).
- The first time git-lfs stages an object it installs its forwarding hooks into
  `core.hooksPath` (`.arca/hooks/` here); those machine artifacts are recorded in the local
  `.git/info/exclude`, **not** in the versioned `.gitignore`.

## 3. Platform prerequisites (`lfs-dedup`)

`lfs-dedup` relies on **copy-on-write (reflink)** byte sharing, therefore:

- It works on **macOS / Linux only** (APFS, btrfs, xfs and other reflink-capable filesystems).
- **Windows is not supported**: `git lfs dedup` exits non-zero on Windows. `sa blob switch
  <project> lfs-dedup` **refuses by default** and points you to `lfs-swap`.
- exFAT / FAT32 have neither CoW nor hardlinks → always refused.
- The mechanism is **probed for real** before switching: `git lfs dedup` runs once in a temporary
  repository on the same volume (and is cleaned up), instead of guessing from a platform or
  filesystem name.
- `--allow-unsupported` is an explicit override only: it lets a dedup mode through even though it
  brings **no space benefit** (the typical case is existing shared bytes where you just want the
  checks to stop flagging nlink violations). The receipt always carries a warning saying the
  dedup mechanism is unavailable on this platform and there is no space benefit.
- `lfs-swap` is platform-independent and only needs `git lfs`.

## 4. Diagnostics and operations

### `sa blob status <project>`

Counts four states per project manifest (reusing the carrier layer's integrity judgement; byte
probing is not reimplemented):

| State | Meaning |
|---|---|
| `present` | bytes on disk and sha matches the manifest |
| `not_fetched` | the slot holds an unfetched LFS pointer (`git lfs pull` recovers it; **not corruption**) |
| `folded` | bytes folded away (a trusted `drop` anchor in `folds.json`) |
| `missing` | bytes missing or not matching (includes `broken`; `reason` keeps the original verdict) |

- Converges on **this project** only: broken pages or manifests in other projects of the same
  Space never degrade this project (they are listed under `space_errors`); Space-level errors that
  cannot be attributed are merely listed.
- The receipt carries `mode` and `allow_hardlinks`. Under `lfs-*` a pointer is `not_fetched`
  (recoverable); under `local` a pointer is `degraded` / `state=error` (there is no LFS to pull
  from, so the object is permanently missing after commit).
- Exit code: `missing` or `state=error` → `1`; only `not_fetched` → `0` (with a `git lfs pull` hint).
- `--json` prints the full receipt (per-entry details plus the `reference-only` count).

### `sa verify <project>`

The objects rule inside version-chain inspection:

- **Tracked LFS pointers are allowed** (in `lfs-*` modes) and counted in
  `objects_tracked_pointers`;
- **Tracked real bytes are an error** (`objects_tracked`) — object bytes never enter git;
- Under `local`, **tracked pointers are also an error** (there is no LFS to pull from);
- `not_fetched` is a hint only (`~ object not fetched`), never an error; when something is not
  fetched the receipt adds a `git lfs pull` hint.

### `sa blob dedup` / `sa blob prune`

| Command | Applies to | What it does |
|---|---|---|
| `sa blob dedup` | `lfs-dedup` only | Runs `git lfs dedup` in the project root (explicit action, no auto-commit). `lfs-swap` deliberately stays zero-dedup and `local` has no LFS, so both are refused. |
| `sa blob prune` | both LFS modes | Runs `git lfs prune` to reclaim the `.git/lfs` cache; `local` has no cache, so it is refused. |

Both just "run the LFS command and report"; they never change `.gitignore`, the index or the
record.

## 5. Out-of-band distribution for `local`

Under `local` the object area is ordinary files, so any copy tool works. **Copy the object area
only** (git handles all text):

```powershell
# Windows: mirror the objects subtree from source Space to target Space
robocopy .\src-arca\research .\dst-arca\research /E /XC /XN /XO `
  /IF __files__\objects /XD .git __cache__ __temp__
```

```bash
# macOS / Linux
rsync -a --include='*/' --include='__files__/objects/***' --exclude='*' \
  src-arca/research/ dst-arca/research/
```

```powershell
# Objects to object storage (sha sharding means no name collisions)
aws s3 sync .\src-arca\research s3://demo-bucket/research `
  --exclude "*" --include "*__files__/objects/*"
```

Always verify after copying (it lists what is missing and on which page):

```powershell
sa blob status <project>
sa verify <project>
```

- Only `present` for everything plus `state=ok` counts as "bytes arrived".
- Copying aligns by path only and never recomputes addresses: sha mismatches show up as `missing`
  in `blob status` and as "object bytes do not match the manifest" in `sa verify`.
- The reverse works the same way: pull from object storage back into the same
  `objects/ab/cd/<sha>` slots, then verify.

## 6. Risks and operations

| Risk | Explanation and handling |
|---|---|
| Pointer false positives | The pointer test is "first line is exactly `version https://git-lfs.github.com/spec/v1` and `oid sha256:<64 hex>` appears within 1024 bytes". Real bytes that happen to look like that would be read as `not_fetched`; the chance is tiny, and `git lfs pull --force` or a sha-driven rewrite corrects it. |
| Half commits | Committing pointers while the index lacks the object-area LFS attributes makes `git lfs pull` silently ineffective (rc 0, no output). The pre-commit hook rejects such commits (missing rule / tracked real bytes), so they never reach history. |
| Double writes (`lfs-dedup`) | Working-tree objects share bytes with the cache. CoW forks on write automatically; in the hardlink form, artifacts are normally saved via temp+rename, which breaks the link, and only an **unlocked in-place write** can hit the cache and the sharer at once. If it happens, `sa verify` detects it by sha: run `git lfs pull --force` to re-fetch real bytes, then `git lfs dedup` again to rebuild sharing. |
| `git lfs prune` | Reclaims the `.git/lfs` cache: under `lfs-swap` the working tree is an independent copy and is unaffected; under `lfs-dedup` the CoW form is equally independent, while the hardlink form loses the cache link (the working tree still holds the data) and re-fetches later. |
| Host dependency | A remote without an LFS service cannot accept pointers. `local` does not depend on the host; you move bytes yourself. |

**Boundaries**: the tool builds no blob protocol of its own, does no `git lfs migrate` (history
rewrite) and keeps no cross-project global cache; it also never commits for you and never runs
`git lfs dedup` automatically.
