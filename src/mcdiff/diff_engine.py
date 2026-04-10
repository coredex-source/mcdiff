from __future__ import annotations

import difflib
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .decompiler import decompile_jar
from .manifest import VersionEntry, fetch_json
from .progress import ByteProgressBar


@dataclass(frozen=True)
class DiffResult:
    artifact: str
    output_patch: Path
    changed_files: int


def _safe_segment(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)


def _download_file(
    url: str,
    destination: Path,
    timeout_seconds: int = 240,
    *,
    show_progress: bool = True,
    label: str | None = None,
) -> None:
    if destination.exists():
        return

    destination.parent.mkdir(parents=True, exist_ok=True)
    request = Request(
        url,
        headers={"User-Agent": "mcdiff-tool/0.1 (+https://github.com/)"},
    )
    try:
        with urlopen(request, timeout=timeout_seconds) as response, destination.open("wb") as target:
            content_length = response.headers.get("Content-Length")
            total_bytes = int(content_length) if content_length and content_length.isdigit() else None

            progress = ByteProgressBar(
                label=label or f"Downloading {destination.name}",
                total_bytes=total_bytes,
                enabled=show_progress,
            )
            try:
                while True:
                    chunk = response.read(1024 * 512)
                    if not chunk:
                        break
                    target.write(chunk)
                    progress.advance(len(chunk))
            finally:
                progress.close()
    except HTTPError as error:
        raise RuntimeError(f"HTTP error {error.code} downloading {url}") from error
    except URLError as error:
        raise RuntimeError(f"Network error downloading {url}: {error.reason}") from error


def prepare_decompiled_sources(
    entry: VersionEntry,
    artifact: str,
    cache_dir: Path,
    decompiler: str,
    decompiler_jar: Path,
    decompiler_threads: int,
    java_cmd: str,
    force: bool,
    show_progress: bool = True,
) -> Path:
    if artifact not in {"client", "server"}:
        raise ValueError(f"Unsupported artifact: {artifact}")

    version_meta = fetch_json(entry.url)
    artifact_meta = version_meta.get("downloads", {}).get(artifact)
    if not artifact_meta:
        raise RuntimeError(f"Version {entry.id} does not expose a '{artifact}' download")

    artifact_root = cache_dir / "artifacts" / _safe_segment(entry.id) / artifact
    jar_path = artifact_root / f"{artifact}.jar"
    source_path = artifact_root / "src"

    if force and jar_path.exists():
        jar_path.unlink()

    _download_file(
        artifact_meta["url"],
        jar_path,
        show_progress=show_progress,
        label=f"Downloading {entry.id} {artifact}.jar",
    )
    decompile_jar(
        input_jar=jar_path,
        output_dir=source_path,
        decompiler_jar=decompiler_jar,
        decompiler=decompiler,
        java_cmd=java_cmd,
        force=force,
        decompiler_threads=decompiler_threads,
        show_progress=show_progress,
    )
    return source_path


def _count_changed_files(diff_text: str) -> int:
    return sum(1 for line in diff_text.splitlines() if line.startswith("diff --git "))


def _write_diff(
    base_dir: Path,
    head_dir: Path,
    output_patch: Path,
    include_binary_patches: bool = True,
) -> DiffResult:
    output_patch.parent.mkdir(parents=True, exist_ok=True)
    command = ["git", "diff", "--no-index"]
    if include_binary_patches:
        command.append("--binary")

    command.extend(
        [
            "--full-index",
            "--find-renames",
            "--",
            str(base_dir),
            str(head_dir),
        ]
    )
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return _write_diff_fallback(
            base_dir,
            head_dir,
            output_patch,
            include_binary_patches=include_binary_patches,
        )

    if completed.returncode not in {0, 1}:
        message = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(f"git diff failed: {message}")

    diff_text = completed.stdout
    output_patch.write_text(diff_text, encoding="utf-8")
    return DiffResult(
        artifact="",
        output_patch=output_patch,
        changed_files=_count_changed_files(diff_text),
    )


def _collect_files(directory: Path) -> set[Path]:
    return {
        path.relative_to(directory)
        for path in directory.rglob("*")
        if path.is_file()
    }


def _read_text_lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    return path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)


def _is_binary_file(path: Path) -> bool:
    if not path.exists() or not path.is_file():
        return False

    sample = path.read_bytes()[:8192]
    return b"\x00" in sample


def _write_binary_change_stub(relative_path: Path) -> list[str]:
    left = f"a/{relative_path.as_posix()}"
    right = f"b/{relative_path.as_posix()}"
    return [
        f"diff --git {left} {right}",
        f"Binary files {left} and {right} differ",
        "",
    ]


def _write_diff_fallback(
    base_dir: Path,
    head_dir: Path,
    output_patch: Path,
    include_binary_patches: bool = True,
) -> DiffResult:
    base_files = _collect_files(base_dir)
    head_files = _collect_files(head_dir)
    all_files = sorted(base_files | head_files)

    chunks: list[str] = []
    changed_files = 0

    for relative_path in all_files:
        base_path = base_dir / relative_path
        head_path = head_dir / relative_path

        if not include_binary_patches and (
            _is_binary_file(base_path) or _is_binary_file(head_path)
        ):
            base_bytes = base_path.read_bytes() if base_path.exists() else b""
            head_bytes = head_path.read_bytes() if head_path.exists() else b""
            if base_bytes == head_bytes:
                continue

            changed_files += 1
            chunks.extend(_write_binary_change_stub(relative_path))
            continue

        base_lines = _read_text_lines(base_path)
        head_lines = _read_text_lines(head_path)
        if base_lines == head_lines:
            continue

        changed_files += 1
        chunk = difflib.unified_diff(
            base_lines,
            head_lines,
            fromfile=f"a/{relative_path.as_posix()}",
            tofile=f"b/{relative_path.as_posix()}",
            lineterm="",
        )
        chunks.extend(list(chunk))
        chunks.append("\n")

    output_patch.parent.mkdir(parents=True, exist_ok=True)
    output_patch.write_text("\n".join(chunks), encoding="utf-8")
    return DiffResult(artifact="", output_patch=output_patch, changed_files=changed_files)


def generate_full_diff(
    base_dir: Path,
    head_dir: Path,
    output_patch: Path,
    artifact: str,
    include_binary_patches: bool = True,
) -> DiffResult:
    result = _write_diff(
        base_dir,
        head_dir,
        output_patch,
        include_binary_patches=include_binary_patches,
    )
    return DiffResult(
        artifact=artifact,
        output_patch=result.output_patch,
        changed_files=result.changed_files,
    )


def build_default_patch_path(
    cache_dir: Path,
    from_version: str,
    to_version: str,
    artifact: str,
) -> Path:
    pair = f"{_safe_segment(from_version)}_to_{_safe_segment(to_version)}"
    return cache_dir / "diffs" / f"{pair}_{artifact}.patch"
