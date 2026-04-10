from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path


_JAVA_KEYWORDS = {
    "if",
    "for",
    "while",
    "switch",
    "catch",
    "return",
    "new",
    "throw",
    "throws",
    "case",
    "default",
    "try",
    "synchronized",
    "else",
    "do",
    "class",
    "interface",
    "enum",
    "record",
    "super",
    "this",
}


_METADATA_LABELS = {
    "version.json": "version metadata",
    "versions.list": "bundled version index",
    "classpath-joined": "bundled classpath list",
}


@dataclass(frozen=True)
class FileChange:
    path: str
    status: str
    additions: int
    deletions: int
    old_path: str | None = None
    contexts: list[str] = field(default_factory=list)

    @property
    def churn(self) -> int:
        return self.additions + self.deletions


@dataclass(frozen=True)
class ArtifactChangelog:
    artifact: str
    changed_files: int
    added_files: int
    removed_files: int
    modified_files: int
    renamed_files: int
    additions: int
    deletions: int
    top_packages: list[tuple[str, int]]
    top_files: list[FileChange]


def _short_path(path: str, *, keep_parts: int = 4) -> str:
    normalized = path.replace("\\", "/")
    parts = [part for part in normalized.split("/") if part]
    if len(parts) <= keep_parts:
        return "/".join(parts)
    return "/".join(parts[-keep_parts:])


def _friendly_package_name(package_name: str) -> str:
    if package_name == "(root)":
        return "root files"
    if package_name.startswith("META-INF"):
        return "packaging and runtime metadata"
    if package_name.startswith("net/minecraft"):
        return "Minecraft game code"
    return package_name


def _extract_symbol_hints(contexts: list[str], max_symbols: int = 4) -> list[str]:
    symbols: list[str] = []
    seen: set[str] = set()

    class_pattern = re.compile(r"\b(?:class|interface|enum|record)\s+([A-Za-z_][A-Za-z0-9_]*)")
    method_pattern = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")

    for context in contexts:
        for match in class_pattern.findall(context):
            if match not in seen:
                seen.add(match)
                symbols.append(match)
                if len(symbols) >= max_symbols:
                    return symbols

        for match in method_pattern.findall(context):
            lowered = match.lower()
            if lowered in _JAVA_KEYWORDS or match in seen:
                continue
            seen.add(match)
            symbols.append(match)
            if len(symbols) >= max_symbols:
                return symbols

    return symbols


def _file_type_label(path: str) -> str:
    suffix = Path(path).suffix.lower()
    if suffix == ".java":
        return "Java source"
    if suffix == ".json":
        return "JSON config"
    if suffix in {".txt", ".list"}:
        return "text metadata"
    if suffix:
        return f"{suffix} file"
    return "file"


def _describe_file_change(change: FileChange) -> str:
    file_name = Path(change.path).name
    short_path = _short_path(change.path)
    delta = f"(+{change.additions}/-{change.deletions})"

    if change.status == "added":
        return f"Added {_file_type_label(change.path).lower()} {short_path} {delta}."

    if change.status == "removed":
        return f"Removed {_file_type_label(change.path).lower()} {short_path} {delta}."

    if change.status == "renamed":
        if change.old_path:
            old_short = _short_path(change.old_path)
            return f"Renamed or moved {old_short} to {short_path}."
        return f"Renamed or moved {short_path}."

    metadata_label = _METADATA_LABELS.get(file_name)
    if metadata_label:
        return f"Updated {metadata_label} in {short_path} {delta}."

    if file_name.endswith(".jar"):
        return f"Updated bundled jar reference {short_path} {delta}."

    symbols = _extract_symbol_hints(change.contexts)
    if symbols:
        readable = ", ".join(symbols[:3])
        return f"Updated {short_path} {delta}, touching logic around {readable}."

    if Path(change.path).suffix.lower() == ".java":
        return f"Updated Java logic in {short_path} {delta}."

    return f"Updated {_file_type_label(change.path).lower()} {short_path} {delta}."


