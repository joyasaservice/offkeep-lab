"""Thin wrapper over `docker compose`; Compose owns the service lifecycle."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ComposeProject:
    """A Compose project directory containing `compose.yaml`."""

    directory: Path

    @property
    def name(self) -> str:
        return self.directory.name

    def run(
        self, *args: str, timeout: float = 600, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["docker", "compose", "--project-directory", str(self.directory), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=check,
        )

    def exec(
        self, service: str, *command: str, timeout: float = 600, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        """Run a command in a running service container without a TTY."""
        return self.run("exec", "-T", service, *command, timeout=timeout, check=check)

    def up(self, timeout: float = 600) -> None:
        """Start services and wait for their health checks."""
        self.run("up", "--detach", "--wait", "--wait-timeout", str(int(timeout)), timeout=timeout)

    def restart_cold(self, timeout: float = 600) -> float:
        """Stop and remove containers (keeping volumes), then start them. Returns seconds."""
        import time

        started = time.monotonic()
        self.run("down", "--timeout", "30", timeout=timeout)
        self.up(timeout=timeout)
        return time.monotonic() - started

    def containers(self) -> list[dict[str, Any]]:
        """Running containers as reported by `docker compose ps`."""
        output = self.run("ps", "--format", "json").stdout
        rows: list[dict[str, Any]] = []
        for line in output.splitlines():
            line = line.strip()
            if line:
                rows.append(json.loads(line))
        return rows

    def images(self) -> list[dict[str, Any]]:
        """Configured images with the digests Docker resolved locally."""
        config = json.loads(self.run("config", "--format", "json").stdout)
        services: dict[str, Any] = config.get("services", {})
        images: list[dict[str, Any]] = []
        for service, spec in sorted(services.items()):
            image = spec.get("image")
            if not image:
                continue
            inspect = subprocess.run(
                ["docker", "image", "inspect", image, "--format", "{{json .RepoDigests}}"],
                capture_output=True,
                text=True,
                check=False,
            )
            digests = json.loads(inspect.stdout) if inspect.returncode == 0 else None
            images.append({"service": service, "image": image, "repo_digests": digests})
        return images

    def logs(self, since: str | None = None) -> str:
        args = ["logs", "--no-color", "--timestamps"]
        if since:
            args += ["--since", since]
        return self.run(*args, check=False).stdout
