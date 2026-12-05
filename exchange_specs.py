#!/usr/bin/env python3
"""
SuTrAna exchange contract specifications (single source of truth).

Fixes TODO-V02 (lot sizes) and TODO-V03 (expiry rules). Everything here is a pure
function of dates: no network, no database, no module-level state.

Sources (verified 03-Dec-2026):
  * NSE circular FAOP70616 (03-Oct-2025): NIFTY 75 -> 65, BANKNIFTY 35 -> 30.
    Last expiries with the OLD lot: weekly 23-Dec-2025, monthly 30-Dec-2025.
    First expiries with the NEW lot: weekly 06-Jan-2026, monthly 27-Jan-2026.
  * NSE moved index derivative expiries from Thursday to Tuesday from 01-Sep-2025
    (last Thursday expiry: 28-Aug-2025).
  * NSE discontinued BANKNIFTY weekly contracts after Nov-2024; BANKNIFTY is
    monthly-only (last Tuesday of the month).
  * If an expiry day is a trading holiday, the contract expires on the previous
    trading day.

Lot size is a property of the CONTRACT (its expiry date), not of the trade date.
Dates before 01-Jan-2025 are deliberately unsupported and raise ValueError, so a
stale assumption fails loudly instead of silently producing wrong quantities.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta
from typing import Iterable, List, Optional, Set, Union

DateLike = Union[date, str]

SUPPORTED_FROM = date(2025, 1, 1)
TUESDAY_REGIME_FROM = date(2025, 9, 2)   # first nominal expiry date on the Tuesday cycle

# (last expiry date to which this lot size applies, lot size) in ascending order.
# The final entry's date is None = open ended.
_LOT_HISTORY = {
    "NIFTY": [(date(2025, 12, 30), 75), (None, 65)],
    "BANKNIFTY": [(date(2025, 6, 30), 30), (date(2025, 12, 30), 35), (None, 30)],
    "MIDCPNIFTY": [(date(2025, 6, 30), 120), (date(2025, 12, 30), 140), (None, 120)],
}

_ALIASES = {
    "NIFTY": "NIFTY", "NIFTY50": "NIFTY", "NIFTY_50": "NIFTY",
    "BANKNIFTY": "BANKNIFTY", "NIFTYBANK": "BANKNIFTY", "BANK_NIFTY": "BANKNIFTY",
    "MIDCPNIFTY": "MIDCPNIFTY", "NIFTYMIDSELECT": "MIDCPNIFTY",
}

_WEEKLY_UNDERLYINGS = {"NIFTY"}          # only Nifty 50 has weekly contracts on NSE


def _d(x: DateLike) -> date:
    return x if isinstance(x, date) else date.fromisoformat(str(x)[:10])


def normalize_underlying(name: str) -> str:
    key = str(name).upper().replace(" ", "").replace("-", "")
    if key in _ALIASES:
        return _ALIASES[key]
    if "BANK" in key:
        return "BANKNIFTY"
    if "MIDC" in key or "MIDSELECT" in key:
        return "MIDCPNIFTY"
    if "NIFTY" in key:
        return "NIFTY"
    raise ValueError(f"Unsupported underlying: {name!r}")


def lot_size(underlying: str, expiry: DateLike) -> int:
    """Lot size (units per lot) for the contract expiring on `expiry`."""
    u = normalize_underlying(underlying)
    exp = _d(expiry)
    if exp < SUPPORTED_FROM:
        raise ValueError(f"Lot size history before {SUPPORTED_FROM} is not modelled: {exp}")
    for last, lot in _LOT_HISTORY[u]:
        if last is None or exp <= last:
            return lot
    raise AssertionError("unreachable")


def current_lot_size(underlying: str = "NIFTY", as_of: Optional[DateLike] = None) -> int:
    """Lot size for the next monthly contract as of `as_of` (default: today). Use for defaults."""
    ref = _d(as_of) if as_of else date.today()
    return lot_size(underlying, next_expiry(underlying, max(ref, SUPPORTED_FROM), "monthly"))


def _is_trading_day(d: date, holidays: Set[str]) -> bool:
    return d.weekday() < 5 and d.isoformat() not in holidays


def _roll_back(d: date, holidays: Set[str]) -> date:
    while not _is_trading_day(d, holidays):
        d -= timedelta(days=1)
    return d


def _expiry_weekday(nominal: date) -> int:
    return 1 if nominal >= TUESDAY_REGIME_FROM else 3   # Tue after the switch, Thu before


def _last_weekday_of_month(year: int, month: int, weekday: int) -> date:
    d = date(year, month, monthrange(year, month)[1])
    while d.weekday() != weekday:
        d -= timedelta(days=1)
    return d


def monthly_expiry(year: int, month: int, holidays: Optional[Iterable[str]] = None) -> date:
    """Monthly expiry (all NSE index contracts): last Tuesday, rolled back for holidays."""
    hol = set(holidays or [])
    nominal = _last_weekday_of_month(year, month, 1)
    if nominal < TUESDAY_REGIME_FROM:
        nominal = _last_weekday_of_month(year, month, 3)
    return _roll_back(nominal, hol)


def next_expiry(underlying: str, as_of: DateLike, kind: str = "weekly",
                holidays: Optional[Iterable[str]] = None) -> date:
    """
    Next unexpired contract date on or after `as_of` (expiry day itself still counts).
    kind: 'weekly' (NIFTY only) or 'monthly' (NIFTY and BANKNIFTY).
    """
    u = normalize_underlying(underlying)
    cur = _d(as_of)
    if cur < SUPPORTED_FROM:
        raise ValueError(f"Expiry rules before {SUPPORTED_FROM} are not modelled: {cur}")
    hol = set(holidays or [])
    kind = kind.lower()

    if kind == "weekly":
        if u not in _WEEKLY_UNDERLYINGS:
            raise ValueError(f"{u} has no weekly contracts on NSE (monthly only)")
        best: Optional[date] = None
        for offset in range(0, 15):
            probe = cur + timedelta(days=offset)
            if probe.weekday() != _expiry_weekday(probe):
                continue
            actual = _roll_back(probe, hol)
            if actual >= cur and (best is None or actual < best):
                best = actual
        assert best is not None
        return best

    if kind == "monthly":
        y, m = cur.year, cur.month
        for _ in range(3):
            exp = monthly_expiry(y, m, hol)
            if exp >= cur:
                return exp
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        raise AssertionError("unreachable")

    raise ValueError(f"Unknown expiry kind: {kind!r}")


def upcoming_expiries(underlying: str, as_of: DateLike, count: int = 4, kind: str = "weekly",
                      holidays: Optional[Iterable[str]] = None) -> List[date]:
    out: List[date] = []
    cursor = _d(as_of)
    for _ in range(count):
        nxt = next_expiry(underlying, cursor, kind, holidays)
        out.append(nxt)
        cursor = nxt + timedelta(days=1)
    return out


def is_valid_expiry(underlying: str, expiry: DateLike, holidays: Optional[Iterable[str]] = None) -> bool:
    """True if `expiry` is a real NSE contract date for the underlying (weekly or monthly)."""
    u = normalize_underlying(underlying)
    exp = _d(expiry)
    if exp < SUPPORTED_FROM:
        return False
    hol = set(holidays or [])
    start = exp - timedelta(days=7)
    if u in _WEEKLY_UNDERLYINGS and next_expiry(u, start, "weekly", hol) == exp:
        return True
    # a weekly probe starting a week earlier can skip past exp only if exp is not an expiry
    if u in _WEEKLY_UNDERLYINGS:
        for d in upcoming_expiries(u, start, 3, "weekly", hol):
            if d == exp:
                return True
    return next_expiry(u, exp - timedelta(days=31), "monthly", hol) == exp or \
        monthly_expiry(exp.year, exp.month, hol) == exp


# ---------------------------------------------------------------------------
# ENH-17: Closing Auction Session (CAS) and expiry settlement rules
# Sources: SEBI framework (15-Oct-2026), NSE circulars (06-Nov-2026), Zerodha bulletin 461085.
# ---------------------------------------------------------------------------
CAS_LAUNCH = date(2026, 8, 3)            # CAS introduced; closes became auction-based
CAS_REGIME_FROM = date(2026, 12, 7)      # revised CAS timings + VWAP settlement of expiring F&O


def is_cas_regime(on_date: DateLike) -> bool:
    """True on or after 07-Dec-2026 (VWAP-based F&O settlement, cash trades to 15:30, F&O to 15:45)."""
    return _d(on_date) >= CAS_REGIME_FROM


def settlement_basis(expiry_date: DateLike) -> str:
    """
    How an expiring index contract is settled.
    INDEX_CLOSE           : official index closing value (CAS-based close), expiries before 07-Dec-2026
    CONSTITUENT_VWAP_30M  : index value recomputed from constituents' VWAP over 15:00-15:30,
                            expiries on/after 07-Dec-2026. Can differ from the official close.
    """
    return "CONSTITUENT_VWAP_30M" if _d(expiry_date) >= CAS_REGIME_FROM else "INDEX_CLOSE"


def session_times(trading_date: DateLike, expiring: bool = False) -> dict:
    """
    Session boundaries as 'HH:MM' strings for a trading date.
    `expiring=True` means the index contract in question expires that day.
    From 07-Dec-2026: cash continuous to 15:30; CAS 15:30-15:40 (exact start and random end: confirm in the
    NSE circular); index F&O to 15:45, but expiring index contracts stop at 15:30; settlement window 15:00-15:30.
    """
    d = _d(trading_date)
    if is_cas_regime(d):
        return {
            "cash_close": "15:30", "cas_start": "15:30", "cas_end": "15:40",
            "fno_close": "15:30" if expiring else "15:45",
            "settlement_window": ("15:00", "15:30"), "settlement_basis": "CONSTITUENT_VWAP_30M",
        }
    if d >= CAS_LAUNCH:
        return {
            "cash_close": "15:15", "cas_start": "15:15", "cas_end": "15:35",   # CAS-covered stocks stop at 15:15
            "fno_close": "15:40", "settlement_window": None, "settlement_basis": "INDEX_CLOSE",
        }
    return {"cash_close": "15:30", "cas_start": None, "cas_end": None, "fno_close": "15:30",
            "settlement_window": None, "settlement_basis": "INDEX_CLOSE"}


def official_close_time(trading_date: DateLike) -> str:
    """Earliest 'HH:MM' at which the official (auction) close can be treated as final."""
    return session_times(trading_date).get("cas_end") or "15:30"


def compute_constituent_window_vwap(bars: list) -> Optional[float]:
    """
    ENH-17 CAS-3 (display-only ESTIMATE): computes constituent window VWAP from 1-minute bars:
      sum(typical_price * volume) / sum(volume)
    where typical_price = bar['typical_price'] or (high + low + close) / 3.0.
    Returns None when bars are empty or total volume <= 0.
    """
    if not bars:
        return None
    pv_sum = 0.0
    v_sum = 0.0
    for b in bars:
        vol = float(b.get("volume") or 0.0)
        if vol <= 0.0:
            continue
        if b.get("typical_price") is not None:
            tp = float(b["typical_price"])
        else:
            tp = (float(b["high"]) + float(b["low"]) + float(b["close"])) / 3.0
        pv_sum += tp * vol
        v_sum += vol
    if v_sum <= 0.0:
        return None
    return pv_sum / v_sum


def estimate_index_vwap_settlement(
    constituent_bars: dict,
    weights: dict,
    ref_index_spot: Optional[float] = None,
    ref_constituent_prices: Optional[dict] = None,
    divisor: Optional[float] = None,
) -> dict:
    """
    ENH-17 CAS-3: Display-only 15:00-15:30 window VWAP index settlement estimator.
    Supports either:
      - FFMC/shares + `divisor`: sum(vwap_i * shares_i) / divisor
      - Index weights + `ref_index_spot` + `ref_constituent_prices`:
        ref_index_spot * sum(w_i * (vwap_i / ref_px_i)) / sum(w_i)
    Always returns `status='ESTIMATE'`, `display_only=True`, `never_use_for_booking=True`.
    """
    vwaps = {}
    missing = []
    for sym in weights:
        v = compute_constituent_window_vwap(constituent_bars.get(sym) or [])
        if v is None:
            missing.append(sym)
        else:
            vwaps[sym] = v

    est_price = None
    if vwaps:
        if divisor and float(divisor) > 0:
            num = sum(vwaps[s] * float(weights[s]) for s in vwaps)
            est_price = round(num / float(divisor), 2)
        elif ref_index_spot and float(ref_index_spot) > 0 and ref_constituent_prices:
            w_sum = 0.0
            ratio_sum = 0.0
            for s, v in vwaps.items():
                ref_px = float(ref_constituent_prices.get(s) or 0.0)
                w = float(weights.get(s) or 0.0)
                if ref_px > 0.0 and w > 0.0:
                    w_sum += w
                    ratio_sum += w * (v / ref_px)
            if w_sum > 0.0:
                est_price = round(float(ref_index_spot) * (ratio_sum / w_sum), 2)

    return {
        "estimate_price": est_price,
        "status": "ESTIMATE",
        "display_only": True,
        "never_use_for_booking": True,
        "constituents_used": len(vwaps),
        "missing_constituents": missing,
    }
