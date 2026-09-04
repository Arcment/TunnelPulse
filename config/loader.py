import os
from dataclasses import dataclass
from typing import Dict, Optional

import yaml


@dataclass
class ProfileConfig:
    ssh_host: str
    ssh_port: Optional[int] = None
    ssh_user: Optional[str] = None
    ssh_key_path: Optional[str] = None
    ssh_password: Optional[str] = None
    local_socks_addr: str = "127.0.0.1:1080"
    ssh_config_path: Optional[str] = None


@dataclass
class AppConfig:
    default_profile: str
    profiles: Dict[str, ProfileConfig]


def _expand_path(path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    return os.path.expanduser(path)


def load_config(path: str) -> AppConfig:
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    profiles_raw = raw.get("profiles") or {}
    profiles: Dict[str, ProfileConfig] = {}
    for name, cfg in profiles_raw.items():
        profiles[name] = ProfileConfig(
            ssh_host=cfg["ssh_host"],
            ssh_port=int(cfg["ssh_port"]) if cfg.get("ssh_port") is not None else None,
            ssh_user=cfg.get("ssh_user"),
            ssh_key_path=_expand_path(cfg.get("ssh_key_path")),
            ssh_password=cfg.get("ssh_password"),
            local_socks_addr=cfg.get("local_socks_addr", "127.0.0.1:1080"),
            ssh_config_path=_expand_path(cfg.get("ssh_config_path")),
        )
    default_profile = raw.get("default_profile") or next(iter(profiles), None)
    if not default_profile:
        raise ValueError("default_profile missing and no profiles defined")
    return AppConfig(default_profile=default_profile, profiles=profiles)


def get_profile(config: AppConfig, name: Optional[str]) -> ProfileConfig:
    profile_name = name or config.default_profile
    if profile_name not in config.profiles:
        raise KeyError(f"profile '{profile_name}' not found; available: {list(config.profiles)}")
    return config.profiles[profile_name]
