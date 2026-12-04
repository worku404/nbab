"""Job dispatcher service for triggering asynchronous PDF processing."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
import json
import os
import re
import subprocess
import sys
from typing import Callable, Optional
from urllib.error import HTTPError, URLError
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


class LocalProcessDispatcher(JobDispatcher):
    """Starts the existing worker as a child process on the local machine."""

    def __init__(self, project_root: str | os.PathLike[str]) -> None:
        self._project_root = os.fspath(project_root)

    def dispatch_pdf_job(self, job_id: str) -> None:
        clean_job_id = (job_id or "").strip()
        if not clean_job_id:
            raise ValueError("job_id is required to dispatch a PDF job.")
        command = [sys.executable, "-m", "worker.run_job", "--job-id", clean_job_id]
        try:
            subprocess.Popen(
                command,
                cwd=self._project_root,
                env=os.environ.copy(),
                stdin=subprocess.DEVNULL,
            )
        except OSError as exc:
            raise DispatcherError(f"Could not start local PDF worker: {exc}") from exc
