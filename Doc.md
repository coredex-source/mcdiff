# mcdiff CLI Documentation

This document is the full command reference for the `mcdiff` tool in this repository.

## 1. What mcdiff Does

`mcdiff` compares deobfuscated Minecraft versions and can:

- list eligible versions
- generate full source diffs
- generate human-readable changelogs from those diffs

Version policy used by default:

- Releases: `26.1+`
- Snapshots: snapshots released after `1.21.11`

Release IDs use the modern scheme (for example `26.1`, `26.1.2`), not `1.26.x`.

## 2. Requirements

- Python 3.11+
- Java 17+ for default Vineflower decompiler
- Git on PATH

If Java 17 is not available, use `--decompiler cfr`.

## 3. Install

```bash
pip install -e .
```

## 4. Top-Level Usage

```bash
mcdiff [-h] {eligible,diff,changelog} ...
```

Commands:

- `eligible`: list versions that match the eligibility policy
- `diff`: generate patch files between two versions
- `changelog`: generate readable changelog summaries between two versions

## 5. Command Reference

## 5.1 `mcdiff eligible`

### Synopsis

```bash
mcdiff eligible [-h] [--manifest-url MANIFEST_URL] [--release-floor RELEASE_FLOOR] [--snapshot-threshold SNAPSHOT_THRESHOLD] [--limit LIMIT] [--json]
```

### Parameters

| Option | Required | Default | Description |
|---|---|---|---|
| `--manifest-url` | No | `https://piston-meta.mojang.com/mc/game/version_manifest_v2.json` | Mojang manifest URL |
| `--release-floor` | No | `26.1` | Minimum release ID considered eligible |
| `--snapshot-threshold` | No | `1.21.11` | Include snapshots released after this version's release time |
| `--limit` | No | `100` | Show only newest N eligible entries |
| `--json` | No | `false` | Output JSON instead of table |

### Examples

```bash
mcdiff eligible
mcdiff eligible --limit 200
mcdiff eligible --json
```

## 5.2 `mcdiff diff`

### Synopsis

```bash
mcdiff diff -h
mcdiff diff --from-version FROM_VERSION --to-version TO_VERSION [options]
```

### Required Parameters

| Option | Description |
|---|---|
| `--from-version` | Base version ID (example: `26.1`, `26.1.2`, `26w14a`) |
| `--to-version` | Target version ID (example: `26.2`, `26.2-snapshot-2`) |

### Optional Parameters

| Option | Default | Description |
|---|---|---|
| `--artifact {client,server,both}` | `both` | Which artifact to diff |
| `--cache-dir` | `.mcdiff-cache` | Cache location for tools/artifacts/decompiled source/default outputs |
| `--output` | auto | Output patch path. Behavior depends on artifact mode (see below) |
| `--java-cmd` | `java` | Java executable |
| `--decompiler {vineflower,cfr}` | `vineflower` | Decompiler engine |
| `--decompiler-threads` | CPU count (minimum 1) | Thread count for Vineflower |
| `--decompiler-jar` | none | Use an existing decompiler jar instead of downloading |
| `--cfr-url` | CFR 0.152 maven URL | Download URL if `--decompiler cfr` and no jar path provided |
| `--vineflower-url` | Vineflower 1.11.2 maven URL | Download URL if `--decompiler vineflower` and no jar path provided |
| `--manifest-url` | official manifest URL | Mojang manifest URL |
| `--release-floor` | `26.1` | Eligibility floor for releases |
| `--snapshot-threshold` | `1.21.11` | Eligibility threshold for snapshots |
| `--allow-ineligible` | `false` | Skip eligibility enforcement |
| `--force` | `false` | Redownload jars and redecompile sources |
| `--no-progress` | `false` | Disable progress bars/spinners |
| `--no-binary-patches` | `false` | Remove binary payload blocks (`GIT binary patch`) from output patch |

### Output Path Rules (`--output`)

#### Single artifact (`client` or `server`)

- If `--output` is a file path: write exactly there.
- If `--output` is an existing directory: write default-named patch inside that directory.
- If omitted: write to `.mcdiff-cache/diffs/<from>_to_<to>_<artifact>.patch`.

#### Both artifacts (`--artifact both`)

- If `--output` ends with `.patch`: it is treated as a prefix and two files are created:
  - `<prefix>_client.patch`
  - `<prefix>_server.patch`
- Otherwise `--output` is treated as a directory and both default-named files are created there.
- If omitted: write both to `.mcdiff-cache/diffs/`.

### Binary Patch Suppression

When `--no-binary-patches` is enabled:

- huge binary payload sections are removed
- patch still records binary differences as concise lines like `Binary files ... differ`

