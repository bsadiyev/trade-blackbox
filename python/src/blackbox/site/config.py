"""Settings of the website, from the environment (on the server: `/etc/blackbox/site.env`).

- `BLACKBOX_SITE_URL`: the address people open, used in links by mail
  (default `http://127.0.0.1:8770`);
- `BLACKBOX_SITE_HOME`: folder of `app.db`, the key file and, without SMTP, the mail folder
  (default `<data folder>/site`);
- `BLACKBOX_SMTP_HOST`, `_PORT`, `_USER`, `_PASSWORD`, `_FROM`: the mail service
  (none: each message is written to `<home>/mail`);
- `BLACKBOX_DEMO_MAX`: how many demos may run at once (default 10, 0 = no demo);
- `BLACKBOX_KEYS`: which API keys traders may connect: empty (default, none), `sandbox`, `live` or
  `sandbox,live` (D70). The supervisor reads the same setting;
- `BLACKBOX_KEYS_PUBLIC`: the supervisor's public key file, needed when keys are on;
- `BLACKBOX_SUPERVISOR`: the supervisor's socket (default `/run/blackbox-keys/supervisor.sock`;
  `127.0.0.1:8779` on Windows).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ..config import ConfigError, default_data_dir

DEFAULT_PORT = 8770


@dataclass(frozen=True)
class SiteConfig:
    url: str
    home: Path
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = field(default="", repr=False)
    smtp_from: str = ""
    demo_max: int = 10
    keys: tuple[str, ...] = ()
    keys_public: Path | None = None
    supervisor: str = ""

    @property
    def db_path(self) -> Path:
        return self.home / "app.db"

    @property
    def key_path(self) -> Path:
        return self.home / "secret.key"

    @property
    def mail_dir(self) -> Path:
        return self.home / "mail"


def load_site_config(environ: Mapping[str, str] | None = None) -> SiteConfig:
    env = os.environ if environ is None else environ
    url = env.get("BLACKBOX_SITE_URL", "").strip().rstrip("/") or f"http://127.0.0.1:{DEFAULT_PORT}"
    if not url.startswith(("https://", "http://127.0.0.1", "http://localhost")):
        raise ConfigError("BLACKBOX_SITE_URL must start with https:// (http only on this computer)")
    home = Path(
        env.get("BLACKBOX_SITE_HOME", "").strip() or default_data_dir() / "site"
    ).expanduser()
    host = env.get("BLACKBOX_SMTP_HOST", "").strip()
    sender = env.get("BLACKBOX_SMTP_FROM", "").strip()
    if host and not sender:
        raise ConfigError("BLACKBOX_SMTP_FROM is needed with BLACKBOX_SMTP_HOST")
    try:
        port = int(env.get("BLACKBOX_SMTP_PORT", "587") or 587)
    except ValueError:
        raise ConfigError("BLACKBOX_SMTP_PORT must be a number") from None
    try:
        demo_max = int(env.get("BLACKBOX_DEMO_MAX", "10") or 10)
    except ValueError:
        raise ConfigError("BLACKBOX_DEMO_MAX must be a number") from None
    if demo_max < 0:
        raise ConfigError("BLACKBOX_DEMO_MAX must be 0 or more")
    keys, public, supervisor = load_keys_settings(env)
    if keys and public is None:
        raise ConfigError(
            "BLACKBOX_KEYS_PUBLIC (the supervisor's public key) is needed with keys on"
        )
    return SiteConfig(
        url,
        home,
        host,
        port,
        env.get("BLACKBOX_SMTP_USER", "").strip(),
        env.get("BLACKBOX_SMTP_PASSWORD", ""),
        sender,
        demo_max,
        keys,
        public,
        supervisor,
    )


def load_keys_settings(env: Mapping[str, str]) -> tuple[tuple[str, ...], Path | None, str]:
    """(allowed environments, public key file or None, supervisor address), shared with the
    supervisor."""
    from .keys import parse_envs
    from .supervisor import default_address, parse_address

    try:
        keys = parse_envs(env.get("BLACKBOX_KEYS", ""))
    except ValueError as exc:
        raise ConfigError(str(exc)) from None
    raw = env.get("BLACKBOX_KEYS_PUBLIC", "").strip()
    supervisor = env.get("BLACKBOX_SUPERVISOR", "").strip() or default_address()
    try:
        parse_address(supervisor)
    except ValueError as exc:
        raise ConfigError(str(exc)) from None
    return keys, Path(raw).expanduser() if raw else None, supervisor


def build(cfg: SiteConfig, *, status=print):
    """The site's app from its settings."""
    from .accounts import Accounts, MailQueue
    from .box import Box, load_key
    from .connect import KeyService
    from .demo import Demos
    from .keys import load_public
    from .mail import FolderMailer, SmtpMailer
    from .store import Store
    from .supervisor import SupervisorClient
    from .web import create_app

    if cfg.smtp_host:
        mailer = SmtpMailer(
            cfg.smtp_host, cfg.smtp_port, cfg.smtp_user, cfg.smtp_password, cfg.smtp_from
        )
    else:
        mailer = FolderMailer(cfg.mail_dir)
        status(f"site: no mail service set; mail is written to {cfg.mail_dir}")
    accounts = Accounts(
        Store(cfg.db_path), MailQueue(mailer, status=status), Box(load_key(cfg.key_path)), cfg.url
    )
    demos = Demos(cfg.home, max_demos=cfg.demo_max) if cfg.demo_max else None
    try:
        public = load_public(cfg.keys_public) if cfg.keys else None
    except ValueError as exc:
        raise ConfigError(str(exc)) from None
    keys = KeyService(accounts, cfg.keys, public, SupervisorClient(cfg.supervisor))
    status(f"site: API keys {', '.join(cfg.keys) if cfg.keys else 'off'}")
    return create_app(accounts, cfg.url, demos, keys)
