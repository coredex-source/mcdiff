from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

from .changelog import build_artifact_changelog_from_patch, generate_changelog
from .decompiler import (
    DEFAULT_CFR_URL,
    DEFAULT_DECOMPILER,
    DEFAULT_VINEFLOWER_URL,
    VINEFLOWER_MIN_JAVA,
    ensure_decompiler_jar,
    ensure_java_available,
)
from .diff_engine import (
    build_default_patch_path,
    generate_full_diff,
    prepare_decompiled_sources,
)
from .manifest import (
    DEFAULT_MANIFEST_URL,
    DEFAULT_RELEASE_FLOOR,
    DEFAULT_SNAPSHOT_THRESHOLD_RELEASE,
    VersionEntry,
    fetch_manifest,
    filter_eligible_versions,
    find_version_entry,
)
from .progress import CountProgressBar


def _format_entry(entry: VersionEntry) -> str:
    timestamp = entry.release_time.isoformat()
    return f"{entry.id:16}  {entry.type:9}  {timestamp}"


def _resolve_output_paths(
    output_arg: str | None,
    cache_dir: Path,
    from_version: str,
    to_version: str,
    artifacts: list[str],
) -> dict[str, Path]:
    if len(artifacts) == 1:
        artifact = artifacts[0]
        if output_arg:
            resolved = Path(output_arg)
            if resolved.exists() and resolved.is_dir():
                return {
                    artifact: resolved
                    / build_default_patch_path(
                        Path("."), from_version, to_version, artifact
                    ).name
                }
            return {artifact: resolved}

        return {
            artifact: build_default_patch_path(cache_dir, from_version, to_version, artifact)
        }

    # Both artifacts selected.
    if output_arg:
        output_path = Path(output_arg)
        if output_path.suffix.lower() == ".patch":
            stem = output_path.with_suffix("")
            return {
                "client": Path(f"{stem}_client.patch"),
                "server": Path(f"{stem}_server.patch"),
            }

        return {
            "client": output_path
            / build_default_patch_path(Path("."), from_version, to_version, "client").name,
            "server": output_path
            / build_default_patch_path(Path("."), from_version, to_version, "server").name,
        }

    return {
        artifact: build_default_patch_path(cache_dir, from_version, to_version, artifact)
        for artifact in artifacts
    }


_SAFE_SEGMENT_PATTERN = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_segment(value: str) -> str:
    return _SAFE_SEGMENT_PATTERN.sub("_", value)


def _resolve_changelog_output_path(
    output_arg: str | None,
    cache_dir: Path,
    from_version: str,
    to_version: str,
    artifact_label: str,
    output_format: str,
) -> Path:
    extension = ".json" if output_format == "json" else ".md"
    if output_arg:
        resolved = Path(output_arg)
        if resolved.exists() and resolved.is_dir():
            filename = (
                f"{_safe_segment(from_version)}_to_{_safe_segment(to_version)}"
                f"_{artifact_label}{extension}"
            )
            return resolved / filename

        if not resolved.suffix:
            return resolved.with_suffix(extension)

        return resolved

    filename = (
        f"{_safe_segment(from_version)}_to_{_safe_segment(to_version)}"
        f"_{artifact_label}{extension}"
    )
    return cache_dir / "changelogs" / filename


def cmd_eligible(args: argparse.Namespace) -> int:
    entries = fetch_manifest(args.manifest_url)
    eligible = filter_eligible_versions(
        entries,
        release_floor=args.release_floor,
        snapshot_threshold_release=args.snapshot_threshold,
    )

    if args.limit is not None and args.limit > 0:
        eligible = eligible[-args.limit :]

    if args.json:
        serializable = [
            {
                "id": entry.id,
                "type": entry.type,
                "releaseTime": entry.release_time.isoformat(),
                "url": entry.url,
            }
            for entry in eligible
        ]
        print(json.dumps(serializable, indent=2))
        return 0

    print("id               type       releaseTime")
    print("-" * 64)
    for entry in eligible:
        print(_format_entry(entry))
    print(f"\nEligible versions: {len(eligible)}")
    return 0


