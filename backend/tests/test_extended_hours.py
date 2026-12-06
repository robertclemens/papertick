"""23/5 sessions: calendar boundaries and which orders may fill outside 9:30-16:00.

December times are EST (UTC-5). The overnight session launches Sunday
2026-12-06 21:00 ET.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.models import OrderSide, OrderSource, OrderStatus, OrderType, QuantityType
from app.schemas import OrderCreateIn
from app.services import market_calendar as cal
from app.services import trading
from app.services.market_data import Quote, _parse_ts


def et(y, m, d, hh, mm=0):
    """Wall-clock EST (December) -> aware UTC."""
    return datetime(y, m, d, hh, mm, tzinfo=timezone.utc) + timedelta(hours=5)


# ---------------------------------------------------------------- calendar

@pytest.mark.parametrize("when,session", [
    (et(2026, 12, 3, 22), "closed"),      # Thu night before launch: no overnight yet
    (et(2026, 12, 4, 19), "post"),        # pre/post exist before launch
    (et(2026, 12, 6, 20, 59), "closed"),  # Sunday, one minute before launch
    (et(2026, 12, 6, 21), "overnight"),   # launch: Sunday night into Monday
    (et(2026, 12, 7, 3, 59), "overnight"),
    (et(2026, 12, 7, 4), "pre"),
    (et(2026, 12, 7, 9, 29), "pre"),
    (et(2026, 12, 7, 9, 30), "regular"),
    (et(2026, 12, 7, 15, 59), "regular"),
    (et(2026, 12, 7, 16), "post"),
    (et(2026, 12, 7, 19, 59), "post"),
    (et(2026, 12, 7, 20), "closed"),      # nightly pause
    (et(2026, 12, 7, 20, 59), "closed"),
    (et(2026, 12, 7, 21), "overnight"),   # Monday night into Tuesday
    (et(2026, 12, 11, 21), "closed"),     # Friday night: no session into Saturday
    (et(2026, 12, 12, 12), "closed"),     # Saturday
    (et(2026, 12, 24, 21), "closed"),     # eve of Christmas: no session into a holiday
    (et(2026, 12, 25, 5), "closed"),      # Christmas pre-market
    (et(2026, 12, 25, 21), "closed"),     # Friday
    (et(2026, 12, 27, 21), "overnight"),  # Sunday into Monday 12-28
])
def test_session_at(when, session):
    assert cal.session_at(when) == session


def test_regular_session_meaning_is_unchanged():
    # market orders, fund NAVs and options still key off 9:30-16:00
    assert not cal.is_market_open(et(2026, 12, 7, 22))
    assert cal.next_market_open(et(2026, 12, 7, 22)) == et(2026, 12, 8, 9, 30)
    assert cal.nav_date_for(et(2026, 12, 7, 22)) == date(2026, 12, 8)
    assert cal.market_close_at(date(2026, 12, 7)) == et(2026, 12, 7, 16)


def test_trade_date_for():
    assert cal.trade_date_for(et(2026, 12, 6, 22)) == date(2026, 12, 7)   # Sun night -> Mon
    assert cal.trade_date_for(et(2026, 12, 7, 2)) == date(2026, 12, 7)    # after midnight
    assert cal.trade_date_for(et(2026, 12, 7, 19, 30)) == date(2026, 12, 7)  # post, 00:30 UTC next day
    assert cal.trade_date_for(et(2026, 12, 7, 23)) == date(2026, 12, 8)


def test_next_equity_session_open():
    assert cal.next_equity_session_open(et(2026, 12, 5, 12)) == et(2026, 12, 6, 21)
    assert cal.next_equity_session_open(et(2026, 12, 7, 20, 15)) == et(2026, 12, 7, 21)
    assert cal.next_equity_session_open(et(2026, 12, 11, 20, 30)) == et(2026, 12, 13, 21)
    assert cal.next_equity_session_open(et(2026, 12, 7, 5)) == et(2026, 12, 7, 9, 30)


def test_refresh_cadence_extended():
    night = et(2026, 12, 7, 22)
    assert cal.refresh_cadence(night, 60, True) == (0, "closed")
    assert cal.refresh_cadence(night, 60, True, extended=True) == (300, "extended")
    post = et(2026, 12, 7, 17)
    assert cal.refresh_cadence(post, 60, True) == (600, "nav")
    assert cal.refresh_cadence(post, 60, True, extended=True) == (300, "extended")
    pause = et(2026, 12, 7, 20, 30)  # nightly pause; NAV settling ended at 20:00
    assert cal.refresh_cadence(pause, 60, True, extended=True) == (0, "closed")


def test_parse_ts():
    want = datetime(2026, 12, 7, 3, 0, 1, 123456, tzinfo=timezone.utc)
    assert _parse_ts("2026-12-07T03:00:01.123456789Z") == want
    assert _parse_ts(int(want.timestamp() * 1e9)).replace(microsecond=0) == want.replace(microsecond=0)
    assert _parse_ts(want.isoformat()) == want
    assert _parse_ts("garbage") is None and _parse_ts(None) is None and _parse_ts(-5) is None


# ---------------------------------------------------------------- order routing

NIGHT = et(2026, 12, 7, 22)  # Monday overnight session (trade date Tue 12-08)


def _limit_buy(account_id):
    return OrderCreateIn(account_id=account_id, ticker="VOO", side=OrderSide.BUY,
                         order_type=OrderType.LIMIT, quantity_type=QuantityType.DOLLARS,
                         quantity=Decimal("500"), limit_price=Decimal("100000"))


def _stub_quote(monkeypatch, trade_at, calls=None):
    def q(ticker):
        if calls is not None:
            calls.append(ticker)
        return Quote(ticker=ticker, price=Decimal("500"), prev_close=Decimal("499"),
                     as_of=NIGHT, provider="test", trade_at=trade_at)
    monkeypatch.setattr(trading.market_data, "quote", q)


def _at(monkeypatch, now):
    monkeypatch.setattr(trading, "utcnow", lambda: now)


def test_overnight_limit_fills_on_fresh_quote(db, taxable, enforce_hours, monkeypatch):
    _at(monkeypatch, NIGHT)
    _stub_quote(monkeypatch, NIGHT - timedelta(minutes=2))
    order, txn = trading.place_order(db, taxable, _limit_buy(taxable.id), OrderSource.API, now=NIGHT)
    assert order.status == OrderStatus.FILLED and txn is not None
    assert cal.trade_date_for(NIGHT) == date(2026, 12, 8)


@pytest.mark.parametrize("trade_at", [None, NIGHT - timedelta(hours=6)])
def test_overnight_limit_rests_on_stale_quote(db, taxable, enforce_hours, monkeypatch, trade_at):
    _at(monkeypatch, NIGHT)
    _stub_quote(monkeypatch, trade_at)
    order, txn = trading.place_order(db, taxable, _limit_buy(taxable.id), OrderSource.API, now=NIGHT)
    assert order.status == OrderStatus.PENDING and txn is None


def test_overnight_market_order_queues_for_regular_open(db, taxable, enforce_hours, monkeypatch):
    _at(monkeypatch, NIGHT)
    calls = []
    _stub_quote(monkeypatch, NIGHT, calls)
    order, txn = trading.place_order(
        db, taxable,
        OrderCreateIn(account_id=taxable.id, ticker="VOO", side=OrderSide.BUY,
                      order_type=OrderType.MARKET, quantity_type=QuantityType.DOLLARS,
                      quantity=Decimal("500")),
        OrderSource.API, now=NIGHT)
    assert order.status == OrderStatus.SCHEDULED and txn is None
    assert order.scheduled_for == et(2026, 12, 8, 9, 30)
    assert calls == []


def test_extended_off_keeps_old_behaviour(db, taxable, enforce_hours, monkeypatch):
    s = enforce_hours.model_copy(update={"extended_hours_trading": False})
    monkeypatch.setattr("app.services.trading.get_settings", lambda: s)
    _at(monkeypatch, NIGHT)
    calls = []
    _stub_quote(monkeypatch, NIGHT, calls)
    order, txn = trading.place_order(db, taxable, _limit_buy(taxable.id), OrderSource.API, now=NIGHT)
    assert order.status == OrderStatus.PENDING and txn is None and calls == []
    assert trading.run_pending_limit_orders(db, now=NIGHT) == 0


def test_worker_fills_resting_limit_overnight(db, taxable, enforce_hours, monkeypatch):
    before = et(2026, 12, 7, 20, 30)  # nightly pause: rests
    _at(monkeypatch, before)
    _stub_quote(monkeypatch, before)
    order, txn = trading.place_order(db, taxable, _limit_buy(taxable.id), OrderSource.API, now=before)
    assert order.status == OrderStatus.PENDING
    _at(monkeypatch, NIGHT)
    _stub_quote(monkeypatch, NIGHT - timedelta(seconds=30))
    assert trading.run_pending_limit_orders(db, now=NIGHT) == 1
    db.refresh(order)
    assert order.status == OrderStatus.FILLED
