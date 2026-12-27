"""Settings of the website, from the environment (on the server: `/etc/blackbox/site.env`).

- `BLACKBOX_SITE_URL`: the address people open, used in links by mail
  (default `http://127.0.0.1:8770`);
- `BLACKBOX_SITE_HOME`: folder of `app.db`, the key file and, without SMTP, the mail folder
  (default `<data folder>/site`);
- `BLACKBOX_SMTP_HOST`, `_PORT`, `_USER`, `_PASSWORD`, `_FROM`: the mail service
  (none: each message is written to `<home>/mail`);
- `BLACKBOX_SMTP_SECURITY`: `tls` (default on port 465), `starttls` (default otherwise) or `none`,
  without encryption: only for a mail service on this server or in a private network;
- `BLACKBOX_DEMO_MAX`: how many demos may run at once (default 10, 0 = no demo);
- `BLACKBOX_KEYS`: which API keys traders may connect: empty (default, none), `sandbox`, `live` or
  `sandbox,live` (D70). The supervisor reads the same setting;
- `BLACKBOX_KEYS_PUBLIC`: the supervisor's public key file, needed when keys are on;
- `BLACKBOX_SUPERVISOR`: the supervisor's socket (default `/run/blackbox-keys/supervisor.sock`;
  `127.0.0.1:8779` on Windows);
- `BLACKBOX_OWNER_EMAIL`: the operator's address; when set, it is told by mail of a new account,
  of a trader joining the waiting list and of what traders send from the website (D112);
- `BLACKBOX_DISK_WARN_GB`, `BLACKBOX_DISK_STOP_GB`: free space on the disk of the recordings below
  which the operator is told (default 10) and new keys are not taken (default 5); 0 = off (D130);
- `FP_DATA_DIR`: the data folder; the traders' recordings are read from its `traders/`, and what
  they do on their screens is handed to their workers through its `inputs/` (D75).
"""

from __future__ import annotations

import ipaddress
import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from ..config import ConfigError, default_data_dir
from .disk import STOP_GB, WARN_GB, DiskGuard
from .isolation import LAST_ID

DEFAULT_PORT = 8770
SMTP_SECURITY = ("tls", "starttls", "none")
LOCAL_MAIL_NAMES = ("localhost", "host.docker.internal")
LOCAL_MAIL_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7")
)


def is_local_host(host: str) -> bool:
    """This server or a private network: where mail may go without encryption. Names are not
    looked up: only the two names that always mean this server."""
    if host.lower() in LOCAL_MAIL_NAMES:
        return True
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return any(address in network for network in LOCAL_MAIL_NETWORKS)


@dataclass(frozen=True)
class SiteConfig:
    url: str
    home: Path
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = field(default="", repr=False)
    smtp_from: str = ""
    smtp_security: str = "starttls"
    demo_max: int = 10
    keys: tuple[str, ...] = ()
    keys_public: Path | None = None
    supervisor: str = ""
    data: Path | None = None
    owner_email: str = ""
    disk_warn_gb: float = WARN_GB
    disk_stop_gb: float = STOP_GB

    @property
    def traders_dir(self) -> Path:
        return (self.data or default_data_dir()) / "traders"

    @property
    def inputs_dir(self) -> Path:
        return (self.data or default_data_dir()) / "inputs"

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
    if not _good_url(url):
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
    security = env.get("BLACKBOX_SMTP_SECURITY", "").strip().lower()
    security = security or ("tls" if port == 465 else "starttls")
    if security not in SMTP_SECURITY:
        raise ConfigError("BLACKBOX_SMTP_SECURITY must be tls, starttls or none")
    if host and security == "none" and not is_local_host(host):
        raise ConfigError(
            "BLACKBOX_SMTP_SECURITY=none only for a mail service on this server or in a private "
            "network (localhost, host.docker.internal, 127.x, 10.x, 172.16-31.x, 192.168.x): "
            "the password and the mail would cross the internet unencrypted"
        )
    try:
        demo_max = int(env.get("BLACKBOX_DEMO_MAX", "10") or 10)
    except ValueError:
        raise ConfigError("BLACKBOX_DEMO_MAX must be a number") from None
    if demo_max < 0:
        raise ConfigError("BLACKBOX_DEMO_MAX must be 0 or more")
    keys, public, supervisor = load_keys_settings(env)
    owner = env.get("BLACKBOX_OWNER_EMAIL", "").strip()
    if owner:
        from .accounts import AccountError, normal_email

        try:
            owner = normal_email(owner, new=False)
        except AccountError:
            raise ConfigError("BLACKBOX_OWNER_EMAIL is not an email address") from None
    warn_gb = _gigabytes(env, "BLACKBOX_DISK_WARN_GB", WARN_GB)
    stop_gb = _gigabytes(env, "BLACKBOX_DISK_STOP_GB", min(STOP_GB, warn_gb or STOP_GB))
    if warn_gb and stop_gb > warn_gb:
        raise ConfigError("BLACKBOX_DISK_STOP_GB must not be above BLACKBOX_DISK_WARN_GB")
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
        security,
        demo_max,
        keys,
        public,
        supervisor,
        Path(env.get("FP_DATA_DIR", "").strip() or default_data_dir()).expanduser(),
        owner,
        warn_gb,
        stop_gb,
    )


