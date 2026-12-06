"""NYSE trading calendar and market hours.

Holidays are computed from exchange rules (fixed dates with Sat->Fri / Sun->Mon
observance, floating Mondays/Thursdays, Good Friday via computus) plus a small
set of special closures. Times are true America/New_York wall-clock (DST-safe):
regular session 9:30-16:00 ET. Early closes (day after Thanksgiving etc.) are
not modeled; those days trade the full session here.

Sessions (23/5, from Sunday 2026-12-06 21:00 ET, when Nasdaq and NYSE Arca
add an overnight session; the main NYSE floor keeps 9:30-16:00):

  overnight  21:00-04:00  belongs to the NEXT trading day; none before a
                          weekend or holiday (no Friday/Saturday night, and
                          none on the eve of a closed weekday)
  pre        04:00-09:30  trading days
  regular    09:30-16:00  trading days: the official close stays 16:00
  post       16:00-20:00  trading days
  (pause)    20:00-21:00

Only exchange-listed equities and ETFs trade outside `regular`, and only by
limit order. Mutual funds still price once, at the 16:00 NAV; options still
trade 9:30-16:00. "Market open" in this module (is_market_open,
next_market_open, market_close_at) keeps meaning the regular session, which is
what market orders, fund NAVs, options and recurring buys run on.
"""

from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
OPEN_T = time(9, 30)
CLOSE_T = time(16, 0)
EXT_OPEN_T = time(4, 0)     # pre-market / Nasdaq day session start
EXT_CLOSE_T = time(20, 0)   # post-market / Nasdaq day session end
OVERNIGHT_OPEN_T = time(21, 0)
# First overnight session ever offered: Sunday night into Monday 2026-12-07.
OVERNIGHT_START = datetime(2026, 12, 6, 21, 0, tzinfo=ET)
MF_FILL_DELAY = timedelta(minutes=45)  # NAV fills post shortly after the close

# Unscheduled full-day closures within the platform's data range (2015+)
EXTRA_CLOSURES = {
    date(2018, 12, 5),  # G.H.W. Bush national day of mourning
    date(2025, 1, 9),   # J. Carter national day of mourning
}


