from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from .models import LocalTunnelStatus

DATA_DIR = Path("/Users/sajal/Documents/AlgoPine/data/chartink_watchlists")
TUNNEL_STATE_FILE = DATA_DIR / "tunnel.json"
NGROK_API = "http://127.0.0.1:4040/api/tunnels"
DEFAULT_LOCAL_URL = os.environ.get("ALGOPINE_CHARTINK_LOCAL_URL", "http://127.0.0.1:8000")


def get_tunnel_status(local_url: str = DEFAULT_LOCAL_URL) -> LocalTunnelStatus:
    state = _read_state()
    pid = state.get("pid")
    if not _pid_running(pid):
        pid = _find_ngrok_pid(local_url)
    public_url = _read_public_url()
    if not state:
        status = LocalTunnelStatus(
            status="running" if public_url else "not_started",
            local_url=local_url,
            public_url=public_url,
        )
        status.webhook_urls = _build_webhook_urls(public_url)
        return status
    if not _pid_running(pid):
        if public_url:
            status = LocalTunnelStatus(
                status="running",
                local_url=state.get("local_url", local_url),
                pid=pid,
                public_url=public_url,
                started_at=_parse_dt(state.get("started_at")),
            )
            status.webhook_urls = _build_webhook_urls(public_url)
            return status
        return LocalTunnelStatus(
            status="stopped",
            local_url=state.get("local_url", local_url),
            pid=pid,
            public_url=state.get("public_url"),
            started_at=_parse_dt(state.get("started_at")),
        )
    public_url = public_url or state.get("public_url")
    status = LocalTunnelStatus(
        status="running" if public_url else "error",
        local_url=state.get("local_url", local_url),
        pid=pid,
        public_url=public_url,
        started_at=_parse_dt(state.get("started_at")),
        detail=None if public_url else "ngrok is running, but no public tunnel URL was returned yet.",
    )
    status.webhook_urls = _build_webhook_urls(public_url)
    return status


def launch_tunnel(local_url: str = DEFAULT_LOCAL_URL) -> LocalTunnelStatus:
    existing = get_tunnel_status(local_url)
    if existing.status == "running":
        return existing
    ngrok = _which_ngrok()
    if not ngrok:
        return LocalTunnelStatus(
            status="unavailable",
            local_url=local_url,
            detail="ngrok is not installed on this machine.",
        )
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen(
        [ngrok, "http", local_url, "--log=stdout"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    public_url = None
    for _ in range(30):
        time.sleep(0.5)
        public_url = _read_public_url()
        if public_url:
            break
    payload = {
        "provider": "ngrok",
        "local_url": local_url,
        "pid": process.pid,
        "public_url": public_url,
        "started_at": datetime.now(UTC).isoformat(),
    }
    _write_state(payload)
    return get_tunnel_status(local_url)


def stop_tunnel(local_url: str = DEFAULT_LOCAL_URL) -> LocalTunnelStatus:
    state = _read_state()
    pid = state.get("pid")
    if _pid_running(pid):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    return LocalTunnelStatus(
        status="stopped",
        local_url=state.get("local_url", local_url) if state else local_url,
        pid=pid,
        public_url=state.get("public_url") if state else None,
        started_at=_parse_dt(state.get("started_at")) if state else None,
    )


def _read_public_url() -> str | None:
    try:
        with urlopen(NGROK_API, timeout=1.0) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (URLError, TimeoutError, json.JSONDecodeError, OSError):
        return None
    tunnels = payload.get("tunnels") or []
    for tunnel in tunnels:
        public_url = tunnel.get("public_url")
        if isinstance(public_url, str) and public_url.startswith("https://"):
            return public_url
    for tunnel in tunnels:
        public_url = tunnel.get("public_url")
        if isinstance(public_url, str):
            return public_url
    return None


def _build_webhook_urls(public_url: str | None) -> dict[str, str]:
    if not public_url:
        return {}
    return {
        "intra-day-long": f"{public_url}/api/chartink/watchlists/intra-day-long/webhook",
        "intra-day-short": f"{public_url}/api/chartink/watchlists/intra-day-short/webhook",
    }


def _which_ngrok() -> str | None:
    for candidate in ("/opt/homebrew/bin/ngrok", "/usr/local/bin/ngrok"):
        if Path(candidate).exists():
            return candidate
    return None


def _find_ngrok_pid(local_url: str) -> int | None:
    try:
        completed = subprocess.run(
            ["pgrep", "-f", rf"ngrok http {local_url}"],
            capture_output=True,
            text=True,
            timeout=1,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in completed.stdout.splitlines():
        line = line.strip()
        if line.isdigit():
            return int(line)
    return None


def _pid_running(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _read_state() -> dict:
    if not TUNNEL_STATE_FILE.exists():
        return {}
    try:
        return json.loads(TUNNEL_STATE_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _write_state(payload: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    TUNNEL_STATE_FILE.write_text(json.dumps(payload, indent=2))


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
