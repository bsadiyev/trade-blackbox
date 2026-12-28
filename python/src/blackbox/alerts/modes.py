"""The mode of the rules (D179): for how long the trader gives themself their word. Flexible: any
rule can be changed at any time. Steady: a looser rule waits until tomorrow, which is the settings
lock (D38, D105); `[lock] enabled` in `alerts.toml` keeps the choice, and only `mode_of` and
`lock_of` translate between the two. The pages know a mode by its id and take its words from here.

An edit is answered with `when`, from when it counts, and the page shows the same answer on the
rule, in the list of changes and on the button: "now", "tomorrow", "pause" (from the next pause),
"session" (from the next session), "ends" (the save ends the day), "stays" (Steady goes on),
and "" in the demo, where nothing is in force. The numbers of the day come from what the session
screen and the alert file say (`Today`), so the answer and the alerts do not disagree.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from ..accounts import ENV_NAMES
from ..breaks import BreakCount, rules_on
from ..session import carried_sessions
from .engine import EPS, TEMPLATES, RuleSpec
from .lock import apply_lock
from .params import FREE, compare
from .plan import merge
from .rules import session_start
from .settings import Settings
from .words import rule_title

FLEXIBLE, STEADY = "flexible", "steady"
NAMES = {FLEXIBLE: "Flexible", STEADY: "Steady"}
MARK_RULE = "after_violations"
TOMORROW = "{tomorrow}"  # the page puts the time on the trader's clock beside the word
_LIMITS = ("daily_limit", "state_limit", "session_deadline")


def mode_of(s: Settings) -> str:
    return STEADY if s.locked else FLEXIBLE


def lock_of(mode: str) -> dict[str, bool]:
    return {"enabled": mode != FLEXIBLE}


MODE_CHANGE = {True: "Flexible → Steady", False: "Steady → Flexible"}


def _count(s: Settings) -> int:
    return rules_on((r.template, r.settings) for r in s.rules)


# --------------------------------------------------------------------------- the day so far


@dataclass
class Account:
    name: str
    trades: int
    losses: int
    loss_usd: float
    loss_r: float
    first_ms: float | None
    told: Counter[str] = field(default_factory=Counter)


@dataclass
class Today:
    """What the day already has, as the alerts count it."""

    now: float
    accounts: list[Account]
    breaks: int
    over: set[str]  # the rules that ended the day, or its session, on any account
    closed: bool  # over, whoever ended it
    pauses: dict[str, dict]  # rule with a pause that runs now -> the settings it began with
    carried: bool  # a session that began the day before goes on (D93)
    kept: dict[str, dict]  # the settings the day runs with, by rule, without the plan
    plan: dict[str, Any]
    open: int = 0  # positions held now


def today(
    view: dict[str, Any], rows: list[dict] | None, plan: dict | None, closed: bool, now: float
) -> Today:
    """view: the day view of the session screen; rows: the lines of the day's alert file; plan: the
    day plan in force; closed: whether the trader or a limit ended the day; now: server time."""
    kept: dict[str, dict] = {}
    planned: dict[str, dict] = {}
    count, told = BreakCount(), {}
    over: set[str] = set()
    pauses: dict[str, tuple[float, dict]] = {}
    for row in rows or []:
        kind = row.get("type")
        if kind == "config":  # one config per file; a new one starts over
            count, told, over, pauses = BreakCount(), {}, set(), {}
        if kind in ("config", "settings"):
            kept = {n: r.get("params") or {} for n, r in (row.get("rules") or {}).items()}
            planned = {}  # the line of the plan follows
        elif kind == "plan":
            planned = row.get("rules") if isinstance(row.get("rules"), dict) else {}
        env, name = row.get("env"), row.get("rule")
        if kind != "alert" or (env and ENV_NAMES.get(env, env.capitalize()) != view.get("env")):
            continue
        at, code, data = _ms(row.get("time_utc")), row.get("code"), row.get("data") or {}
        params = {**kept.get(name, {}), **planned.get(name, {})}
        if "dashboard" in params.get("channels", []):  # as the session screen counts them
            count.add({**row, "time_ms": at})
        told.setdefault(row.get("account"), Counter())[code] += 1
        ended = row.get("severity") == "limit" or data.get("count") == "breaks"
        if code in _LIMITS and ended and not data.get("carried"):
            over.add(name)
        sec = data.get("countdown_sec")
        if isinstance(sec, int | float) and at + sec * 1000 > now:
            if name not in pauses or pauses[name][0] < at + sec * 1000:
                pauses[name] = at + sec * 1000, params
    accounts = []
    for acc in view.get("accounts") or []:
        mine = [
            t for t in view["trades"]
            if t["account"] == acc["no"] and t["entry_known"] and not t.get("carried")
        ]  # fmt: skip
        done = [t for t in mine if not t["open"]]
        usd = [t["result_usd_net"] or 0.0 for t in done]
        in_r = [t["result_r"] or 0.0 for t in done]
        for t in view["trades"]:  # held over midnight: the part of its result made since (D168)
            part = (t.get("since_midnight") or {}).get("usd")
            if t["account"] == acc["no"] and part is not None:
                usd.append(part)
                in_r.append(part / t["initial_risk_usd"] if t["initial_risk_usd"] else 0.0)
        accounts.append(
            Account(
                acc["name"],
                len(mine),
                sum(t["outcome"] == "loss" for t in done),
                -sum(usd),
                -sum(in_r),
                min((t["entry_ms"] for t in mine), default=None),
                told.get(acc["no"], Counter()),
            )
        )
    return Today(
        now,
        accounts,
        count.count,
        over,
        closed or bool(over),
        {name: params for name, (_, params) in pauses.items()},
        bool(carried_sessions(view)),
        kept,
        plan or {},
        len(view.get("positions") or []),
    )


def _ms(stamp: Any) -> float:
    from .live import _ms as read

    return read(stamp) or 0.0


@dataclass(frozen=True)
class Passed:
    """A limit of the day beside what the day has."""

    used: float
    have: str  # "You already have 4 trades today"
    limit: str  # "a limit of 3"
    over: bool


def passed(spec: RuleSpec, day: Today) -> Passed | None:
    """What the day has of the thing `spec` limits, the most of any account; None: nothing yet, or
    the rule ends no day."""
    p, kind = spec.settings, spec.template
    if kind == "daily_limit" and p["count"] == "breaks":
        n = day.breaks
        return _said(n, _n(n, "rule break"), max(1, p["max"]), f"{p['max']:g}") if n else None
    if not day.accounts or p.get("severity") != "limit":
        return None
    if kind == "daily_limit":
        name = p["count"]  # the field of `Account` has the same name
        acc = max(day.accounts, key=lambda a: getattr(a, name))
        used = getattr(acc, name)
        if used <= EPS:
            return None
        where, most = _where(acc, day), f"{p['max']:g}"
        if name == "trades":
            return _said(used, _n(used, "trade"), p["max"], most, where)
        if name == "losses":
            return _said(used, _n(used, "losing trade"), p["max"], most, where)
        if name == "loss_usd":
            return _said(used, f"${used:,.2f}".removesuffix(".00"), p["max"], f"${most}", where, 1)
        return _said(used, f"{used:.2f}R", p["max"], f"{most}R", where, 1)
    if kind == "state_counter":
        acc = max(day.accounts, key=lambda a: sum(a.told[c] for c in p["counts"]))
        used = sum(acc.told[c] for c in p["counts"])
        text = _n(used, "alert") + (" that count" if used != 1 else " that counts")
        return (
            _said(used, text, p["threshold"], str(p["threshold"]), _where(acc, day))
            if used else None
        )  # fmt: skip
    if kind == "session_deadline":
        return _session(spec, day)
    return None


def _session(spec: RuleSpec, day: Today) -> Passed | None:
    p = spec.settings
    best: tuple[float, Account] | None = None
    for a in day.accounts:
        if a.first_ms is None:
            continue
        begin = a.first_ms if p["mode"] == "first_fill" else session_start(p, a.first_ms, None)
        if best is None or day.now - begin > best[0]:
            best = day.now - begin, a
    if best is None or best[0] < 60_000 or (day.carried and p["mode"] == "first_fill"):
        return None  # yesterday's session ends by itself, and not the day (D93)
    used = best[0] / 60_000
    have = f"Your session has been running for {int(used)} min{_where(best[1], day)}"
    return Passed(used, have, f"a length of {p['minutes']} min", used >= p["minutes"])


def _said(
    used: float, what: str, most: float, limit: str, where: str = "", down: int = 0
) -> Passed:
    have = f"You are already down {what} today" if down else f"You already have {what} today"
    return Passed(used, have + where, f"a limit of {limit}", used >= most - EPS)


def _where(a: Account, day: Today) -> str:
    return f" on {a.name}" if len(day.accounts) > 1 else ""


def _n(n: float, what: str) -> str:
    return f"{n:g} {what}" + ("" if n == 1 else "s")


def _planned(rules: Iterable[RuleSpec], locked: bool, day: Today) -> list[RuleSpec]:
    """The rules that are on, with the day plan over them, as the alerts run them."""
    on = [r for r in rules if r.settings["enabled"]]
    return merge(on, day.plan.get("rules"), day.plan.get("start"), locked)[0]


def mark_used(
    rows: list[dict[str, Any]], ceiling: list[RuleSpec], locked: bool, day: Today | None
) -> None:
    """Puts what the day has beside the numbers of the plan page that can end the day: `used` and
    `have`. A number at or below it ends the day at the save (D156)."""
    if day is None or day.closed:
        return
    specs = {s.name: s for s in _planned(ceiling, locked, day)}
    for i in (i for row in rows for i in row["inputs"]):
        spec = specs.get(i["rule"])
        if spec is None or i["param"] not in ("max", "minutes"):
            continue
        if found := passed(spec, day):
            i |= {"used": found.used, "have": found.have}


# --------------------------------------------------------------------------- the answer to an edit


@dataclass(frozen=True)
class Moment:
    """Where and when the rules are changed. `site`: saved rules apply at once; on the PC, at the
    next start of the recorder. `demo`: nothing is in force."""

    site: bool
    demo: bool
    traded: bool  # ever: from the first trade on Steady holds (D140)
    recorded: bool  # today has settings in force already

    @property
    def soon(self) -> str:
        return "at once" if self.site else "at the next start"


def _pause_changes(rule: RuleSpec, old: dict, new: dict) -> bool:
    """Whether a pause that begins later is another one than `old` gave: a pause keeps its own
    numbers to its end. Of the risk per trade only its length: the risk itself counts at once."""
    if rule.template == "size_vs_base":
        return old.get("pause_sec") != new.get("pause_sec")
    keys = [p.name for p in TEMPLATES[rule.template].schema() if p.name != "channels"]
    return any(old.get(k) != new.get(k) for k in keys)


def _table(s: Settings) -> dict[str, RuleSpec]:
    return {r.name: r for r in s.rules}


def _touched(old: RuleSpec | None, new: RuleSpec | None) -> bool:
    """Whether the rule judges in another way: not only its sound or its places changed."""
    if old is None or new is None or old.template != new.template:
        return True
    a, b = old.settings, new.settings
    return any(
        p.name != "channels" and a[p.name] != b[p.name] and compare(p, a[p.name], b[p.name]) != FREE
        for p in TEMPLATES[new.template].schema()
    )


def answer(
    edits: list[dict[str, Any]],
    before: Settings,
    after: Settings,
    new: Settings,
    first: bool,
    at: Moment,
    day: Today | None,
) -> list[dict[str, Any]]:
    """Gives every edit its `when` and returns what the trader should know before the save.
    before, after: the settings in force before and after it; new: as posted."""
    notes: list[dict[str, Any]] = []

    def note(head: str, text: str, limit: bool = False) -> None:
        said = {"head": head, "text": text, "limit": limit}
        if said not in notes:
            notes.append(said)

    was, now = _table(before), _table(after)
    ends = {} if day is None or first or not at.traded else _ends(before, after, day)
    told = set()
    would: set[str | None] = set()
    if at.demo and before.locked:
        changes = apply_lock(before, new)[1]
        would = {c["rule"] for c in changes if not c["applied"] and not c.get("section")}
    for e in edits:
        rule = e["rule"]
        if e.get("section") == "lock":
            _mode_edit(e, before, after, new, first, at, note)
            continue
        if at.demo:
            e["when"] = ""
            if rule in would:
                e["would"] = True  # Steady would hold it until tomorrow
            continue
        e["when"] = "tomorrow" if e["waits"] else "now"
        if rule is None or e["param"] == "channels" or day is None or first:
            continue  # where a rule is heard changes at once, or with its rule when Steady holds it
        touched = _touched(was.get(rule), now.get(rule))
        if rule in day.over and (touched or e["waits"]):
            if now.get(rule, was.get(rule)).template == "session_deadline":
                e["when"] = e["when"] if e["waits"] else "session"
                text = f"It stays over until {TOMORROW}. The change counts from the next session."
                note("Today's session is over.", text)
            else:
                e["when"] = "tomorrow"
                note(
                    "Today is over.", f"It stays over until {TOMORROW}, whatever the limit is now."
                )
        elif e["waits"] or not touched:
            continue
        elif rule in ends:
            e["when"] = "ends"
            told.add(rule)
            _tell_end(note, ends[rule], at, day)
        elif (
            at.site and rule in day.pauses and was[rule].settings["enabled"]
            and (was[rule].template != "size_vs_base" or e["param"] == "pause_sec")
        ):  # fmt: skip
            e["when"] = "pause"
            note(
                "A pause is running.",
                "It runs to its end with its own numbers. The change counts from the next pause.",
            )
    # back in Steady the plan may not be looser than the rules any more: that can end the day too
    lock = next((e for e in edits if e.get("section") == "lock"), None)
    if lock is not None and (rest := [ends[name] for name in ends if name not in told]):
        lock["when"] = "ends"
        _tell_end(note, rest[0], at, day)
    return notes


def not_read(edits: list[dict[str, Any]], new: Settings) -> list[dict[str, Any]]:
    """The note when the day could not be read and a limit set now may be passed already."""
    rules = _table(new)
    asked = any(
        e["when"] == "now" and e["rule"] in rules and rules[e["rule"]].settings["enabled"]
        and rules[e["rule"]].template in ("daily_limit", "session_deadline", "state_counter")
        for e in edits
    )  # fmt: skip
    text = (
        f"If you have already passed this limit, your day is over when you save, until {TOMORROW}."
    )
    head = "What your day has so far could not be read."
    return [{"head": head, "text": text, "limit": False}] if asked else []


def _ends(before: Settings, after: Settings, day: Today) -> dict[str, Passed]:
    """The limits the day has passed by `after` and had not by `before`: reached with the save."""
    if day.closed:
        return {}
    had = {
        s.name
        for s in _planned(before.rules, before.locked, day)
        if (f := passed(s, day)) and f.over
    }
    return {
        s.name: f
        for s in _planned(after.rules, after.locked, day)
        if s.name not in had and (f := passed(s, day)) and f.over
    }


def _tell_end(note, found: Passed, at: Moment, day: Today) -> None:
    when = "when you save" if at.site else "from the next start"
    still = f" You can still close your open position{'s' * (day.open > 1)}." if day.open else ""
    note(
        f"{found.have}.",
        f"With {found.limit} your day is over {when}, until {TOMORROW}. "
        f"Taking the limit off again does not open it.{still}",
        True,
    )


def _mode_edit(e, before: Settings, after: Settings, new: Settings, first, at: Moment, note):
    steady = new.locked
    stays = not at.demo and not first and before.locked and steady
    e["text"] = "Steady stays" if stays else MODE_CHANGE[steady]
    e["when"] = "" if at.demo else "tomorrow" if e["waits"] else "stays" if stays else "now"
    if at.demo:
        note(
            "",
            "On your own account a looser rule then waits until tomorrow."
            if steady else "On your own account every change then applies at once.",
        )  # fmt: skip
    elif stays:
        waits = any(
            r.name not in (now := _table(after)) or now[r.name].settings != r.settings
            for r in new.rules
        )
        also = " A looser rule you saved for tomorrow still starts tomorrow." if waits else ""
        note("", "Flexible does not start tomorrow." + also)
    elif e["waits"]:
        text = "Steady holds as before. Your rules and numbers stay as they are."
        note("", f"Until {TOMORROW}, {text}")
    elif not steady:
        note("", f"Every change then applies {at.soon}, even at your worst moment.")
    elif not at.traded:
        text = f"Until then every change applies {at.soon}."
        note("", f"From your first trade a looser rule waits until tomorrow. {text}")
    else:
        since = "now on" if at.site else "the next start"
        text = f"a looser rule waits until {TOMORROW}. Going back to Flexible waits too."
        note("", f"From {since} {text}")


def waiting(changes: list[dict], effective: Settings, at: Moment, day: Today | None) -> list[dict]:
    """The saved rules that do not judge yet, each with its `when`. rule None: the bands."""
    out = [
        {"rule": c["rule"], "when": "tomorrow"}
        for c in changes if not c["applied"] and not c.get("section")
    ]  # fmt: skip
    if day is None or not at.recorded:
        return out
    held = {w["rule"] for w in out}
    for spec in effective.rules:
        kept = day.kept.get(spec.name)
        if spec.name in held:
            continue
        if spec.name in day.over and kept is not None:
            old = RuleSpec(spec.name, spec.template, {**spec.settings, **kept}, "")
            if _touched(old, spec):
                session = spec.template == "session_deadline"
                out.append({"rule": spec.name, "when": "session" if session else "tomorrow"})
        elif at.site and spec.name in day.pauses:
            planned = _planned([spec], effective.locked, day)
            new = planned[0].settings if planned else spec.settings
            if _pause_changes(spec, day.pauses[spec.name], new):
                out.append({"rule": spec.name, "when": "pause"})
    return out


def saved_words(edits: list[dict], new: Settings, at: Moment) -> str:
    """What the page says after a save."""
    if any(e["when"] == "ends" for e in edits):
        when = "now" if at.site else "from the next start"
        return f"Saved. Your day is over {when}, until {TOMORROW}."
    if len(edits) == 1 and edits[0].get("section") == "lock":
        e = edits[0]
        if at.demo:
            return f"Saved: {e['text']}."
        if e["when"] == "stays":
            return "Saved. Steady stays."
        if e["when"] == "tomorrow":
            return f"Saved. Flexible from {TOMORROW}."
        if not at.site:
            return f"Saved. {NAMES[mode_of(new)]} from the next start."
        if not new.locked:
            return "Saved. Flexible from now on."
        return "Saved. Steady holds from " + ("now on." if at.traded else "your first trade.")
    if at.demo:
        return "Saved. Replay the day to see what changes."
    return "" if at.site else "Saved. It applies at the next start."


# --------------------------------------------------------------------------- the words of a mode


def sign(locked: bool, saved: Settings, at: Moment, on: int) -> dict[str, Any]:
    """The mode as every screen shows it: `name` and `term`, for how long it holds, and `text`.
    locked: in force today; saved: what the file has, which may wait for tomorrow; on: the number
    of rules that are on. `timed`: the time left until tomorrow belongs beside it; `stay`: a
    change to Flexible waits and can be taken back."""
    if at.demo:
        steady = saved.locked
        text = (
            "On your own account a looser rule waits until tomorrow."
            if steady else "On your own account every change applies at once too."
        )  # fmt: skip
        term = "nothing waits in the demo" if steady else "change any time"
        return _sign(mode_of(saved), term, text)
    if not locked:
        text = f"Every change applies {at.soon}, a looser one too. It goes on the day's record."
        return _sign(FLEXIBLE, "change any time", text)
    if not saved.locked:
        text = f"Until then a looser rule waits. A stricter one applies {at.soon}."
        return _sign(STEADY, "until tomorrow, then Flexible", text, timed=True, stay=True)
    waits = "a looser rule waits until tomorrow."
    if not at.traded:
        text = f"Until then every change applies {at.soon}. After it {waits}"
        return _sign(STEADY, "holds from your first trade", text)
    if not at.recorded:
        text = f"Nothing is recorded yet today, so every change applies {at.soon}. After that "
        return _sign(STEADY, "holds from today's first start", text + waits)
    if not on:
        text = "No rule is on, so Steady has nothing to hold yet."
        return _sign(STEADY, "holds until tomorrow", text)
    text = f"A stricter rule applies {at.soon}. A looser one waits until tomorrow."
    return _sign(STEADY, "holds until tomorrow", text, timed=True)


def _sign(mode: str, term: str, text: str, timed: bool = False, stay: bool = False) -> dict:
    return {
        "id": mode, "name": NAMES[mode], "term": term, "text": text, "timed": timed, "stay": stay
    }  # fmt: skip


# under the two cards of the first step (D187)
SAME = (
    "Both record and count the same way, and the day report lists every change you make. "
    "You can switch later, in Rules under Mode."
)


# one change of a rule, and under each mode what comes of it: the start page and the Guide (D196)
EXAMPLE = "After a trade you raise your max loss per day from $300 to $400:"


def cards(at: Moment) -> list[dict[str, str]]:
    """The modes to choose from. The page draws as many as there are. `door` and `says`: what a new
    trader reads on the first step (D187), `text` what stands in the section Mode, `then` what comes
    of `example`."""
    if at.demo:
        flexible = "On your own account a stricter and a looser rule apply at once."
        steady = (
            "On your own account a stricter rule applies at once, a looser one waits until "
            "tomorrow."
        )
    else:
        flexible = f"A stricter and a looser rule apply {at.soon}, even at your worst moment."
        steady = f"A stricter rule applies {at.soon}. A looser one waits until {TOMORROW}."
        if not at.traded:
            steady = (
                f"It starts with your first trade. From then on a stricter rule applies {at.soon}, "
                "a looser one waits until tomorrow."
            )
        elif not at.recorded:
            steady = (
                "It starts when you start recording today. Until then you can change any rule. "
                f"After that a looser one waits until {TOMORROW}."
            )
    soon = "at once" if at.demo else at.soon
    since = "From now on" if at.site else "From the next start on,"
    since = since if at.traded else "From your first trade on,"
    looser = "from now on" if at.site or at.demo else "from the next start"  # the demo is a page
    return [
        {
            "id": FLEXIBLE,
            "name": NAMES[FLEXIBLE],
            "term": "Change any time",
            "text": flexible,
            "door": "Show me how I trade",
            "says": "Change any rule whenever you want, even at your worst moment. "
            f"It counts {soon}.",
            "example": EXAMPLE,
            "then": f"$400 {looser}",
        },
        {
            "id": STEADY,
            "name": NAMES[STEADY],
            "term": "Holds until tomorrow",
            "text": steady,
            "door": "Hold me to what I set",
            "says": f"{since} a rule can get stricter today, looser only from tomorrow. "
            "It holds the rules, not your entries: you can still place any trade.",
            "example": EXAMPLE,
            "then": "$400 from tomorrow, today:\u00a0$300",
        },
    ]


def every_mode(at: Moment) -> list[str]:
    """What no mode changes."""
    out = [
        "The tool only warns: you can still place a trade.",
        "A rule that is on works in full. An entry against it is a rule break.",
        "A day that is over stays over until tomorrow. A pause that has begun runs to its end.",
    ]
    if at.demo:
        return ["In the demo nothing waits, so that you can try any rule.", *out]
    mark = f"a looser “{rule_title(MARK_RULE)}”"
    waits = (
        f"two things always wait until tomorrow: the result bands and {mark}."
        if at.site
        else f"three things always wait until tomorrow: the result bands, {mark} and turning off "
        "the second recipient."
    )
    return [*out, "Every change goes on the day's record.", f"Once you have traded, {waits}"]


def renamed(locked: bool, saved: Settings) -> list[str]:
    """Said once to those who knew the switch: its first sentence and the rest."""
    yours = "on, so you are in Steady" if locked else "off, so you are in Flexible"
    kept = "your rules and numbers are as you left them"
    text = f"Nothing changed: {kept if _count(saved) else 'no rule is on, as before'}. "
    text += "You can change it in the section Mode."
    if locked and not saved.locked:
        text += " Flexible starts tomorrow, as you chose."
    return [f"The “Settings lock” switch is now a choice of mode. Yours was {yours}.", text]


def session_sign(
    view: dict[str, Any], saved: Settings, traded: bool, *, site: bool = True, demo: bool = False
) -> dict[str, Any] | None:
    """The sign for the session screen; None with no rule on: there is nothing a mode could hold."""
    if not (view.get("rules") or {}).get("on"):
        return None
    at = Moment(site, demo, traded, recorded=True)
    return sign(view["settings"]["locked"], saved, at, 1)