def build_plain_english_highlights(
    report: ArtifactChangelog,
    *,
    max_highlights: int = 8,
) -> list[str]:
    highlights: list[str] = []

    top_package_names = [package for package, _ in report.top_packages[:3]]
    if top_package_names:
        friendly_packages: list[str] = []
        seen_packages: set[str] = set()
        for name in top_package_names:
            friendly = _friendly_package_name(name)
            if friendly in seen_packages:
                continue
            seen_packages.add(friendly)
            friendly_packages.append(friendly)

        package_text = ", ".join(friendly_packages)
        highlights.append(
            f"Most activity was in {package_text}."
        )

    java_files = sum(1 for change in report.top_files if change.path.endswith(".java"))
    metadata_files = sum(
        1
        for change in report.top_files
        if Path(change.path).name in _METADATA_LABELS or change.path.startswith("META-INF/")
    )

    if java_files == 0 and metadata_files > 0:
        highlights.append(
            "This update is mostly packaging/version metadata changes rather than gameplay code edits."
        )
    elif java_files > 0:
        highlights.append(
            f"Java source updates appear in at least {java_files} high-impact files."
        )

    for change in report.top_files:
        if len(highlights) >= max_highlights:
            break
        highlights.append(_describe_file_change(change))

    return highlights[:max_highlights]


def _strip_diff_prefix(value: str) -> str:
    cleaned = value.strip().strip('"').replace("\\", "/")
    if cleaned.startswith("a/") or cleaned.startswith("b/"):
        cleaned = cleaned[2:]

    src_marker = "/src/"
    src_index = cleaned.find(src_marker)
    if src_index >= 0:
        cleaned = cleaned[src_index + len(src_marker) :]

    return cleaned


def _parse_diff_header_paths(line: str) -> tuple[str, str]:
    body = line.removeprefix("diff --git ").strip()
    if not body:
        return "", ""

    quoted_match = re.match(r'^"(?P<old>.+?)"\s+"(?P<new>.+?)"$', body)
    if quoted_match:
        return quoted_match.group("old"), quoted_match.group("new")

    parts = body.split(maxsplit=1)
    if len(parts) == 2:
        second_parts = parts[1].split(maxsplit=1)
        if second_parts:
            return parts[0], second_parts[0]

    plain = body.split()
    if len(plain) >= 2:
        return plain[0], plain[1]

    return body, body


def _extract_hunk_context(line: str) -> str:
    match = re.match(r"^@@[^@]*@@\s?(.*)$", line)
    if not match:
        return ""
    return match.group(1).strip()


def _package_key(path: str) -> str:
    normalized = path.replace("\\", "/")
    parts = [part for part in normalized.split("/") if part]
    if len(parts) <= 1:
        return "(root)"
    package_parts = parts[:-1]
    return "/".join(package_parts[:4])


