# Minecraft Full Diff Tool

`mcdiff` generates full code diffs between Minecraft versions that are deobfuscated by default.

(Yes the tool is generated mostly by AI)

This tool is configured for your requested version policy:

- Releases: include `26.1+` (strict `26.x` scheme)
- Snapshots: include snapshots released after `1.21.11`

Version ID examples:

- Release: `26.1`, `26.1.1`, `26.1.2`, `26.2`
- Snapshot: `26w14a`, `26.2-snapshot-2`

## What It Does

- Fetches Mojang's official version manifest.
- Validates that selected versions are eligible under your rules.
- Downloads `client` and/or `server` jars for each version.
- Decompiles jars with Vineflower (default) or CFR.
- Generates a full patch using `git diff --no-index`.

## Requirements

- Python 3.11+
- Java 17+ for default Vineflower decompiler (or use `--decompiler cfr` on older Java)
- Git (`git` on PATH)

## Install

From this repository root:

```bash
pip install -e .
```

## Usage

List eligible versions:

```bash
mcdiff eligible --limit 100
```

Generate full diffs for both artifacts:

```bash
mcdiff diff --from-version 26.1 --to-version 26.2 --artifact both
```

Use Vineflower with explicit thread count for faster extraction:

```bash
mcdiff diff --from-version 26.1 --to-version 26.2 --artifact both --decompiler vineflower --decompiler-threads 12
```

Generate only client diff and write to a specific file:

```bash
mcdiff diff --from-version 26.1.1 --to-version 26.1.2 --artifact client --output diffs/client.patch
```

Generate diff without binary patch payload blocks:

```bash
mcdiff diff --from-version 26.1 --to-version 26.2-snapshot-2 --artifact client --no-binary-patches
```

By default, output patches are written to `.mcdiff-cache/diffs/`.

Generate changelog markdown for a server update:

```bash
mcdiff changelog --from-version 26.1 --to-version 26.2-snapshot-2 --artifact server
```

Markdown changelogs now include a plain-English highlights section that explains what changed in simple terms.

Generate changelog JSON for both artifacts:

```bash
mcdiff changelog --from-version 26.1 --to-version 26.2 --artifact both --format json --output reports/changelog.json
```

By default, changelogs are written to `.mcdiff-cache/changelogs/`.

## Performance And Progress

- Default engine is `vineflower`, which supports multithreaded decompilation.
- You can switch to `cfr` with `--decompiler cfr`.
- Progress bars and spinners are enabled by default for downloads and extraction stages.
- Disable progress output with `--no-progress`.
- Remove huge binary payload sections from patch output with `--no-binary-patches`.

## Changelog Contents

Changelog output includes:

- Total changed files and added/removed line counts
- Added, removed, modified, and renamed file counts
- Top changed package areas
- Most changed files by churn
- Notable hunk contexts extracted from diffs
