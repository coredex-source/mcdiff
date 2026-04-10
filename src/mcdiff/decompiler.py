from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .progress import ByteProgressBar, Spinner

DEFAULT_DECOMPILER = "vineflower"
SUPPORTED_DECOMPILERS = {"vineflower", "cfr"}

DEFAULT_CFR_VERSION = "0.152"
DEFAULT_CFR_URL = (
    "https://repo1.maven.org/maven2/org/benf/cfr/"
    f"{DEFAULT_CFR_VERSION}/cfr-{DEFAULT_CFR_VERSION}.jar"
)

DEFAULT_VINEFLOWER_VERSION = "1.11.2"
DEFAULT_VINEFLOWER_URL = (
    "https://repo1.maven.org/maven2/org/vineflower/vineflower/"
    f"{DEFAULT_VINEFLOWER_VERSION}/vineflower-{DEFAULT_VINEFLOWER_VERSION}.jar"
)

VINEFLOWER_MIN_JAVA = 17


def _parse_java_major(version_string: str) -> int | None:
    match = re.search(r'"(?P<version>[^\"]+)"', version_string)
    if not match:
        return None

    raw = match.group("version")
    first = raw.split("-")[0]
    pieces = first.split(".")
    if not pieces:
        return None

    if pieces[0] == "1" and len(pieces) > 1:
        if pieces[1].isdigit():
            return int(pieces[1])
        return None

    if pieces[0].isdigit():
        return int(pieces[0])
    return None


def ensure_java_available(java_cmd: str = "java", min_major: int | None = None) -> int | None:
    try:
        completed = subprocess.run(
            [java_cmd, "-version"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as error:
        raise RuntimeError(
            "Java is required but was not found on PATH. "
            "Install Java or set --java-cmd."
        ) from error

    if completed.returncode != 0:
        message = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(f"Java check failed with exit code {completed.returncode}: {message}")

    version_output = completed.stderr.strip() or completed.stdout.strip()
    major_version = _parse_java_major(version_output)

    if min_major is not None and major_version is not None and major_version < min_major:
        raise RuntimeError(
            f"Java {min_major}+ is required, but found Java {major_version}. "
            f"Either upgrade Java or use --decompiler cfr."
        )

    return major_version


def _download_binary(
    url: str,
    destination: Path,
    timeout_seconds: int = 120,
    *,
    show_progress: bool = True,
    label: str | None = None,
) -> None:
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


def ensure_decompiler_jar(
    cache_dir: Path,
    decompiler: str,
    decompiler_jar: Path | None = None,
    cfr_url: str = DEFAULT_CFR_URL,
    vineflower_url: str = DEFAULT_VINEFLOWER_URL,
    show_progress: bool = True,
) -> Path:
    if decompiler not in SUPPORTED_DECOMPILERS:
        allowed = ", ".join(sorted(SUPPORTED_DECOMPILERS))
        raise RuntimeError(f"Unsupported decompiler '{decompiler}'. Supported values: {allowed}")

    if decompiler_jar is not None:
        if not decompiler_jar.exists():
            raise RuntimeError(f"Decompiler jar not found at {decompiler_jar}")
        return decompiler_jar

    tools_dir = cache_dir / "tools"
    if decompiler == "cfr":
        resolved = tools_dir / f"cfr-{DEFAULT_CFR_VERSION}.jar"
        source_url = cfr_url
    else:
        resolved = tools_dir / f"vineflower-{DEFAULT_VINEFLOWER_VERSION}.jar"
        source_url = vineflower_url

    if not resolved.exists():
        _download_binary(
            source_url,
            resolved,
            show_progress=show_progress,
            label=f"Downloading {decompiler} decompiler",
        )

    return resolved


def _build_decompiler_command(
    *,
    java_cmd: str,
    decompiler: str,
    decompiler_jar: Path,
    input_jar: Path,
    output_dir: Path,
    decompiler_threads: int,
) -> list[str]:
    if decompiler == "cfr":
        return [
            java_cmd,
            "-jar",
            str(decompiler_jar),
            str(input_jar),
            "--outputdir",
            str(output_dir),
            "--silent",
            "true",
            "--caseinsensitivefs",
            "true",
        ]

    if decompiler == "vineflower":
        return [
            java_cmd,
            "-jar",
            str(decompiler_jar),
            "--folder",
            "--log-level=error",
            f"--thread-count={max(1, decompiler_threads)}",
            str(input_jar),
            str(output_dir),
        ]

    allowed = ", ".join(sorted(SUPPORTED_DECOMPILERS))
    raise RuntimeError(f"Unsupported decompiler '{decompiler}'. Supported values: {allowed}")


def decompile_jar(
    input_jar: Path,
    output_dir: Path,
    decompiler_jar: Path,
    decompiler: str = DEFAULT_DECOMPILER,
    java_cmd: str = "java",
    force: bool = False,
    decompiler_threads: int = 4,
    show_progress: bool = True,
) -> None:
    if output_dir.exists() and any(output_dir.rglob("*.java")) and not force:
        return

    if output_dir.exists() and force:
        shutil.rmtree(output_dir)

    output_dir.mkdir(parents=True, exist_ok=True)

    command = _build_decompiler_command(
        java_cmd=java_cmd,
        decompiler=decompiler,
        decompiler_jar=decompiler_jar,
        input_jar=input_jar,
        output_dir=output_dir,
        decompiler_threads=decompiler_threads,
    )

    spinner_label = f"Decompiling {input_jar.name} ({decompiler})"
    with Spinner(spinner_label, enabled=show_progress):
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
        )

    if completed.returncode != 0:
        message = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(f"Decompiler failed for {input_jar}: {message}")
