"""Start/stop local fake stack for L4 runs."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from evals._support.mcp_probe import wait_for_mcp_tools
from evals._support.python_bin import repo_python

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STACK_URL = "http://127.0.0.1:8080"
HEALTH_PATH = "/eval/health"


def wait_for_stack(
    stack_url: str = DEFAULT_STACK_URL,
    *,
    timeout: float = 45.0,
    poll_interval: float = 0.5,
) -> dict[str, Any]:
    """Poll ``/eval/health`` until the fake stack responds."""
    url = f"{stack_url.rstrip('/')}{HEALTH_PATH}"
    deadline = time.monotonic() + timeout
    last_error = ""
    while time.monotonic() < deadline:
        try:
            response = httpx.get(url, timeout=2.0)
            if response.status_code == 200:
                body = response.json()
                if body.get("ok"):
                    return body
                last_error = f"health body not ok: {body!r}"
        except Exception as exc:
            last_error = str(exc)
        time.sleep(poll_interval)
    raise TimeoutError(f"fake stack not healthy at {url} within {timeout}s: {last_error}")


def stack_supports_eval_auth(stack_url: str = DEFAULT_STACK_URL) -> bool:
    """True when the running stack exposes the shared eval AS JWKS route."""
    try:
        response = httpx.get(
            f"{stack_url.rstrip('/')}/eval/as-jwks",
            timeout=2.0,
        )
        body = response.json()
        return response.status_code == 200 and bool(body.get("keys"))
    except Exception:
        return False


def stack_is_healthy(stack_url: str = DEFAULT_STACK_URL) -> bool:
    try:
        wait_for_stack(stack_url, timeout=2.0, poll_interval=0.2)
        return True
    except TimeoutError:
        return False


def start_fake_stack_process(
    *,
    host: str = "127.0.0.1",
    port: int = 8080,
    repo_root: Path = REPO_ROOT,
    python: str | None = None,
) -> subprocess.Popen[Any]:
    """Spawn ``evals/serve_fake_stack.py`` (non-blocking).

    Never use ``stdout=PIPE`` — uvicorn logs fill the buffer and deadlock the server.
    """
    script = repo_root / "evals" / "serve_fake_stack.py"
    env = os_environ_with_repo(repo_root)
    log_path = repo_root / "evals" / "results" / ".fake_stack_stderr.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    stderr_file = open(log_path, "w", encoding="utf-8")  # noqa: SIM115
    return subprocess.Popen(
        [python or repo_python(), str(script), "--host", host, "--port", str(port)],
        cwd=str(repo_root),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=stderr_file,
    )


def os_environ_with_repo(repo_root: Path) -> dict[str, str]:
    import os

    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo_root) + os.pathsep + env.get("PYTHONPATH", "")
    return env


def stop_process(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


class ManagedFakeStack:
    """Context manager: reuse running stack or spawn a new one."""

    def __init__(
        self,
        *,
        stack_url: str = DEFAULT_STACK_URL,
        mcp_url: str | None = None,
        bearer_token: str | None = None,
        spawn_if_needed: bool = True,
    ) -> None:
        self.stack_url = stack_url
        self.mcp_url = mcp_url or f"{stack_url.rstrip('/')}/mcp"
        self.bearer_token = bearer_token
        self.spawn_if_needed = spawn_if_needed
        self._proc: subprocess.Popen[Any] | None = None
        self._started_by_us = False

    def __enter__(self) -> ManagedFakeStack:
        from evals._support.eval_auth import configure_shared_eval_as

        configure_shared_eval_as(stack_url=self.stack_url)
        if stack_supports_eval_auth(self.stack_url) and self.bearer_token:
            wait_for_mcp_tools(self.mcp_url, self.bearer_token)
            return self
        if stack_is_healthy(self.stack_url) and not stack_supports_eval_auth(self.stack_url):
            raise RuntimeError(
                f"port {self.stack_url} is occupied by a stale fake stack "
                "(missing /eval/as-jwks). Stop the old serve_fake_stack process and retry."
            )
        if not self.spawn_if_needed:
            raise RuntimeError(
                f"fake stack not running at {self.stack_url}; "
                "start evals/serve_fake_stack.py or use `l4 run` without --no-spawn"
            )
        self._proc = start_fake_stack_process()
        self._started_by_us = True
        try:
            wait_for_stack(self.stack_url)
        except TimeoutError as exc:
            if self._proc.poll() is not None:
                log_path = REPO_ROOT / "evals" / "results" / ".fake_stack_stderr.log"
                tail = ""
                if log_path.is_file():
                    tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
                raise RuntimeError(
                    f"serve_fake_stack.py exited with code {self._proc.returncode}. "
                    f"Use .venv python: {repo_python()!r}. "
                    f"Stderr tail:\n{tail}"
                ) from exc
            raise
        if self.bearer_token:
            wait_for_mcp_tools(self.mcp_url, self.bearer_token)
        return self

    def __exit__(self, *exc: object) -> None:
        if self._started_by_us:
            stop_process(self._proc)
