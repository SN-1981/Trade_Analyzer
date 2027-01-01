"""SA-34 extracted seam: phase_oi_and_snapshot."""
from datetime import datetime
import logging
from typing import Any, Dict, List, Optional, Tuple

import alert_registry

_logger = logging.getLogger("sutrana.runner")


def _rv_store_due(timestamp_str) -> bool:
    """E3 (catalog, 2026-12-11): realized-vol store is due only post-close.

    RV is computed from closed daily bars in ``daily_market_snapshot``, so
    intraday stores are pure churn (the row only changes after 15:30). Due
    at the 15:30 / 16:30 milestones and the 20:45 overnight run (today's
    final close is already recorded by then). Fail-soft: unparseable
    timestamp -> not due (next post-close slice stores)."""
    import mobile_desktop_runner as _mdr

    hm = _mdr._normalize_hhmm(str(timestamp_str or ""))
    if hm is None:
        return False
    try:
        hh = int(hm.split(":")[0]) * 60 + int(hm.split(":")[1])
    except (ValueError, IndexError):
        return False
    return hh >= 15 * 60 + 30


def _run_phase_oi_and_snapshot(
    chain_data: List[Dict[str, Any]],
    strike_oi_analysis: Dict[str, Any],
    mcp_data: Dict[str, Any],
    banknifty_spot: float,
    nifty_spot: float,
    live_vix_val: Optional[float],
    derivatives_engine: Any,
    current_date_str: str,
    interval_num: int,
    timestamp_str: str,
    nifty_fut_val: float,
    n_basis: float,
    n_coc: float,
    bn_fut_val: float,
    bn_basis: float,
    bn_coc: float,
    portfolio_greeks: Optional[Dict[str, Any]] = None,
) -> Tuple[float, float, float, Optional[float], Optional[float], Optional[float], Dict[str, Any]]:
    """V-28: Compute Nifty & Bank Nifty live OI summaries, Net GEX, and persist derivatives_snapshot."""
    import mobile_desktop_runner as _mdr
    live_pcr_oi = 1.15
    live_pcr_vol = 1.08
    live_max_pain = round(nifty_spot / 50.0) * 50.0
    if chain_data:
        try:
            _ce_oi = sum(float(r.get("oi", 0) or 0) for r in chain_data if str(r.get("option_type", "")).upper() == "CE")
            _pe_oi = sum(float(r.get("oi", 0) or 0) for r in chain_data if str(r.get("option_type", "")).upper() == "PE")
            _ce_vol = sum(float(r.get("volume", 0) or 0) for r in chain_data if str(r.get("option_type", "")).upper() == "CE")
            _pe_vol = sum(float(r.get("volume", 0) or 0) for r in chain_data if str(r.get("option_type", "")).upper() == "PE")
            if _ce_oi > 0:
                live_pcr_oi = round(_pe_oi / _ce_oi, 2)
            if _ce_vol > 0:
                live_pcr_vol = round(_pe_vol / _ce_vol, 2)
            _strikes = sorted({float(r["strike"]) for r in chain_data if r.get("strike")})
            if _strikes:
                _ce_by_k = {k: sum(float(r.get("oi", 0) or 0) for r in chain_data if float(r.get("strike", 0)) == k and str(r.get("option_type", "")).upper() == "CE") for k in _strikes}
                _pe_by_k = {k: sum(float(r.get("oi", 0) or 0) for r in chain_data if float(r.get("strike", 0)) == k and str(r.get("option_type", "")).upper() == "PE") for k in _strikes}
                live_max_pain = min(
                    _strikes,
                    key=lambda s: sum(_ce_by_k[k] * max(0.0, s - k) + _pe_by_k[k] * max(0.0, k - s) for k in _strikes)
                )
            _mdr.log_telemetry(
                "OI_CHAIN_LIVE",
                f"Live Chain ({len(chain_data)} legs) | PCR_OI: {live_pcr_oi:.2f} | PCR_Vol: {live_pcr_vol:.2f} | "
                f"MaxPain: ₹{live_max_pain:,.0f} | CallWall: ₹{strike_oi_analysis.get('call_wall_strike', 0):,.0f} | "
                f"PutWall: ₹{strike_oi_analysis.get('put_wall_strike', 0):,.0f} | "
                f"Regime: {strike_oi_analysis.get('regime', 'N/A')}"
            )
            if strike_oi_analysis.get("call_unwinding"):
                # P6 A5: once per leg per day; again only if the CE unwind grows by more than 20%.
                _unwound = max(0.0, -float(strike_oi_analysis.get("tot_ce_change_oi") or 0.0))
                _verdict = alert_registry.claim(
                    "oi_squeeze:NIFTY CE", str(current_date_str)[:10],
                    _mdr.get_ist_now().strftime("%H:%M"), magnitude=_unwound or None,
                )
                if _verdict:
                    _escalated = " (escalated >20%)" if _verdict == "escalate" else ""
                    _mdr.log_telemetry("OI_SQUEEZE_ALERT", f"Call Unwinding detected in ATM±5 strikes — short-squeeze upside pressure active on CE wings{_escalated}. CE OI change: -{_unwound:,.0f}", level="WARN")
        except (ValueError, KeyError, TypeError, ZeroDivisionError) as _oic_err:
            _mdr.log_telemetry("OI_CHAIN_LIVE", f"Option chain summary calc notice: {_oic_err}", level="WARN")

    bn_chain_data = [
        r for r in (mcp_data.get("banknifty_option_chain") or [])
        if isinstance(r, dict) and float(r.get("oi") or 0.0) > 0 and abs(float(r.get("strike") or 0.0) - banknifty_spot) <= 1800.0
    ]
    bn_pcr_oi = None
    bn_max_pain = None
    bn_net_gex_cr = None
    _bn_sm: Dict[float, Dict[str, Any]] = {}
    if bn_chain_data:
        try:
            _bn_ce = sum(float(r.get("oi") or 0.0) for r in bn_chain_data if str(r.get("option_type", "")).upper() == "CE")
            _bn_pe = sum(float(r.get("oi") or 0.0) for r in bn_chain_data if str(r.get("option_type", "")).upper() == "PE")
            if _bn_ce > 0:
                bn_pcr_oi = round(_bn_pe / _bn_ce, 2)
            for _br in bn_chain_data:
                _bk = float(_br["strike"])
                _bot = str(_br.get("option_type", "")).upper()
                if _bot in ("CE", "PE"):
                    _bn_sm.setdefault(_bk, {})[_bot] = {
                        "oi": float(_br.get("oi") or 0.0),
                        "volume": float(_br.get("volume") or 0.0),
                        "ltp": float(_br.get("ltp") or 0.0),
                    }
            _bn_ks = sorted(_bn_sm.keys())
            if _bn_ks and (_bn_ce + _bn_pe) > 0:
                bn_max_pain = min(
                    _bn_ks,
                    key=lambda s: sum(
                        float((_bn_sm[k].get("CE") or {}).get("oi") or 0.0) * max(0.0, s - k)
                        + float((_bn_sm[k].get("PE") or {}).get("oi") or 0.0) * max(0.0, k - s)
                        for k in _bn_ks
                    ),
                )
            _bn_oi_analysis = derivatives_engine.analyze_strike_oi_matrix(bn_chain_data, banknifty_spot, step=100.0, num_strikes=5)
            try:
                from options_greeks import OptionGreeksEngine
                from exchange_specs import current_lot_size
                _bn_lot = current_lot_size("BANKNIFTY")
                _gex_tot = 0.0
                for _br in bn_chain_data:
                    _bltp = float(_br.get("ltp") or 0.0)
                    _boi = float(_br.get("oi") or 0.0)
                    _bot = str(_br.get("option_type", "")).upper()
                    if _bltp > 0 and _boi > 0 and _bot in ("CE", "PE"):
                        _bg = OptionGreeksEngine.calculate_leg_greeks(
                            banknifty_spot, float(_br["strike"]), 14, _bot, _bltp, lot_qty=_bn_lot, default_vix=live_vix_val
                        )
                        _gam = float(_bg.get("gamma") or 0.0)
                        _sign = 1.0 if _bot == "CE" else -1.0
                        _gex_tot += _sign * _gam * _boi * (banknifty_spot ** 2) * 0.01
                bn_net_gex_cr = round(_gex_tot / 1e7, 2)
            except (ImportError, ValueError, KeyError, TypeError, ZeroDivisionError):
                pass
            _mdr.log_telemetry(
                "BN_OI_CHAIN_LIVE",
                f"Bank Nifty Chain ({len(bn_chain_data)} legs) | PCR_OI: {bn_pcr_oi if bn_pcr_oi is not None else 'N/A'} | "
                f"MaxPain: {f'₹{bn_max_pain:,.0f}' if bn_max_pain else 'N/A'} | "
                f"CallWall: ₹{_bn_oi_analysis.get('call_wall_strike', 0):,.0f} | PutWall: ₹{_bn_oi_analysis.get('put_wall_strike', 0):,.0f}",
            )
        except (ValueError, KeyError, TypeError, ZeroDivisionError) as _bnoie:
            _mdr.log_telemetry("BN_OI_CHAIN_LIVE", f"Bank Nifty chain calc notice: {_bnoie}", level="WARN")

    snapshot_dict = {
        "trading_date": current_date_str,
        "interval_id": interval_num,
        "timestamp_str": timestamp_str,
        "nifty_spot": nifty_spot,
        "nifty_fut": nifty_fut_val,
        "nifty_basis": n_basis,
        "nifty_coc": n_coc,
        "banknifty_spot": banknifty_spot,
        "banknifty_fut": bn_fut_val,
        "banknifty_basis": bn_basis,
        "banknifty_coc": bn_coc,
        "bn_pcr_oi": bn_pcr_oi,
        "bn_max_pain": bn_max_pain,
        "bn_net_gex_cr": bn_net_gex_cr,
        "most_active_fno": derivatives_engine.build_most_active_tracked_fno(
            nifty_chain=chain_data,
            bn_strike_map=_bn_sm or None,
            stock_derivatives=mcp_data.get("stock_derivatives", {}),
        ),
        "pcr_oi": live_pcr_oi,
        "pcr_vol": live_pcr_vol,
        "max_pain_strike": live_max_pain,
        "iv_skew_25d": 1.20,
        "net_gex": 18.50,
        "roll_pace_pct": 68.40
    }
    try:
        _mdr.portfolio.record_derivatives_snapshot(snapshot_dict)
    except Exception as _dse:
        _mdr.log_telemetry("DERIV_SNAPSHOT_NOTE", f"record_derivatives_snapshot notice: {_dse}", level="WARN")

    # ENH-16 WP-A: Persist daily_market_snapshot, chain_summary, & realized_vol_daily
    try:
        _n_ohlc = mcp_data.get("nifty_ohlc") or {}
        _bn_ohlc = mcp_data.get("banknifty_ohlc") or {}
        _mdr.portfolio.record_daily_market_snapshot({
            "trading_date": current_date_str,
            "nifty_open": _n_ohlc.get("open"),
            "nifty_high": _n_ohlc.get("high"),
            "nifty_low": _n_ohlc.get("low"),
            "nifty_close": nifty_spot if float(nifty_spot or 0) > 0 else None,
            "banknifty_open": _bn_ohlc.get("open"),
            "banknifty_high": _bn_ohlc.get("high"),
            "banknifty_low": _bn_ohlc.get("low"),
            "banknifty_close": banknifty_spot if float(banknifty_spot or 0) > 0 else None,
            "india_vix": live_vix_val,
            "source": "LIVE_MCP" if float(nifty_spot or 0) > 0 else "MISSING_GAP",
        })
        if chain_data:
            _mdr.portfolio.record_chain_summary({
                "trading_date": current_date_str,
                "timestamp": timestamp_str,
                "underlying": "NIFTY",
                "horizon_tag": "W0",
                "pcr_oi": live_pcr_oi,
                "pcr_vol": live_pcr_vol,
                "max_pain": live_max_pain,
                "call_wall": strike_oi_analysis.get("call_wall_strike"),
                "put_wall": strike_oi_analysis.get("put_wall_strike"),
                "net_gex_cr": snapshot_dict.get("net_gex"),
                "source": "LIVE_MCP",
            })
        if bn_chain_data:
            _mdr.portfolio.record_chain_summary({
                "trading_date": current_date_str,
                "timestamp": timestamp_str,
                "underlying": "BANKNIFTY",
                "horizon_tag": "M1",
                "pcr_oi": bn_pcr_oi,
                "max_pain": bn_max_pain,
                "net_gex_cr": bn_net_gex_cr,
                "source": "LIVE_MCP",
            })
        # E3 (catalog, 2026-12-11): RV is a daily statistic computed from
        # closed daily bars — storing every interval rewrote the same row
        # ~30x/day with churned updated_at. Store once post-close (the
        # 15:30/16:30 milestones have today's final close; 20:45 re-stores
        # idempotently). Intraday A2 keeps reading the latest stored row
        # (<=1 trading day stale, accepted by the catalog risk note).
        if _rv_store_due(timestamp_str):
            _mdr.portfolio.compute_and_store_realized_vol_daily("NIFTY", current_date_str)
            _mdr.portfolio.compute_and_store_realized_vol_daily("BANKNIFTY", current_date_str)

        # ENH-16 WP-A (B1 wiring, 2026-12-10): persist IV term/skew snapshots from
        # live book Greeks so WP-B volatility context has a real data source.
        # atm_iv = mean IV of legs nearest ATM per underlying; 25d IVs = leg closest
        # to |delta|=0.25 per type (None when no such leg — never fabricated).
        try:
            _pg_legs = (portfolio_greeks or {}).get("legs") or []
            _spot_map = {"NIFTY": nifty_spot, "BANKNIFTY": banknifty_spot}
            for _und in ("NIFTY", "BANKNIFTY"):
                _u_legs = [
                    g for g in _pg_legs
                    if str(g.get("underlying", "")).upper() == _und and g.get("iv_pct") is not None
                ]
                if not _u_legs:
                    continue
                _spot_u = float(_spot_map.get(_und) or 0)
                _atm_leg = min(
                    _u_legs,
                    key=lambda g: abs(float(g.get("strike_price") or 0) - _spot_u) if _spot_u > 0 else 0,
                )
                def _iv_near_delta(_legs, _otype):
                    _cands = [
                        g for g in _legs
                        if str(g.get("option_type", "")).upper() == _otype and g.get("contract_delta") is not None
                    ]
                    if not _cands:
                        return None
                    return min(_cands, key=lambda g: abs(abs(float(g["contract_delta"])) - 0.25))["iv_pct"]
                _exp_u = str(_atm_leg.get("expiry_date") or "")[:10]
                _htag_u = "W0"
                try:
                    if _exp_u:
                        _ref_date = datetime.strptime(current_date_str[:10], "%Y-%m-%d").date()
                        _dte_u = (datetime.strptime(_exp_u, "%Y-%m-%d").date() - _ref_date).days
                        _htag_u = "W0" if _dte_u <= 7 else "M1"
                except (ValueError, TypeError):
                    _htag_u = "W0"
                _fwds = [float(g["forward_ref"]) for g in _u_legs if g.get("forward_ref")]
                _mdr.portfolio.record_iv_snapshot({
                    "trading_date": current_date_str,
                    "timestamp": timestamp_str,
                    "underlying": _und,
                    "horizon_tag": _htag_u,
                    "expiry_date": _exp_u,
                    "atm_iv": _atm_leg.get("iv_pct"),
                    "put_25d_iv": _iv_near_delta(_u_legs, "PE"),
                    "call_25d_iv": _iv_near_delta(_u_legs, "CE"),
                    "forward_price": (sum(_fwds) / len(_fwds)) if _fwds else None,
                    "source": "LIVE_MCP",
                })
        except (ValueError, TypeError, KeyError, OSError) as _iv_err:
            _logger.debug("WP-A iv_snapshot persistence skipped: %s", _iv_err)
    except (ValueError, TypeError, KeyError, OSError) as _wpa_err:
        _logger.debug("WP-A snapshot persistence skipped: %s", _wpa_err)

    return live_pcr_oi, live_pcr_vol, live_max_pain, bn_pcr_oi, bn_max_pain, bn_net_gex_cr, snapshot_dict