def parse_patch_to_file_changes(
    patch_text: str,
    *,
    max_contexts_per_file: int = 3,
) -> list[FileChange]:
    changes: list[FileChange] = []

    current: dict[str, object] | None = None

    def flush_current() -> None:
        nonlocal current
        if not current:
            return

        status = str(current["status"])
        old_path = _strip_diff_prefix(str(current["old_path"]))
        new_path = _strip_diff_prefix(str(current["new_path"]))
        rename_from = str(current["rename_from"]).strip() if current["rename_from"] else ""
        rename_to = str(current["rename_to"]).strip() if current["rename_to"] else ""

        if status == "removed":
            final_path = old_path
        elif status == "renamed" and rename_to:
            final_path = _strip_diff_prefix(rename_to)
        else:
            final_path = new_path or old_path

        prior_path: str | None = None
        if status == "renamed":
            if rename_from:
                prior_path = _strip_diff_prefix(rename_from)
            elif old_path and old_path != final_path:
                prior_path = old_path

        change = FileChange(
            path=final_path,
            status=status,
            additions=int(current["additions"]),
            deletions=int(current["deletions"]),
            old_path=prior_path,
            contexts=list(current["contexts"]),
        )
        changes.append(change)
        current = None

    for line in patch_text.splitlines():
        if line.startswith("diff --git "):
            flush_current()
            old_path, new_path = _parse_diff_header_paths(line)
            current = {
                "old_path": old_path,
                "new_path": new_path,
                "rename_from": "",
                "rename_to": "",
                "status": "modified",
                "additions": 0,
                "deletions": 0,
                "contexts": [],
            }
            continue

        if current is None:
            continue

        if line.startswith("new file mode "):
            current["status"] = "added"
            continue

        if line.startswith("deleted file mode "):
            current["status"] = "removed"
            continue

        if line.startswith("rename from "):
            current["status"] = "renamed"
            current["rename_from"] = line.removeprefix("rename from ")
            continue

        if line.startswith("rename to "):
            current["status"] = "renamed"
            current["rename_to"] = line.removeprefix("rename to ")
            continue

        if line.startswith("@@"):
            context = _extract_hunk_context(line)
            contexts = current["contexts"]
            if (
                context
                and isinstance(contexts, list)
                and context not in contexts
                and len(contexts) < max_contexts_per_file
            ):
                contexts.append(context)
            continue

        if line.startswith("+++") or line.startswith("---"):
            continue

        if line.startswith("+"):
            current["additions"] = int(current["additions"]) + 1
            continue

        if line.startswith("-"):
            current["deletions"] = int(current["deletions"]) + 1

    flush_current()
    return changes


def build_artifact_changelog(
    artifact: str,
    patch_text: str,
    *,
    max_files: int = 30,
    max_contexts_per_file: int = 3,
    max_packages: int = 12,
) -> ArtifactChangelog:
    changes = parse_patch_to_file_changes(
        patch_text,
        max_contexts_per_file=max_contexts_per_file,
    )

    status_counts = Counter(change.status for change in changes)
    package_counts: Counter[str] = Counter(_package_key(change.path) for change in changes)
    top_packages = package_counts.most_common(max_packages)

    ordered_files = sorted(
        changes,
        key=lambda item: (-item.churn, -item.additions, -item.deletions, item.path),
    )
    top_files = ordered_files[: max(1, max_files)]

    return ArtifactChangelog(
        artifact=artifact,
        changed_files=len(changes),
        added_files=status_counts.get("added", 0),
        removed_files=status_counts.get("removed", 0),
        modified_files=status_counts.get("modified", 0),
        renamed_files=status_counts.get("renamed", 0),
        additions=sum(change.additions for change in changes),
        deletions=sum(change.deletions for change in changes),
        top_packages=top_packages,
        top_files=top_files,
    )


def build_artifact_changelog_from_patch(
    patch_path: Path,
    artifact: str,
    *,
    max_files: int = 30,
    max_contexts_per_file: int = 3,
    max_packages: int = 12,
) -> ArtifactChangelog:
    patch_text = patch_path.read_text(encoding="utf-8", errors="replace")
    return build_artifact_changelog(
        artifact=artifact,
        patch_text=patch_text,
        max_files=max_files,
        max_contexts_per_file=max_contexts_per_file,
        max_packages=max_packages,
    )


def _escape_markdown_cell(value: str) -> str:
    return value.replace("|", "\\|")