def _get_required_entry(entries: list[VersionEntry], version_id: str) -> VersionEntry:
    entry = find_version_entry(entries, version_id)
    if entry is None:
        candidate = version_id.strip()
        if candidate.startswith("1.26"):
            suggestion = candidate[2:]
            if find_version_entry(entries, suggestion) is not None:
                raise RuntimeError(
                    f"Version '{version_id}' was not found in the Mojang manifest. "
                    f"Did you mean '{suggestion}'? Minecraft now uses 26.x release IDs."
                )

        raise RuntimeError(f"Version '{version_id}' was not found in the Mojang manifest")
    return entry


def _ensure_version_eligibility(
    entries: list[VersionEntry],
    *,
    from_version: str,
    to_version: str,
    release_floor: str,
    snapshot_threshold: str,
    allow_ineligible: bool,
) -> None:
    if allow_ineligible:
        return

    eligible_ids = {
        item.id
        for item in filter_eligible_versions(
            entries,
            release_floor=release_floor,
            snapshot_threshold_release=snapshot_threshold,
        )
    }
    for candidate in (from_version, to_version):
        if candidate not in eligible_ids:
            raise RuntimeError(
                f"Version '{candidate}' is not eligible under current rules. "
                "Use --allow-ineligible to bypass checks."
            )


def cmd_diff(args: argparse.Namespace) -> int:
    if args.decompiler_threads < 1:
        raise RuntimeError("--decompiler-threads must be at least 1")

    manifest_entries = fetch_manifest(args.manifest_url)
    from_entry = _get_required_entry(manifest_entries, args.from_version)
    to_entry = _get_required_entry(manifest_entries, args.to_version)

    _ensure_version_eligibility(
        manifest_entries,
        from_version=args.from_version,
        to_version=args.to_version,
        release_floor=args.release_floor,
        snapshot_threshold=args.snapshot_threshold,
        allow_ineligible=args.allow_ineligible,
    )

    artifacts = ["client", "server"] if args.artifact == "both" else [args.artifact]

    cache_dir = Path(args.cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)

    min_java = VINEFLOWER_MIN_JAVA if args.decompiler == "vineflower" else None
    ensure_java_available(args.java_cmd, min_major=min_java)

    decompiler_jar = ensure_decompiler_jar(
        cache_dir=cache_dir,
        decompiler=args.decompiler,
        decompiler_jar=Path(args.decompiler_jar) if args.decompiler_jar else None,
        cfr_url=args.cfr_url,
        vineflower_url=args.vineflower_url,
        show_progress=not args.no_progress,
    )

    outputs = _resolve_output_paths(
        output_arg=args.output,
        cache_dir=cache_dir,
        from_version=args.from_version,
        to_version=args.to_version,
        artifacts=artifacts,
    )

    total_steps = len(artifacts) * 3
    progress = CountProgressBar(
        "Overall progress",
        total_steps,
        enabled=not args.no_progress,
    )

    try:
        for artifact in artifacts:
            print(f"Preparing {artifact} sources for {args.from_version} ...")
            base_src = prepare_decompiled_sources(
                entry=from_entry,
                artifact=artifact,
                cache_dir=cache_dir,
                decompiler=args.decompiler,
                decompiler_jar=decompiler_jar,
                decompiler_threads=args.decompiler_threads,
                java_cmd=args.java_cmd,
                force=args.force,
                show_progress=not args.no_progress,
            )
            progress.advance()

            print(f"Preparing {artifact} sources for {args.to_version} ...")
            head_src = prepare_decompiled_sources(
                entry=to_entry,
                artifact=artifact,
                cache_dir=cache_dir,
                decompiler=args.decompiler,
                decompiler_jar=decompiler_jar,
                decompiler_threads=args.decompiler_threads,
                java_cmd=args.java_cmd,
                force=args.force,
                show_progress=not args.no_progress,
            )
            progress.advance()

            result = generate_full_diff(
                base_dir=base_src,
                head_dir=head_src,
                output_patch=outputs[artifact],
                artifact=artifact,
                include_binary_patches=not args.no_binary_patches,
            )
            progress.advance()
            print(
                f"[{artifact}] patch written to {result.output_patch} "
                f"(changed files: {result.changed_files})"
            )
    finally:
        progress.close()

    return 0


