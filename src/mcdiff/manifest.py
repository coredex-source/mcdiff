from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DEFAULT_MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
DEFAULT_RELEASE_FLOOR = "26.1"
DEFAULT_SNAPSHOT_THRESHOLD_RELEASE = "1.21.11"


@dataclass(frozen=True)
class VersionEntry:
    id: str
    type: str
    url: str
    release_time: datetime


def _parse_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def fetch_json(url: str, timeout_seconds: int = 60) -> dict:
    request = Request(
        url,
        headers={"User-Agent": "mcdiff-tool/0.1 (+https://github.com/)"},
    )
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            payload = response.read().decode("utf-8")
    except HTTPError as error:
        raise RuntimeError(f"HTTP error {error.code} for {url}") from error
    except URLError as error:
        raise RuntimeError(f"Network error for {url}: {error.reason}") from error
    return json.loads(payload)


def fetch_manifest(manifest_url: str = DEFAULT_MANIFEST_URL) -> list[VersionEntry]:
    raw_manifest = fetch_json(manifest_url)
    versions = raw_manifest.get("versions", [])

    parsed: list[VersionEntry] = []
    for version in versions:
        parsed.append(
            VersionEntry(
                id=version["id"],
                type=version["type"],
                url=version["url"],
                release_time=_parse_datetime(version["releaseTime"]),
            )
        )

    return parsed


def find_version_entry(entries: list[VersionEntry], version_id: str) -> VersionEntry | None:
    for entry in entries:
        if entry.id == version_id:
            return entry
    return None


_RELEASE_PATTERN = re.compile(r"^\d+(?:\.\d+)+$")


def _normalize_release_id(version_id: str) -> tuple[int, ...] | None:
    normalized = version_id.strip()

    if not _RELEASE_PATTERN.match(normalized):
        return None

    return tuple(int(part) for part in normalized.split("."))


def _is_release_eligible(version_id: str, release_floor_tuple: tuple[int, ...]) -> bool:
    version_tuple = _normalize_release_id(version_id)
    if version_tuple is None:
        return False

    compare_len = max(len(version_tuple), len(release_floor_tuple))
    left = version_tuple + (0,) * (compare_len - len(version_tuple))
    right = release_floor_tuple + (0,) * (compare_len - len(release_floor_tuple))
    return left >= right


def filter_eligible_versions(
    entries: list[VersionEntry],
    release_floor: str = DEFAULT_RELEASE_FLOOR,
    snapshot_threshold_release: str = DEFAULT_SNAPSHOT_THRESHOLD_RELEASE,
) -> list[VersionEntry]:
    floor_tuple = _normalize_release_id(release_floor)
    if floor_tuple is None:
        raise ValueError(f"Invalid release floor format: {release_floor}")

    threshold_entry = find_version_entry(entries, snapshot_threshold_release)
    if threshold_entry is None:
        raise ValueError(
            f"Could not find release {snapshot_threshold_release} in version manifest"
        )

    threshold_time = threshold_entry.release_time
    eligible: list[VersionEntry] = []
    for entry in entries:
        if entry.type == "release" and _is_release_eligible(entry.id, floor_tuple):
            eligible.append(entry)
        elif entry.type == "snapshot" and entry.release_time > threshold_time:
            eligible.append(entry)

    eligible.sort(key=lambda item: item.release_time)
    return eligible
