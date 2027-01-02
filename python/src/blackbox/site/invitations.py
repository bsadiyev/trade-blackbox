"""Who is invited to the beta, and how many places that promises (D211).

An invitation belongs to the account: it outlives a key that is disconnected or changed. Two kinds
are kept in `invitations`. One by the operator (`by_operator` = 1) keeps a place whether or not the
beta is by invitation only. One that an account has because it had a key (0) counts while
`invite_only` is on, so that turning it on shuts out nobody who is connected.
"""

from __future__ import annotations

from .store import Store

# the invitations that count now, in the words of one query: the setting is read in the same moment
_HELD = (
    "SELECT i.user_id FROM invitations i JOIN users u ON u.id = i.user_id "
    "WHERE u.blocked_ms IS NULL AND (i.by_operator = 1 OR EXISTS "
    "(SELECT 1 FROM settings WHERE name = 'invite_only' AND value = 'on'))"
)


def invite_only(store: Store) -> bool:
    """Whether only an invited account can connect a key; off until the operator turns it on."""
    row = store.one("SELECT value FROM settings WHERE name = 'invite_only'")
    return row is not None and row["value"] == "on"


def is_invited(store: Store, user_id: int) -> bool:
    return store.one(f"{_HELD} AND i.user_id = ?", user_id) is not None


def promised(store: Store) -> list[int]:
    """The invited accounts without a key: a place is kept for each of them."""
    rows = store.all(f"{_HELD} AND i.user_id NOT IN (SELECT user_id FROM api_keys) ORDER BY 1")
    return [r["user_id"] for r in rows]


def queue(store: Store) -> list[int]:
    """The accounts that asked for a place and are not invited, the first one first."""
    rows = store.all(
        "SELECT user_id FROM waitlist WHERE invited_ms IS NULL "
        f"AND user_id NOT IN ({_HELD}) ORDER BY joined_ms, user_id"
    )
    return [r["user_id"] for r in rows]