def _good_url(url: str) -> bool:
    """https with a host, or http on this computer: the host itself, not how the text begins."""
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname, parts.port
    except ValueError:
        return False
    if parts.username is not None:
        return False
    return bool(host) and (
        parts.scheme == "https" or (parts.scheme == "http" and host in ("127.0.0.1", "localhost"))
    )


def _gigabytes(env: Mapping[str, str], name: str, default: float) -> float:
    try:
        value = float(env.get(name, "").strip() or default)
    except ValueError:
        value = -1.0
    if not (math.isfinite(value) and value >= 0):
        raise ConfigError(f"{name} must be a number of gigabytes, 0 or more")
    return value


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


def mailer_of(cfg: SiteConfig, status=print):
    """The mail service of the settings, or a folder of messages without one."""
    from .mail import FolderMailer, SmtpMailer

    if cfg.smtp_host:
        mailer = SmtpMailer(
            cfg.smtp_host,
            cfg.smtp_port,
            cfg.smtp_user,
            cfg.smtp_password,
            cfg.smtp_from,
            security=cfg.smtp_security,
        )
    else:
        mailer = FolderMailer(cfg.mail_dir)
        status(f"site: no mail service set; mail is written to {cfg.mail_dir}")
    return mailer


def accounts_of(cfg: SiteConfig, *, background: bool = True, status=print):
    """The accounts of the settings: the site's, and those of `blackbox users` (D112)."""
    from .accounts import Accounts, MailQueue
    from .box import Box, load_key
    from .store import Store

    store = Store(cfg.db_path)
    if not cfg.key_path.exists() and store.one(
        "SELECT 1 FROM users WHERE totp_secret IS NOT NULL LIMIT 1"
    ):
        store.close()
        raise ConfigError(
            f"{cfg.key_path} is missing, and accounts have a second step sealed with it: put the "
            "file back. A new one would lock their owners out"
        )
    try:
        box = Box(load_key(cfg.key_path))
    except ValueError as exc:
        store.close()
        raise ConfigError(str(exc)) from None
    sealed = store.all("SELECT id, totp_secret FROM users WHERE totp_secret IS NOT NULL")
    unread = [row["id"] for row in sealed if not box.opens(row["totp_secret"])]
    if unread and len(unread) == len(sealed):
        store.close()
        raise ConfigError(
            f"{cfg.key_path} is not the key the second steps of the accounts are sealed with: put "
            "the right file back"
        )
    if unread:
        numbers = ", ".join(map(str, unread))
        status(f"site: the second step of these accounts does not open with secret.key: {numbers}")
    accounts = Accounts(
        store,
        MailQueue(mailer_of(cfg, status), background=background, status=status),
        box,
        cfg.url,
        owner_email=cfg.owner_email,
    )
    folders = (cfg.traders_dir, cfg.inputs_dir, cfg.home / "users")
    accounts.skip_ids(max(map(_highest_number, folders)))
    return accounts


def _highest_number(folder: Path) -> int:
    """The highest account number a folder in here has, 0 without one. The folders of the check
    of the isolation are no account's."""
    try:
        names = os.listdir(folder)
    except OSError:
        return 0
    numbers = (int(n) for n in names if re.fullmatch(r"[0-9]{1,9}", n))
    return max((n for n in numbers if n <= LAST_ID), default=0)


def build(cfg: SiteConfig, *, status=print):
    """The site's app from its settings."""
    from .connect import KeyService
    from .demo import Demos
    from .keys import load_public
    from .supervisor import SupervisorClient
    from .watch import RecordingWatch
    from .web import create_app

    accounts = accounts_of(cfg, status=status)
    demos = Demos(cfg.home, max_demos=cfg.demo_max) if cfg.demo_max else None
    try:
        public = load_public(cfg.keys_public) if cfg.keys else None
    except ValueError as exc:
        raise ConfigError(str(exc)) from None
    disk = DiskGuard(
        cfg.traders_dir,
        accounts.tell_owner,
        warn_gb=cfg.disk_warn_gb,
        stop_gb=cfg.disk_stop_gb,
        status=status,
    )
    supervisor = SupervisorClient(cfg.supervisor)
    if cfg.keys:
        disk.start()
    keys = KeyService(
        accounts,
        cfg.keys,
        public,
        supervisor,
        traders=cfg.traders_dir,
        inputs=cfg.inputs_dir,
        disk=disk,
        status=status,
    )
    if cfg.keys:
        RecordingWatch(accounts, supervisor, status=status, also=keys.take_back).start()
    status(f"site: API keys {', '.join(cfg.keys) if cfg.keys else 'off'}")
    return create_app(accounts, cfg.url, demos, keys)
