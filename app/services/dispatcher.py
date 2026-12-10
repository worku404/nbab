"""Job dispatcher service for triggering asynchronous PDF processing."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
import json
import os
import re
import signal
import subprocess
import sys
import threading
from typing import Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


_REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_WORKFLOW_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+\.ya?ml$")


class DispatcherError(RuntimeError):
    """Base error for workflow dispatch failures."""


class DispatcherConfigError(DispatcherError):
    """Raised when required dispatcher configuration is missing or invalid."""


@dataclass(frozen=True)
class GitHubActionsConfig:
    """Validated configuration for GitHub Actions workflow_dispatch."""

    token: str
    repo: str
    workflow_id: str = "process-pdf.yml"
    ref: str = "main"
    api_base_url: str = "https://api.github.com"

    @classmethod
    def from_env(cls) -> "GitHubActionsConfig":
        """Load and validate GitHub Actions settings from environment variables."""
        token = (os.getenv("GITHUB_ACTIONS_TOKEN") or "").strip()
        if not token:
            raise DispatcherConfigError(
                "Missing required environment variable: GITHUB_ACTIONS_TOKEN"
            )

        repo = (os.getenv("GITHUB_REPO") or "").strip()
        if not repo:
            raise DispatcherConfigError(
                "Missing required environment variable: GITHUB_REPO"
            )
        if not _REPO_PATTERN.match(repo):
            raise DispatcherConfigError(
                "Invalid GITHUB_REPO format; expected 'owner/repo'."
            )

        workflow_id = (os.getenv("GITHUB_PDF_WORKFLOW") or "process-pdf.yml").strip()
        if not _WORKFLOW_PATTERN.match(workflow_id):
            raise DispatcherConfigError(
                "Invalid GITHUB_PDF_WORKFLOW; expected a .yml or .yaml filename."
            )

        ref = (os.getenv("GITHUB_WORKFLOW_REF") or "main").strip()
        if not ref:
            raise DispatcherConfigError("GITHUB_WORKFLOW_REF cannot be empty.")

        return cls(
            token=token,
            repo=repo,
            workflow_id=workflow_id,
            ref=ref,
        )


class JobDispatcher(ABC):
    """Abstract interface for dispatching background PDF processing jobs."""

    @abstractmethod
    def dispatch_pdf_job(self, job_id: str) -> None:
        """Trigger asynchronous processing for the given PDF job ID."""


class GitHubActionsDispatcher(JobDispatcher):
    """Dispatches PDF processing jobs via GitHub Actions workflow_dispatch."""

    REQUEST_TIMEOUT_SECONDS = 15

    def __init__(
        self,
        config_loader: Callable[[], GitHubActionsConfig] = GitHubActionsConfig.from_env,
        urlopen_fn: Callable[..., object] = urlopen,
    ) -> None:
        self._config_loader = config_loader
        self._urlopen = urlopen_fn

    def dispatch_pdf_job(self, job_id: str) -> None:
        """Send a workflow_dispatch POST request for `job_id` with a 5s timeout."""
        clean_job_id = (job_id or "").strip()
        if not clean_job_id:
            raise ValueError("job_id is required to dispatch a PDF job.")

        config = self._config_loader()
        url = (
            f"{config.api_base_url.rstrip('/')}/repos/{config.repo}"
            f"/actions/workflows/{config.workflow_id}/dispatches"
        )
        payload = json.dumps(
            {
                "ref": config.ref,
                "inputs": {"job_id": clean_job_id},
            }
        ).encode("utf-8")

        request = Request(
            url=url,
            data=payload,
            method="POST",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {config.token}",
                "Content-Type": "application/json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "nebab-pdf-dispatcher/1.0",
            },
        )

        try:
            with self._urlopen(request, timeout=self.REQUEST_TIMEOUT_SECONDS) as resp:
                status = getattr(resp, "status", None)
                if status is None and hasattr(resp, "getcode"):
                    status = resp.getcode()
                if status not in (200, 201, 202, 204):
                    raise DispatcherError(
                        f"GitHub Actions dispatch returned unexpected status {status}."
                    )
        except HTTPError as exc:
            raise DispatcherError(
                f"GitHub Actions dispatch failed with HTTP {exc.code}."
            ) from exc
        except URLError as exc:
            raise DispatcherError(
                f"GitHub Actions dispatch network error: {exc.reason}"
            ) from exc
        except TimeoutError as exc:
            raise DispatcherError(
                "GitHub Actions dispatch timed out."
            ) from exc

    def cancel_pdf_job(self, job_id: str) -> bool:
        """Cancel GitHub Actions runs associated with a PDF job."""
        clean_job_id = (job_id or "").strip()
        if not clean_job_id:
            raise ValueError("job_id is required to cancel a PDF job.")

        config = self._config_loader()
        query = urlencode({"branch": config.ref, "per_page": 100})
        runs_url = (
            f"{config.api_base_url.rstrip('/')}/repos/{config.repo}"
            f"/actions/workflows/{config.workflow_id}/runs?{query}"
        )
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {config.token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "nebab-pdf-dispatcher/1.0",
        }
        request = Request(runs_url, headers=headers, method="GET")
        try:
            with self._urlopen(request, timeout=self.REQUEST_TIMEOUT_SECONDS) as resp:
                status = getattr(resp, "status", None)
                if status is None and hasattr(resp, "getcode"):
                    status = resp.getcode()
                if status != 200:
                    raise DispatcherError(
                        f"GitHub Actions run lookup returned unexpected status {status}."
                    )
                payload = json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            raise DispatcherError(
                f"GitHub Actions run lookup failed with HTTP {exc.code}."
            ) from exc
        except URLError as exc:
            raise DispatcherError(
                f"GitHub Actions run lookup network error: {exc.reason}"
            ) from exc
        except TimeoutError as exc:
            raise DispatcherError("GitHub Actions run lookup timed out.") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DispatcherError("GitHub Actions returned invalid run data.") from exc

        runs = payload.get("workflow_runs") if isinstance(payload, dict) else None
        if not isinstance(runs, list):
            raise DispatcherError("GitHub Actions returned an invalid run list.")

        expected_title = f"PDF processing job {clean_job_id}"
        matching_runs = [
            run for run in runs
            if isinstance(run, dict) and run.get("display_title") == expected_title
        ]
        for run in matching_runs:
            if run.get("status") == "completed":
                continue
            run_id = run.get("id")
            if not isinstance(run_id, int) or run_id <= 0:
                raise DispatcherError("GitHub Actions returned an invalid run ID.")
            cancel_url = (
                f"{config.api_base_url.rstrip('/')}/repos/{config.repo}"
                f"/actions/runs/{run_id}/cancel"
            )
            cancel_request = Request(
                cancel_url,
                data=b"",
                headers=headers,
                method="POST",
            )
            try:
                with self._urlopen(
                    cancel_request, timeout=self.REQUEST_TIMEOUT_SECONDS
                ) as resp:
                    status = getattr(resp, "status", None)
                    if status is None and hasattr(resp, "getcode"):
                        status = resp.getcode()
                    if status not in (200, 202, 204):
                        raise DispatcherError(
                            f"GitHub Actions cancellation returned unexpected status {status}."
                        )
            except HTTPError as exc:
                raise DispatcherError(
                    f"GitHub Actions cancellation failed with HTTP {exc.code}."
                ) from exc
            except URLError as exc:
                raise DispatcherError(
                    f"GitHub Actions cancellation network error: {exc.reason}"
                ) from exc
            except TimeoutError as exc:
                raise DispatcherError("GitHub Actions cancellation timed out.") from exc

        # No matching run means the workflow already ended or has not started.
        # The worker checks the database cancellation state before processing.
        return True


class LocalProcessDispatcher(JobDispatcher):
    """Starts the existing worker as a child process on the local machine."""

    def __init__(self, project_root: str | os.PathLike[str]) -> None:
        self._project_root = os.fspath(project_root)
        self._processes: dict[str, subprocess.Popen] = {}
        self._processes_lock = threading.Lock()

    def _forget_when_finished(self, job_id: str, process: subprocess.Popen) -> None:
        process.wait()
        with self._processes_lock:
            if self._processes.get(job_id) is process:
                self._processes.pop(job_id, None)

    def dispatch_pdf_job(self, job_id: str) -> None:
        clean_job_id = (job_id or "").strip()
        if not clean_job_id:
            raise ValueError("job_id is required to dispatch a PDF job.")
        command = [sys.executable, "-m", "worker.run_job", "--job-id", clean_job_id]
        try:
            process_options = (
                {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
                if os.name == "nt"
                else {"start_new_session": True}
            )
            process = subprocess.Popen(
                command,
                cwd=self._project_root,
                env=os.environ.copy(),
                stdin=subprocess.DEVNULL,
                **process_options,
            )
            with self._processes_lock:
                self._processes[clean_job_id] = process
            threading.Thread(
                target=self._forget_when_finished,
                args=(clean_job_id, process),
                name=f"pdf-worker-watch-{clean_job_id[:8]}",
                daemon=True,
            ).start()
        except OSError as exc:
            raise DispatcherError(f"Could not start local PDF worker: {exc}") from exc

    def cancel_pdf_job(self, job_id: str) -> bool:
        """Terminate a locally managed worker; return False when it is not tracked."""
        clean_job_id = (job_id or "").strip()
        with self._processes_lock:
            process = self._processes.get(clean_job_id)
        if process is None:
            return False
        # This dispatcher has a handle for the worker, so an exited process is
        # a confirmed stop and can be reflected as cancelled by the route.
        if process.poll() is not None:
            return True

        try:
            if os.name == "nt":
                try:
                    result = subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                        timeout=8,
                    )
                    if result.returncode != 0 and process.poll() is None:
                        try:
                            process.terminate()
                        except ProcessLookupError:
                            pass
                except (OSError, subprocess.TimeoutExpired):
                    process.terminate()
            else:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                process.kill()
            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.wait(timeout=5)
        finally:
            with self._processes_lock:
                if self._processes.get(clean_job_id) is process:
                    self._processes.pop(clean_job_id, None)
        return True