def _easter(year: int) -> date:
    """Gregorian Easter Sunday (anonymous computus)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 19 * l) // 433
    month = (h + l - 7 * m + 90) // 25
    day = (h + l - 7 * m + 33 * month + 19) % 32
    return date(year, month, day)


def _observed(d: date) -> date | None:
    if d.weekday() == 5:  # Saturday -> Friday before
        return d - timedelta(days=1)
    if d.weekday() == 6:  # Sunday -> Monday after
        return d + timedelta(days=1)
    return d


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    d = date(year, month, 1)
    offset = (weekday - d.weekday()) % 7
    return d + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    d = date(year, month, 28)
    while d.month == month:
        d += timedelta(days=1)
    d -= timedelta(days=1)
    while d.weekday() != weekday:
        d -= timedelta(days=1)
    return d


@lru_cache(maxsize=64)
def holidays(year: int) -> frozenset[date]:
    hs: set[date] = set()
    ny = _observed(date(year, 1, 1))
    # New Year's on a Saturday is not observed the prior Friday by NYSE
    if ny is not None and ny.year == year:
        hs.add(ny)
    hs.add(_nth_weekday(year, 1, 0, 3))    # MLK Day
    hs.add(_nth_weekday(year, 2, 0, 3))    # Washington's Birthday
    hs.add(_easter(year) - timedelta(days=2))  # Good Friday
    hs.add(_last_weekday(year, 5, 0))      # Memorial Day
    if year >= 2022:
        j = _observed(date(year, 6, 19))   # Juneteenth
        if j:
            hs.add(j)
    i = _observed(date(year, 7, 4))
    if i:
        hs.add(i)
    hs.add(_nth_weekday(year, 9, 0, 1))    # Labor Day
    hs.add(_nth_weekday(year, 11, 3, 4))   # Thanksgiving
    x = _observed(date(year, 12, 25))
    if x:
        hs.add(x)
    hs |= {d for d in EXTRA_CLOSURES if d.year == year}
    return frozenset(hs)


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in holidays(d.year)


def market_open_at(d: date) -> datetime:
    return datetime.combine(d, OPEN_T, tzinfo=ET).astimezone(timezone.utc)


def market_close_at(d: date) -> datetime:
    return datetime.combine(d, CLOSE_T, tzinfo=ET).astimezone(timezone.utc)


def is_market_open(now: datetime) -> bool:
    d = now.astimezone(ET).date()
    return is_trading_day(d) and market_open_at(d) <= now < market_close_at(d)


def _at(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=ET).astimezone(timezone.utc)


def _overnight_window(d: date) -> tuple[datetime, datetime] | None:
    """The overnight session starting at 21:00 ET on calendar day `d`, if one
    is held: it trades for the next calendar day, so that day must be a
    trading day, and the 23/5 launch must have happened."""
    nxt = d + timedelta(days=1)
    start = _at(d, OVERNIGHT_OPEN_T)
    if not is_trading_day(nxt) or start < OVERNIGHT_START:
        return None
    return start, _at(nxt, EXT_OPEN_T)


def session_at(now: datetime) -> str:
    """Which US equity session is trading at `now`: "regular", "pre", "post",
    "overnight" or "closed"."""
    d = now.astimezone(ET).date()
    for od in (d - timedelta(days=1), d):
        w = _overnight_window(od)
        if w and w[0] <= now < w[1]:
            return "overnight"
    if not is_trading_day(d):
        return "closed"
    if market_open_at(d) <= now < market_close_at(d):
        return "regular"
    if _at(d, EXT_OPEN_T) <= now < market_open_at(d):
        return "pre"
    if market_close_at(d) <= now < _at(d, EXT_CLOSE_T):
        return "post"
    return "closed"


def trade_date_for(now: datetime) -> date:
    """Trade date of an equity fill at `now`: the ET calendar date, except an
    overnight-session fill, which belongs to the trading day it opens into."""
    d = now.astimezone(ET).date()
    if session_at(now) == "overnight" and now.astimezone(ET).time() >= OVERNIGHT_OPEN_T:
        return next_trading_day(d + timedelta(days=1))
    return d


def is_equity_session_open(now: datetime) -> bool:
    """Any session in which exchange-listed equities/ETFs trade (limit orders
    outside the regular session)."""
    return session_at(now) != "closed"


def next_equity_session_open(now: datetime) -> datetime:
    """Start of the first equity session (any kind) strictly after `now`."""
    d = now.astimezone(ET).date()
    for _ in range(15):
        cands = []
        w = _overnight_window(d)
        if w:
            cands.append(w[0])
        if is_trading_day(d):
            cands += [_at(d, EXT_OPEN_T), market_open_at(d), market_close_at(d)]
        for c in sorted(cands):
            if c > now:
                return c
        d += timedelta(days=1)
    return next_market_open(now)


def next_trading_day(d: date) -> date:
    while not is_trading_day(d):
        d += timedelta(days=1)
    return d


def next_market_open(now: datetime) -> datetime:
    """First session open strictly after `now`."""
    d = now.astimezone(ET).date()
    while True:
        if is_trading_day(d) and market_open_at(d) > now:
            return market_open_at(d)
        d += timedelta(days=1)


def next_market_close(now: datetime) -> datetime:
    d = now.astimezone(ET).date()
    while True:
        if is_trading_day(d) and market_close_at(d) > now:
            return market_close_at(d)
        d += timedelta(days=1)


def nav_date_for(now: datetime) -> date:
    """The trading day whose closing NAV a mutual-fund order placed at `now`
    receives: today if before the 4:00 PM ET cutoff on a trading day, else the
    next trading day (standard forward pricing)."""
    d = now.astimezone(ET).date()
    if is_trading_day(d) and now < market_close_at(d):
        return d
    return next_trading_day(d + timedelta(days=1))


def mf_fill_time(nav_date: date) -> datetime:
    return market_close_at(nav_date) + MF_FILL_DELAY


# How long after the close fund NAVs keep landing. Equities stop moving at the
# bell, but a mutual fund's price for the day is not published until hours
# later, so a portfolio holding funds is genuinely still changing after 4 PM.
NAV_SETTLING = timedelta(hours=4)


def refresh_cadence(now: datetime, base_seconds: int,
                    enforce_hours: bool = True,
                    extended: bool = False) -> tuple[int, str]:
    """How often the UI should re-price right now, and why.

    The policy lives here rather than in the browser because this is where the
    calendar is. There are four regimes:

      open   — prices are moving; re-price at the configured cadence.
      nav    — the session is over but fund NAVs are still posting, so the
               value of a portfolio can still change. Poll, but slowly.
      extended — pre/post/overnight equity trading (when `extended` is on):
               equity prices move, thinly; poll at 5x the cadence.
      closed — nothing can change until the next open. Do not poll at all:
               a request whose answer is knowably identical to the last one is
               exactly the request not worth making, and the market is shut for
               81% of the week (about 30% once extended sessions
               count).

    Returns (seconds, reason); 0 seconds means "do not poll".
    """
    if base_seconds <= 0:
        return 0, "off"
    if not enforce_hours:
        # sandbox mode fills at the latest price around the clock, so the
        # displayed price is always live
        return base_seconds, "open"
    if is_market_open(now):
        return base_seconds, "open"
    d = now.astimezone(ET).date()
    if is_trading_day(d):
        close = market_close_at(d)
        if close <= now < close + NAV_SETTLING:
            if not (extended and is_equity_session_open(now)):
                return base_seconds * 10, "nav"
    if extended and is_equity_session_open(now):
        return base_seconds * 5, "extended"
    return 0, "closed"
