"""Find a finished WM installer, independently of the local Git checkout."""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from urllib.request import Request, urlopen

REPO = "edwinkarolczyk/Warsztat-Menager"
BRANCH = "Rozwiniecie"
API = f"https://api.github.com/repos/{REPO}"
RUNS_URL = f"{API}/actions/workflows/wm_exe.yml/runs?branch={BRANCH}&status=success&per_page=5"
BUILDS_URL = f"https://github.com/{REPO}/actions/workflows/wm_exe.yml"
VERSION = re.compile(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})")
ARTIFACT = re.compile(r"WarsztatMenager-(Instalator-)?([0-9]+\.[0-9]+\.[0-9]+)-([0-9a-f]{7})")


@dataclass(frozen=True)
class Installer:
    version: str
    run_id: int
    artifact: str

    @property
    def url(self) -> str:
        # Construct this locally. Never follow a download URL from a response.
        return f"https://github.com/{REPO}/actions/runs/{self.run_id}#artifacts"


def version_key(version: str) -> tuple[int, int, int]:
    match = VERSION.fullmatch(version)
    if not match:
        raise ValueError("Nieprawidłowy numer wersji WM.")
    return int(match[1]), int(match[2]), int(match[3])


def _get_json(url: str) -> dict:
    request = Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "Warsztat-Menager-Windows-Updater",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    with urlopen(request, timeout=5) as reply:
        data = reply.read(262_145)
    if len(data) > 262_144:
        raise ValueError("Odpowiedź GitHub jest za duża.")
    parsed = json.loads(data)
    if not isinstance(parsed, dict):
        raise ValueError("Nieprawidłowa odpowiedź GitHub.")
    return parsed


def latest_installer(fetch=None) -> Installer | None:
    """Only successful Windows jobs on the intended branch with a live artifact."""
    fetch = fetch or _get_json
    runs = fetch(RUNS_URL).get("workflow_runs")
    if not isinstance(runs, list):
        raise ValueError("Brak listy kompilacji Windows w odpowiedzi GitHub.")
    candidates: list[tuple[tuple[int, int, int], bool, Installer]] = []
    for run in runs[:5]:
        if not isinstance(run, dict):
            continue
        run_id = run.get("id")
        sha = run.get("head_sha")
        if (type(run_id) is not int or run_id < 1 or not isinstance(sha, str)
                or not re.fullmatch(r"[a-f0-9]{40}", sha)
                or run.get("head_branch") != BRANCH
                or run.get("conclusion") != "success"
                or run.get("status") != "completed"):
            continue
        records = fetch(f"{API}/actions/runs/{run_id}/artifacts?per_page=20").get("artifacts")
        if not isinstance(records, list):
            raise ValueError("Brak listy instalatorów w odpowiedzi GitHub.")
        for record in records:
            if not isinstance(record, dict) or record.get("expired") is not False:
                continue
            size = record.get("size_in_bytes")
            name = record.get("name")
            if type(size) is not int or size < 1 or not isinstance(name, str):
                continue
            parsed = ARTIFACT.fullmatch(name)
            if parsed and parsed[3] == sha[:7] and VERSION.fullmatch(parsed[2]):
                candidates.append((version_key(parsed[2]), bool(parsed[1]), Installer(parsed[2], run_id, name)))
    return max(candidates, key=lambda value: value[:2])[2] if candidates else None