def cmd_changelog(_args: argparse.Namespace) -> int:
    args = _args
    if args.decompiler_threads < 1:
        raise RuntimeError("--decompiler-threads must be at least 1")

    manifest_entries = fetch_manifest(args.manifest_url)
    from_entry = _get_required_entry(manifest_entries, args.from_version)
    to_entry = _get_required_entry(manifest_entries, args.to_version)

    _ensure_version_eligibility(
        manifest_entries,
        from_version=args.from_version,
        to_version=args.to_version,
        release_floor=args.release_floor,
        snapshot_threshold=args.snapshot_threshold,
        allow_ineligible=args.allow_ineligible,
    )

    artifacts = ["client", "server"] if args.artifact == "both" else [args.artifact]

    cache_dir = Path(args.cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)

    min_java = VINEFLOWER_MIN_JAVA if args.decompiler == "vineflower" else None
    ensure_java_available(args.java_cmd, min_major=min_java)

    decompiler_jar = ensure_decompiler_jar(
        cache_dir=cache_dir,
        decompiler=args.decompiler,
        decompiler_jar=Path(args.decompiler_jar) if args.decompiler_jar else None,
        cfr_url=args.cfr_url,
        vineflower_url=args.vineflower_url,
        show_progress=not args.no_progress,
    )

    reports = []
    total_steps = len(artifacts) * 4 + 1
    progress = CountProgressBar(
        "Overall progress",
        total_steps,
        enabled=not args.no_progress,
    )

    try:
        for artifact in artifacts:
            print(f"Preparing {artifact} sources for {args.from_version} ...")
            base_src = prepare_decompiled_sources(
                entry=from_entry,
                artifact=artifact,
                cache_dir=cache_dir,
                decompiler=args.decompiler,
                decompiler_jar=decompiler_jar,
                decompiler_threads=args.decompiler_threads,
                java_cmd=args.java_cmd,
                force=args.force,
                show_progress=not args.no_progress,
            )
            progress.advance()

            print(f"Preparing {artifact} sources for {args.to_version} ...")
            head_src = prepare_decompiled_sources(
                entry=to_entry,
                artifact=artifact,
                cache_dir=cache_dir,
                decompiler=args.decompiler,
                decompiler_jar=decompiler_jar,
                decompiler_threads=args.decompiler_threads,
                java_cmd=args.java_cmd,
                force=args.force,
                show_progress=not args.no_progress,
            )
            progress.advance()

            patch_path = build_default_patch_path(
                cache_dir=cache_dir,
                from_version=args.from_version,
                to_version=args.to_version,
                artifact=artifact,
            )
            result = generate_full_diff(
                base_dir=base_src,
                head_dir=head_src,
                output_patch=patch_path,
                artifact=artifact,
                include_binary_patches=not args.no_binary_patches,
            )
            progress.advance()

            report = build_artifact_changelog_from_patch(
                patch_path=result.output_patch,
                artifact=artifact,
                max_files=args.max_files,
                max_contexts_per_file=args.max_contexts_per_file,
                max_packages=args.max_packages,
            )
            reports.append(report)
            progress.advance()

            print(
                f"[{artifact}] analyzed patch {result.output_patch} "
                f"(changed files: {result.changed_files})"
            )

        output_path = _resolve_changelog_output_path(
            output_arg=args.output,
            cache_dir=cache_dir,
            from_version=args.from_version,
            to_version=args.to_version,
            artifact_label=args.artifact,
            output_format=args.format,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)

        changelog_text = generate_changelog(
            from_version=args.from_version,
            to_version=args.to_version,
            artifact_reports=reports,
            output_format=args.format,
        )
        output_path.write_text(changelog_text, encoding="utf-8")
        progress.advance()
    finally:
        progress.close()

    total_changed = sum(report.changed_files for report in reports)
    print(
        f"Changelog written to {output_path} "
        f"(artifacts: {len(reports)}, changed files: {total_changed})"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcdiff",
        description=(
            "Generate full code diffs for deobfuscated Minecraft versions "
            "(releases 26.1+ and snapshots after 1.21.11 by default)."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    eligible_parser = subparsers.add_parser(
        "eligible",
        help="List versions eligible under configured release and snapshot rules",
    )
    eligible_parser.add_argument(
        "--manifest-url",
        default=DEFAULT_MANIFEST_URL,
        help="Mojang version manifest URL",
    )
    eligible_parser.add_argument(
        "--release-floor",
        default=DEFAULT_RELEASE_FLOOR,
        help="Minimum release floor (default: 26.1)",
    )
    eligible_parser.add_argument(
        "--snapshot-threshold",
        default=DEFAULT_SNAPSHOT_THRESHOLD_RELEASE,
        help="Include snapshots released after this version's release time",
    )
    eligible_parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Show only the newest N entries (default: 100)",
    )
    eligible_parser.add_argument(
        "--json",
        action="store_true",
        help="Print eligible versions as JSON",
    )
    eligible_parser.set_defaults(func=cmd_eligible)

    diff_parser = subparsers.add_parser(
        "diff",
        help="Generate full code patch between two versions",
    )
    diff_parser.add_argument(
        "--from-version",
        required=True,
        help="Base version ID (for example: 26.1, 26.1.2, 26w14a)",
    )
    diff_parser.add_argument(
        "--to-version",
        required=True,
        help="Target version ID (for example: 26.2, 26.2-snapshot-2)",
    )
    diff_parser.add_argument(
        "--artifact",
        choices=["client", "server", "both"],
        default="both",
        help="Which artifact to diff",
    )
    diff_parser.add_argument(
        "--cache-dir",
        default=".mcdiff-cache",
        help="Directory for jars, decompiled output, and default patches",
    )
    diff_parser.add_argument(
        "--output",
        default=None,
        help=(
            "Patch output path. For single artifact: file path. For both: directory "
            "or a .patch prefix"
        ),
    )
    diff_parser.add_argument(
        "--java-cmd",
        default="java",
        help="Java executable to use for decompilation",
    )
    diff_parser.add_argument(
        "--decompiler",
        choices=["vineflower", "cfr"],
        default=DEFAULT_DECOMPILER,
        help="Decompiler engine to use (default: vineflower)",
    )
    diff_parser.add_argument(
        "--decompiler-threads",
        type=int,
        default=max(1, os.cpu_count() or 4),
        help="Thread count for vineflower decompilation (default: CPU count)",
    )
    diff_parser.add_argument(
        "--decompiler-jar",
        default=None,
        help="Path to an existing decompiler jar (optional)",
    )
    diff_parser.add_argument(
        "--cfr-url",
        default=DEFAULT_CFR_URL,
        help="CFR download URL used when --decompiler cfr and no jar path is supplied",
    )
    diff_parser.add_argument(
        "--vineflower-url",
        default=DEFAULT_VINEFLOWER_URL,
        help=(
            "Vineflower download URL used when --decompiler vineflower and no jar path "
            "is supplied"
        ),
    )
    diff_parser.add_argument(
        "--manifest-url",
        default=DEFAULT_MANIFEST_URL,
        help="Mojang version manifest URL",
    )
    diff_parser.add_argument(
        "--release-floor",
        default=DEFAULT_RELEASE_FLOOR,
        help="Minimum eligible release floor (default: 26.1)",
    )
    diff_parser.add_argument(
        "--snapshot-threshold",
        default=DEFAULT_SNAPSHOT_THRESHOLD_RELEASE,
        help="Include snapshots released after this version's release time",
    )
    diff_parser.add_argument(
        "--allow-ineligible",
        action="store_true",
        help="Bypass eligibility checks",
    )
    diff_parser.add_argument(
        "--force",
        action="store_true",
        help="Redownload and redecompile artifacts",
    )
    diff_parser.add_argument(
        "--no-progress",
        action="store_true",
        help="Disable progress bars and spinners",
    )
    diff_parser.add_argument(
        "--no-binary-patches",
        action="store_true",
        help="Do not include binary patch payloads (removes GIT binary patch blocks)",
    )
    diff_parser.set_defaults(func=cmd_diff)

    changelog_parser = subparsers.add_parser(
        "changelog",
        help="Generate changelog summary between two versions",
    )
    changelog_parser.add_argument(
        "--from-version",
        required=True,
        help="Base version ID (for example: 26.1, 26.1.2, 26w14a)",
    )
    changelog_parser.add_argument(
        "--to-version",
        required=True,
        help="Target version ID (for example: 26.2, 26.2-snapshot-2)",
    )
    changelog_parser.add_argument(
        "--artifact",
        choices=["client", "server", "both"],
        default="both",
        help="Which artifact(s) to analyze",
    )
    changelog_parser.add_argument(
        "--cache-dir",
        default=".mcdiff-cache",
        help="Directory for jars, decompiled output, and generated files",
    )
    changelog_parser.add_argument(
        "--output",
        default=None,
        help="Output changelog file path (or directory)",
    )
    changelog_parser.add_argument(
        "--format",
        choices=["markdown", "json"],
        default="markdown",
        help="Changelog output format",
    )
    changelog_parser.add_argument(
        "--max-files",
        type=int,
        default=30,
        help="Maximum number of changed files to include per artifact",
    )
    changelog_parser.add_argument(
        "--max-packages",
        type=int,
        default=12,
        help="Maximum number of package hotspots to include per artifact",
    )
    changelog_parser.add_argument(
        "--max-contexts-per-file",
        type=int,
        default=3,
        help="Maximum number of hunk contexts to keep per file",
    )
    changelog_parser.add_argument(
        "--java-cmd",
        default="java",
        help="Java executable to use for decompilation",
    )
    changelog_parser.add_argument(
        "--decompiler",
        choices=["vineflower", "cfr"],
        default=DEFAULT_DECOMPILER,
        help="Decompiler engine to use (default: vineflower)",
    )
    changelog_parser.add_argument(
        "--decompiler-threads",
        type=int,
        default=max(1, os.cpu_count() or 4),
        help="Thread count for vineflower decompilation (default: CPU count)",
    )
    changelog_parser.add_argument(
        "--decompiler-jar",
        default=None,
        help="Path to an existing decompiler jar (optional)",
    )
    changelog_parser.add_argument(
        "--cfr-url",
        default=DEFAULT_CFR_URL,
        help="CFR download URL used when --decompiler cfr and no jar path is supplied",
    )
    changelog_parser.add_argument(
        "--vineflower-url",
        default=DEFAULT_VINEFLOWER_URL,
        help=(
            "Vineflower download URL used when --decompiler vineflower and no jar path "
            "is supplied"
        ),
    )
    changelog_parser.add_argument(
        "--manifest-url",
        default=DEFAULT_MANIFEST_URL,
        help="Mojang version manifest URL",
    )
    changelog_parser.add_argument(
        "--release-floor",
        default=DEFAULT_RELEASE_FLOOR,
        help="Minimum eligible release floor (default: 26.1)",
    )
    changelog_parser.add_argument(
        "--snapshot-threshold",
        default=DEFAULT_SNAPSHOT_THRESHOLD_RELEASE,
        help="Include snapshots released after this version's release time",
    )
    changelog_parser.add_argument(
        "--allow-ineligible",
        action="store_true",
        help="Bypass eligibility checks",
    )
    changelog_parser.add_argument(
        "--force",
        action="store_true",
        help="Redownload and redecompile artifacts",
    )
    changelog_parser.add_argument(
        "--no-progress",
        action="store_true",
        help="Disable progress bars and spinners",
    )
    changelog_parser.add_argument(
        "--no-binary-patches",
        action="store_true",
        help="Do not include binary patch payloads while preparing changelog source diffs",
    )
    changelog_parser.set_defaults(func=cmd_changelog)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except RuntimeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