def render_markdown_changelog(
    from_version: str,
    to_version: str,
    artifact_reports: list[ArtifactChangelog],
) -> str:
    now = datetime.now(timezone.utc).isoformat()

    total_changed = sum(report.changed_files for report in artifact_reports)
    total_additions = sum(report.additions for report in artifact_reports)
    total_deletions = sum(report.deletions for report in artifact_reports)

    lines: list[str] = []
    lines.append("# Minecraft Code Changelog")
    lines.append("")
    lines.append(f"From version: {from_version}")
    lines.append(f"To version: {to_version}")
    lines.append(f"Generated at: {now}")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append(f"- Artifacts analyzed: {len(artifact_reports)}")
    lines.append(f"- Changed files: {total_changed}")
    lines.append(f"- Added lines: {total_additions}")
    lines.append(f"- Removed lines: {total_deletions}")

    for report in artifact_reports:
        lines.append("")
        lines.append(f"## Artifact: {report.artifact}")

        plain_highlights = build_plain_english_highlights(report)
        if plain_highlights:
            lines.append("")
            lines.append("### Plain-English Highlights")
            lines.append("")
            for item in plain_highlights:
                lines.append(f"- {item}")

        lines.append("")
        lines.append("| Metric | Value |")
        lines.append("|---|---:|")
        lines.append(f"| Changed files | {report.changed_files} |")
        lines.append(f"| Added files | {report.added_files} |")
        lines.append(f"| Removed files | {report.removed_files} |")
        lines.append(f"| Modified files | {report.modified_files} |")
        lines.append(f"| Renamed files | {report.renamed_files} |")
        lines.append(f"| Added lines | {report.additions} |")
        lines.append(f"| Removed lines | {report.deletions} |")

        if report.top_packages:
            lines.append("")
            lines.append("### Top Packages")
            lines.append("")
            lines.append("| Package | Changed files |")
            lines.append("|---|---:|")
            for package_name, count in report.top_packages:
                lines.append(f"| {_escape_markdown_cell(package_name)} | {count} |")

        if report.top_files:
            lines.append("")
            lines.append("### Most Changed Files")
            lines.append("")
            lines.append("| File | Status | + | - |")
            lines.append("|---|---|---:|---:|")
            for change in report.top_files:
                path = change.path
                if change.status == "renamed" and change.old_path:
                    path = f"{change.old_path} -> {change.path}"

                lines.append(
                    "| "
                    f"{_escape_markdown_cell(path)}"
                    " | "
                    f"{change.status}"
                    " | "
                    f"{change.additions}"
                    " | "
                    f"{change.deletions}"
                    " |"
                )

        notable_contexts: list[tuple[str, str]] = []
        for change in report.top_files:
            for context in change.contexts:
                if len(notable_contexts) >= 20:
                    break
                notable_contexts.append((change.path, context))
            if len(notable_contexts) >= 20:
                break

        if notable_contexts:
            lines.append("")
            lines.append("### Notable Change Contexts")
            lines.append("")
            for path, context in notable_contexts:
                lines.append(f"- {path}: {context}")

    lines.append("")
    return "\n".join(lines)


def render_json_changelog(
    from_version: str,
    to_version: str,
    artifact_reports: list[ArtifactChangelog],
) -> str:
    generated_at = datetime.now(timezone.utc).isoformat()
    payload = {
        "fromVersion": from_version,
        "toVersion": to_version,
        "generatedAt": generated_at,
        "summary": {
            "artifacts": len(artifact_reports),
            "changedFiles": sum(report.changed_files for report in artifact_reports),
            "addedLines": sum(report.additions for report in artifact_reports),
            "removedLines": sum(report.deletions for report in artifact_reports),
        },
        "artifacts": [
            {
                "artifact": report.artifact,
                "plainEnglishHighlights": build_plain_english_highlights(report),
                "changedFiles": report.changed_files,
                "addedFiles": report.added_files,
                "removedFiles": report.removed_files,
                "modifiedFiles": report.modified_files,
                "renamedFiles": report.renamed_files,
                "addedLines": report.additions,
                "removedLines": report.deletions,
                "topPackages": [
                    {"package": package, "changedFiles": count}
                    for package, count in report.top_packages
                ],
                "topFiles": [asdict(change) for change in report.top_files],
            }
            for report in artifact_reports
        ],
    }
    return json.dumps(payload, indent=2)


def generate_changelog(
    from_version: str,
    to_version: str,
    artifact_reports: list[ArtifactChangelog],
    *,
    output_format: str = "markdown",
) -> str:
    if output_format == "markdown":
        return render_markdown_changelog(from_version, to_version, artifact_reports)

    if output_format == "json":
        return render_json_changelog(from_version, to_version, artifact_reports)

    raise ValueError(f"Unsupported changelog format: {output_format}")