### Examples

```bash
mcdiff diff --from-version 26.1 --to-version 26.2 --artifact both
mcdiff diff --from-version 26.1 --to-version 26.2-snapshot-2 --artifact client --decompiler-threads 16
mcdiff diff --from-version 26.1 --to-version 26.2-snapshot-2 --artifact client --no-binary-patches
mcdiff diff --from-version 26.1 --to-version 26.2 --artifact both --output reports/full.patch
```

## 5.3 `mcdiff changelog`

### Synopsis

```bash
mcdiff changelog -h
mcdiff changelog --from-version FROM_VERSION --to-version TO_VERSION [options]
```

### Required Parameters

| Option | Description |
|---|---|
| `--from-version` | Base version ID |
| `--to-version` | Target version ID |

### Optional Parameters

| Option | Default | Description |
|---|---|---|
| `--artifact {client,server,both}` | `both` | Which artifact(s) to analyze |
| `--cache-dir` | `.mcdiff-cache` | Cache and generated output location |
| `--output` | auto | Output changelog path (file or directory) |
| `--format {markdown,json}` | `markdown` | Output format |
| `--max-files` | `30` | Max changed files included per artifact |
| `--max-packages` | `12` | Max package hotspots per artifact |
| `--max-contexts-per-file` | `3` | Max stored hunk contexts per file |
| `--java-cmd` | `java` | Java executable |
| `--decompiler {vineflower,cfr}` | `vineflower` | Decompiler engine |
| `--decompiler-threads` | CPU count (minimum 1) | Thread count for Vineflower |
| `--decompiler-jar` | none | Existing decompiler jar path |
| `--cfr-url` | CFR 0.152 maven URL | CFR download URL when needed |
| `--vineflower-url` | Vineflower 1.11.2 maven URL | Vineflower download URL when needed |
| `--manifest-url` | official manifest URL | Mojang manifest URL |
| `--release-floor` | `26.1` | Eligibility floor for releases |
| `--snapshot-threshold` | `1.21.11` | Eligibility threshold for snapshots |
| `--allow-ineligible` | `false` | Skip eligibility enforcement |
| `--force` | `false` | Redownload jars and redecompile sources |
| `--no-progress` | `false` | Disable progress output |
| `--no-binary-patches` | `false` | Build changelog from diffs without binary payload blocks |

### Output Path Rules (`--output`)

- If `--output` is a directory: tool writes a default filename in that directory.
- If `--output` is a file path without extension: extension is auto-added based on `--format`.
- If `--output` has an extension: used as-is.
- If omitted: writes to `.mcdiff-cache/changelogs/` with default naming.

Default extension:

- `markdown` -> `.md`
- `json` -> `.json`

### Changelog Content

Markdown changelogs include:

- summary totals
- plain-English highlights
- counts by file status
- top packages
- top changed files

JSON changelogs include structured equivalents, including `plainEnglishHighlights`.

### Examples

```bash
mcdiff changelog --from-version 26.1 --to-version 26.2-snapshot-2 --artifact server
mcdiff changelog --from-version 26.1 --to-version 26.2 --artifact both --format json --output reports/changelog.json
mcdiff changelog --from-version 26.1 --to-version 26.2-snapshot-2 --artifact client --no-binary-patches
```

## 6. Cache/Output Structure

By default (`--cache-dir .mcdiff-cache`), generated data is organized like:

- `.mcdiff-cache/tools/` -> downloaded decompiler jars
- `.mcdiff-cache/artifacts/` -> downloaded jars + decompiled source trees
- `.mcdiff-cache/diffs/` -> generated patch files
- `.mcdiff-cache/changelogs/` -> generated changelog files

## 7. Typical Workflows

### A. Fast diff with minimal noise

```bash
mcdiff diff --from-version 26.1 --to-version 26.2-snapshot-2 --artifact client --decompiler vineflower --decompiler-threads 16 --no-binary-patches
```

### B. Human-readable changelog from the same pair

```bash
mcdiff changelog --from-version 26.1 --to-version 26.2-snapshot-2 --artifact client --no-binary-patches --output .mcdiff-cache/changelogs/client_human.md
```

### C. List eligible targets before selecting versions

```bash
mcdiff eligible --limit 50
```

## 8. Troubleshooting

- Error: Java too old for Vineflower
  - Use Java 17+ or switch to `--decompiler cfr`
- Error: version not found (example `1.26.1`)
  - Use the `26.x` ID format (`26.1`, `26.1.2`, etc.)
- Very large diff files
  - Use `--no-binary-patches`
  - Scope to one artifact with `--artifact client` or `--artifact server`
