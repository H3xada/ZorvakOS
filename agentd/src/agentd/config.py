"""Paths, overridable through the environment so tests can run unprivileged."""

import os
from dataclasses import dataclass, field
from pathlib import Path


def _path(variable: str, default: str) -> Path:
    return Path(os.environ.get(variable, default))


@dataclass
class Config:
    socket: Path = field(default_factory=lambda: _path("AGENTD_SOCKET", "/run/agentd/agentd.sock"))
    state: Path = field(default_factory=lambda: _path("AGENTD_STATE", "/var/lib/agentd"))
    models: Path = field(default_factory=lambda: _path("AGENTD_MODELS", "/var/lib/zorvak-models"))
    home: Path = field(default_factory=lambda: _path("AGENTD_HOME", "/var/home"))
    etc: Path = field(default_factory=lambda: _path("AGENTD_ETC", "/etc"))
    skills: Path = field(default_factory=lambda: _path("AGENTD_SKILLS", "/var/lib/zorvakos/skills"))
    # cgroup v2 directory delegated to agentd.service.
    cgroup: Path = field(
        default_factory=lambda: _path("AGENTD_CGROUP", "/sys/fs/cgroup/system.slice/agentd.service")
    )
    socket_group: str = field(default_factory=lambda: os.environ.get("AGENTD_GROUP", "wheel"))
    keep_checkpoints: int = 30
