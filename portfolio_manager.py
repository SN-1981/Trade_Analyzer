#!/usr/bin/env python3
"""
========================================================================================
PORTFOLIO & ASSET LIFECYCLE MANAGER (SQLITE ENGINE WITH OPTIONAL FIREBASE SYNC)
========================================================================================
Features:
1. Zero-dependency local persistence via standard Python SQLite ('portfolio.db').
2. Tracks dynamic trigger dates ('callout_date'), auto-calculates 'days_active'.
3. Two-Stage Graceful Pre-Removal Protocol (tags 'PRE_REMOVAL_WARNING' upon floor breach).
4. Command-Line Interface (CLI): add, list, remove, update.
5. Cloud Ready: Pre-architected Firebase sync structure (dormant until enabled in .env).
========================================================================================
"""

import os
import json  # sweep: sys was unused
from state_io import atomic_write_json
import shutil
import sqlite3
import argparse
import logging
from datetime import datetime, date, timezone, timedelta
from typing import List, Dict, Any, Optional, Tuple, Iterator
from contextlib import contextmanager
from ist_clock import now_ist

_logger = logging.getLogger("sutrana.portfolio")
_BACKUP_NOTICE_SEEN: set = set()   # ENH-21: db paths whose pre-migration notice was already logged at INFO

from exchange_specs import current_lot_size, lot_size as contract_lot_size, normalize_underlying, settlement_basis

# Load .env configuration
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

DB_PATH = os.getenv("PORTFOLIO_DB_PATH", os.path.join(os.path.dirname(__file__), "portfolio.db"))
IST_OFFSET = timezone(timedelta(hours=5, minutes=30))

def _get_holidays_set(year: Optional[int] = None) -> set:
    """Loads NSE holidays set dynamically from holidays_YYYY.json (falling back to holidays_2026.json)."""
    target_year = year or now_ist().year
    script_dir = os.path.dirname(os.path.abspath(__file__))
    cal_path = os.path.join(script_dir, f"holidays_{target_year}.json")
    if not os.path.exists(cal_path):
        cal_path = os.path.join(script_dir, "holidays_2026.json")
    try:
        with open(cal_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return set(data.get("holidays", {}).keys())
    except Exception:
        return set()

def count_trading_days(start_dt: date, end_dt: Optional[date] = None) -> int:
    """Calculates active trading days between start_dt and end_dt in IST, excluding weekends and NSE holidays."""
    if end_dt is None:
        end_dt = now_ist().date()
    if start_dt > end_dt:
        return 0
    holidays = _get_holidays_set()
    trading_days = 0
    curr = start_dt
    while curr <= end_dt:
        if curr.weekday() not in (5, 6) and curr.strftime("%Y-%m-%d") not in holidays:
            trading_days += 1
        curr += timedelta(days=1)
    return max(1, trading_days)

def get_dynamic_expiry_date(as_of: Optional[date] = None, weekday_target: Optional[int] = None,
                            underlying: str = "NIFTY") -> str:
    """
    Next unexpired NSE index contract date for `underlying`, per current NSE rules
    (see exchange_specs.py): NIFTY weekly = Tuesday; BANKNIFTY / MIDCPNIFTY = monthly
    (last Tuesday). Holidays roll back to the previous trading day.
    `weekday_target` is accepted for backward compatibility and ignored: the old default
    (Thursday) is no longer an NSE expiry day.
    """
    from exchange_specs import next_expiry, normalize_underlying
    cur = as_of or now_ist().date()
    und = normalize_underlying(underlying)
    kind = "weekly" if und == "NIFTY" else "monthly"
    return next_expiry(und, cur, kind, _get_holidays_set(cur.year)).strftime("%Y-%m-%d")

class PortfolioManager:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        # V-66: integrity check before schema init; restore from newest backup if broken
        self._check_db_integrity()
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """
        Returns a SQLite connection with a 30s busy_timeout.
        timeout=30 for connect; PRAGMA busy_timeout=30000 (30s) for lock contention.
        """
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        # Wait up to 30s for locks to clear (V-64)
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """
        Context manager for explicit transactions with automatic rollback on error.
        Usage:
            with portfolio.transaction() as conn:
                conn.execute("INSERT ...")
                conn.execute("UPDATE ...")
            # auto-commits on success, rolls back on exception
        """
        conn = self._get_connection()
        try:
            conn.execute("BEGIN")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _backup_dir(self) -> str:
        """Directory for timestamped DB backups (gitignored backups/)."""
        base = os.path.dirname(os.path.abspath(self.db_path)) or "."
        bdir = os.path.join(base, "backups")
        os.makedirs(bdir, exist_ok=True)
        return bdir

    def _check_db_integrity(self) -> bool:
        """Run PRAGMA quick_check; return True if the DB is OK.

        On failure, attempt to restore the newest good backup and log loudly.
        """
        try:
            with self._get_connection() as conn:
                cur = conn.cursor()
                cur.execute("PRAGMA quick_check")
                rows = cur.fetchall()
                for r in rows:
                    if r[0] != "ok":
                        _logger.error(f"V-66: database quick_check reported: {r[0]}")
                        # Try restore from newest backup
                        backup_path = self._find_newest_backup()
                        if backup_path:
                            _logger.warning(f"V-66: restoring database from {backup_path}")
                            self._restore_db(backup_path)
                            _logger.info("V-66: database restored from backup")
                        else:
                            _logger.error("V-66: database corrupted and no backup found; continuing may fail")
                        return False
            return True
        except Exception as exc:
            _logger.error(f"V-66: database integrity check raised: {exc}")
            return False

    def _find_newest_backup(self) -> str | None:
        """Return path of newest backup file (portfolio_backup_*.db)."""
        bdir = self._backup_dir()
        if not os.path.isdir(bdir):
            return None
        candidates = sorted(
            f for f in os.listdir(bdir) if f.startswith("portfolio_backup_") and f.endswith(".db")
        )
        if not candidates:
            return None
        return os.path.join(bdir, candidates[-1])

    def _restore_db(self, backup_path: str) -> bool:
        """Copy backup over the live db (best effort)."""
        import shutil as _shutil
        _shutil.copy2(backup_path, self.db_path)
        return True

    def _init_db(self):
        """Initializes database schema and seeds initial portfolio if empty."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            # 1. Stocks table (Heavyweights & Swings)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS stocks (
                ticker TEXT PRIMARY KEY,
                asset_type TEXT NOT NULL,         -- 'HEAVYWEIGHT' or 'SWING'
                callout_date TEXT NOT NULL,       -- 'YYYY-MM-DD'
                entry_price REAL NOT NULL,
                current_spot REAL NOT NULL,
                safe_floor REAL NOT NULL,
                target_price REAL NOT NULL,
                capital_inr REAL DEFAULT 100000.0,
                weight_pct REAL DEFAULT 0.0,
                status TEXT DEFAULT 'ACTIVE',     -- 'ACTIVE', 'INTACT', 'HOLD', 'ACTIVE_ACCUMULATION', 'PRE_REMOVAL_WARNING', 'CLOSED'
                action TEXT DEFAULT 'HOLD',
                probation_notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """)

            # 2. Options legs table (First-Class Schema - Phase B1)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS options_legs (
                name TEXT NOT NULL,
                underlying TEXT DEFAULT 'NIFTY',
                expiry_date TEXT DEFAULT '',
                strike_price REAL DEFAULT 0.0,
                option_type TEXT DEFAULT 'CE',
                lots INTEGER DEFAULT 1,
                lot_size INTEGER NOT NULL,
                lot_qty INTEGER NOT NULL,
                entry_prem REAL NOT NULL,
                prev_prem REAL NOT NULL,
                curr_prem REAL NOT NULL,
                min_margin_inr REAL NOT NULL,
                action TEXT NOT NULL,
                status TEXT DEFAULT 'ACTIVE',
                entered_at TEXT DEFAULT '',
                updated_at TEXT NOT NULL,
                instrument_id TEXT DEFAULT '',
                horizon_tag TEXT DEFAULT 'W0',
                execution_mode TEXT DEFAULT 'ACTIVE',
                curr_prem_source TEXT DEFAULT '',
                PRIMARY KEY (name, entered_at)
            )
            """)
            _ol_info = cursor.execute("PRAGMA table_info(options_legs)").fetchall()
            _ol_cols = {r[1] for r in _ol_info}
            if "entered_at" not in _ol_cols:
                cursor.execute("ALTER TABLE options_legs ADD COLUMN entered_at TEXT DEFAULT ''")
            if "horizon_tag" not in _ol_cols:
                cursor.execute("ALTER TABLE options_legs ADD COLUMN horizon_tag TEXT DEFAULT 'W0'")
            if "execution_mode" not in _ol_cols:
                cursor.execute("ALTER TABLE options_legs ADD COLUMN execution_mode TEXT DEFAULT 'ACTIVE'")
            # SA-09: provenance of the last curr_prem write (KITE_REMOTE_MCP /
            # KITE_REMOTE_MCP_DIRECT / BLACK_SCHOLES_THEORETICAL / '' = unknown,
            # pre-SA-09 rows). Modelled premiums must never look like live quotes.
            if "curr_prem_source" not in _ol_cols:
                cursor.execute("ALTER TABLE options_legs ADD COLUMN curr_prem_source TEXT DEFAULT ''")
            # V-52: Migrate legacy single-column PK (name) -> composite PK (name, entered_at)
            _ol_pk_cols = [r[1] for r in sorted(_ol_info, key=lambda x: x[5]) if r[5] > 0]
            if _ol_pk_cols == ["name"]:
                cursor.execute("""
                CREATE TABLE IF NOT EXISTS options_legs_v52 (
                    name TEXT NOT NULL,
                    underlying TEXT DEFAULT 'NIFTY',
                    expiry_date TEXT DEFAULT '',
                    strike_price REAL DEFAULT 0.0,
                    option_type TEXT DEFAULT 'CE',
                    lots INTEGER DEFAULT 1,
                    lot_size INTEGER NOT NULL,
                    lot_qty INTEGER NOT NULL,
                    entry_prem REAL NOT NULL,
                    prev_prem REAL NOT NULL,
                    curr_prem REAL NOT NULL,
                    min_margin_inr REAL NOT NULL,
                    action TEXT NOT NULL,
                    status TEXT DEFAULT 'ACTIVE',
                    entered_at TEXT DEFAULT '',
                    updated_at TEXT NOT NULL,
                    instrument_id TEXT DEFAULT '',
                    horizon_tag TEXT DEFAULT 'W0',
                    execution_mode TEXT DEFAULT 'ACTIVE',
                    curr_prem_source TEXT DEFAULT '',
                    PRIMARY KEY (name, entered_at)
                )
                """)
                cursor.execute("""
                INSERT OR IGNORE INTO options_legs_v52
                (name, underlying, expiry_date, strike_price, option_type, lots, lot_size, lot_qty,
                 entry_prem, prev_prem, curr_prem, min_margin_inr, action, status, entered_at, updated_at,
                 instrument_id, horizon_tag, execution_mode)
                SELECT name, underlying, expiry_date, strike_price, option_type, lots, lot_size, lot_qty,
                       entry_prem, prev_prem, curr_prem, min_margin_inr, action, status,
                       COALESCE(NULLIF(entered_at, ''), updated_at, ''), updated_at,
                       COALESCE(instrument_id, ''), COALESCE(horizon_tag, 'W0'), COALESCE(execution_mode, 'ACTIVE')
                FROM options_legs
                """)
                cursor.execute("DROP TABLE options_legs")
                cursor.execute("ALTER TABLE options_legs_v52 RENAME TO options_legs")

            # 3. Trade audit history log
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS trade_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker TEXT NOT NULL,
                event_type TEXT NOT NULL,         -- 'TRIGGER_CALLOUT', 'PRE_REMOVAL_WARNING', 'REMOVED_EXIT', 'TARGET_HIT'
                price REAL NOT NULL,
                timestamp TEXT NOT NULL,
                notes TEXT DEFAULT ''
            )
            """)

            # 4. Realized options trades history log (TODO-U7)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS options_realized_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                leg_name TEXT NOT NULL,
                underlying TEXT NOT NULL,
                option_type TEXT NOT NULL,
                strike_price REAL NOT NULL,
                lot_qty INTEGER NOT NULL,
                entry_prem REAL NOT NULL,
                exit_prem REAL NOT NULL,
                gross_pnl REAL NOT NULL,
                charges REAL DEFAULT 0.0,
                fno_tax REAL NOT NULL,
                net_pnl REAL NOT NULL,
                close_reason TEXT NOT NULL,       -- 'ROLLED_CLOSED', 'CUT_LOSS', 'HARVEST_PROFIT', 'EXPIRED_SETTLED'
                closed_at TEXT NOT NULL,
                session_date TEXT NOT NULL,
                expiry_date TEXT DEFAULT ''
            )
            """)
            # Safe migration for existing DBs lacking 'charges' or 'expiry_date' on options_realized_trades
            _ort_cols = {r[1] for r in cursor.execute("PRAGMA table_info(options_realized_trades)").fetchall()}
            if "charges" not in _ort_cols:
                cursor.execute("ALTER TABLE options_realized_trades ADD COLUMN charges REAL DEFAULT 0.0")
            if "expiry_date" not in _ort_cols:
                cursor.execute("ALTER TABLE options_realized_trades ADD COLUMN expiry_date TEXT DEFAULT ''")
            if "horizon_tag" not in _ort_cols:
                cursor.execute("ALTER TABLE options_realized_trades ADD COLUMN horizon_tag TEXT DEFAULT 'W0'")
            if "execution_mode" not in _ort_cols:
                cursor.execute("ALTER TABLE options_realized_trades ADD COLUMN execution_mode TEXT DEFAULT 'ACTIVE'")

            # ENH-14 Phase 1: Isolated Paper/Shadow Horizon Book & Per-Horizon Feedback Stats
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS paper_horizon_legs (
                name TEXT PRIMARY KEY,
                underlying TEXT NOT NULL,
                horizon_tag TEXT NOT NULL,         -- 'W1', 'M1', 'M2'
                execution_mode TEXT DEFAULT 'PAPER',
                expiry_date TEXT NOT NULL,
                strike_price REAL NOT NULL,
                option_type TEXT NOT NULL,
                lot_size INTEGER NOT NULL,
                lot_qty INTEGER NOT NULL,
                entry_prem REAL NOT NULL,
                prev_prem REAL NOT NULL,
                curr_prem REAL NOT NULL,
                status TEXT DEFAULT 'PAPER_OPEN',  -- 'PAPER_OPEN', 'PAPER_CLOSED', 'PROMOTED_ACTIVE'
                exit_reason TEXT DEFAULT '',
                entered_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                closed_at TEXT DEFAULT '',
                instrument_id TEXT DEFAULT ''
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS horizon_feedback_stats (
                horizon_tag TEXT NOT NULL,
                underlying TEXT NOT NULL,
                sample_count INTEGER DEFAULT 0,
                containment_wins INTEGER DEFAULT 0,
                containment_win_rate REAL DEFAULT 0.0,
                avg_decay_pct REAL DEFAULT 0.0,
                total_realized_inr REAL DEFAULT 0.0,
                avg_credit_inr REAL DEFAULT 0.0,
                expectancy_inr REAL DEFAULT 0.0,
                worst_losses_json TEXT DEFAULT '[]',
                max_loss_inr REAL DEFAULT 0.0,
                wilson_low_pct REAL DEFAULT 0.0,
                last_mult_update_date TEXT DEFAULT '',
                daily_mult_delta REAL DEFAULT 0.0,
                safety_multiplier REAL DEFAULT 1.0,
                promotion_ready INTEGER DEFAULT 0,
                last_reason TEXT DEFAULT '',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (horizon_tag, underlying)
            )
            """)
            _hfs_cols = {r[1] for r in cursor.execute("PRAGMA table_info(horizon_feedback_stats)").fetchall()}
            for _hc, _hdef in (
                ("total_realized_inr", "REAL DEFAULT 0.0"),
                ("avg_credit_inr", "REAL DEFAULT 0.0"),
                ("expectancy_inr", "REAL DEFAULT 0.0"),
                ("worst_losses_json", "TEXT DEFAULT '[]'"),
                ("max_loss_inr", "REAL DEFAULT 0.0"),
                ("wilson_low_pct", "REAL DEFAULT 0.0"),
                ("last_mult_update_date", "TEXT DEFAULT ''"),
                ("daily_mult_delta", "REAL DEFAULT 0.0"),
            ):
                if _hc not in _hfs_cols:
                    cursor.execute(f"ALTER TABLE horizon_feedback_stats ADD COLUMN {_hc} {_hdef}")
            conn.execute("""
            CREATE TABLE IF NOT EXISTS forward_strike_forecasts (
                fcst_id TEXT PRIMARY KEY,
                underlying TEXT NOT NULL DEFAULT 'NIFTY',  -- ENH-15: 'NIFTY' | 'BANKNIFTY'
                created_date TEXT NOT NULL,
                target_expiry TEXT NOT NULL,
                horizon_label TEXT NOT NULL,
                spot_at_forecast REAL NOT NULL,
                hurst_h REAL DEFAULT 0.5,
                daily_sigma REAL DEFAULT 0.008,
                safety_multiplier REAL DEFAULT 1.0,
                ce_strike REAL NOT NULL,
                pe_strike REAL NOT NULL,
                ce_entry_prem REAL NOT NULL,
                pe_entry_prem REAL NOT NULL,
                ce_theta_day REAL DEFAULT 0.0,
                pe_theta_day REAL DEFAULT 0.0,
                call_wall_strike REAL DEFAULT 0.0,
                put_wall_strike REAL DEFAULT 0.0,
                status TEXT DEFAULT 'PENDING',
                spot_at_expiry REAL,
                contained INTEGER,
                realized_net_pts REAL,
                evaluated_at TEXT
            )
            """)
            conn.execute("""
            CREATE TABLE IF NOT EXISTS swing_realized_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker TEXT NOT NULL,
                shares_qty INTEGER NOT NULL,
                entry_price REAL NOT NULL,
                exit_price REAL NOT NULL,
                gross_pnl REAL NOT NULL,
                stcg_tax REAL NOT NULL,
                net_pnl REAL NOT NULL,
                close_reason TEXT NOT NULL,
                closed_at TEXT NOT NULL,
                session_date TEXT NOT NULL
            )
            """)
            conn.commit()

            # Seed initial positions if empty
            cursor.execute("SELECT COUNT(*) as cnt FROM stocks")
            if cursor.fetchone()["cnt"] == 0:
                self._seed_initial_data(conn)

            # Upgrade schema & lot sizes if DB was seeded with older structure
            self.upgrade_options_schema(conn)
            self.upgrade_lot_sizes(conn)
            self.expand_baskets(conn)
            self.upgrade_derivatives_and_forecast_schema(conn)
            self._init_wp_a_tables(conn)

    def _init_wp_a_tables(self, conn: sqlite3.Connection):
        """ENH-16 WP-A: Creates persistent market, IV, chain summary, and realized volatility tables."""
        cur = conn.cursor()
        cur.execute("""
        CREATE TABLE IF NOT EXISTS daily_market_snapshot (
            trading_date TEXT PRIMARY KEY,
            nifty_open REAL,
            nifty_high REAL,
            nifty_low REAL,
            nifty_close REAL,
            banknifty_open REAL,
            banknifty_high REAL,
            banknifty_low REAL,
            banknifty_close REAL,
            india_vix REAL,
            source TEXT NOT NULL DEFAULT 'UNKNOWN',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS expiry_settlement (
            expiry_date TEXT NOT NULL,
            underlying TEXT NOT NULL,
            price REAL NOT NULL,
            source TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'FINAL',
            recorded_at TEXT NOT NULL,
            PRIMARY KEY (expiry_date, underlying)
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS iv_snapshot (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            trading_date TEXT NOT NULL,
            underlying TEXT NOT NULL,
            horizon_tag TEXT DEFAULT 'W0',
            expiry_date TEXT DEFAULT '',
            atm_iv REAL,
            put_25d_iv REAL,
            call_25d_iv REAL,
            forward_price REAL,
            source TEXT NOT NULL DEFAULT 'UNKNOWN',
            UNIQUE(trading_date, underlying, expiry_date, timestamp)
        )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_iv_snap_date_und ON iv_snapshot(trading_date, underlying)")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS chain_summary (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trading_date TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            underlying TEXT NOT NULL,
            horizon_tag TEXT DEFAULT 'W0',
            expiry_date TEXT DEFAULT '',
            pcr_oi REAL,
            pcr_vol REAL,
            max_pain REAL,
            call_wall REAL,
            put_wall REAL,
            net_gex_cr REAL,
            source TEXT NOT NULL DEFAULT 'UNKNOWN',
            UNIQUE(trading_date, underlying, expiry_date, timestamp)
        )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_chain_sum_date_und ON chain_summary(trading_date, underlying)")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS realized_vol_daily (
            trading_date TEXT NOT NULL,
            underlying TEXT NOT NULL,
            rv_10d REAL,
            rv_20d REAL,
            garman_klass_20d REAL,
            parkinson_20d REAL,
            source TEXT NOT NULL DEFAULT 'COMPUTED_DAILY_SNAPSHOT',
            updated_at TEXT NOT NULL,
            PRIMARY KEY(trading_date, underlying)
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS decision_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trading_date TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            model_versions TEXT NOT NULL,
            inputs_json TEXT NOT NULL,
            actions_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """)
        conn.commit()

    def _seed_initial_data(self, conn: sqlite3.Connection):
        """Seeds verified active holdings into SQLite."""
        self.expand_baskets(conn)

    def expand_baskets(self, conn: Optional[sqlite3.Connection] = None):
        """
        Populates or expands Basket A (Top 10 Heavyweights) and Basket B (Top 10 Swings).
        Safe to run repeatedly — only inserts missing tickers.
        """
        now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")

        def _run(c: sqlite3.Connection):
            cursor = c.cursor()
            # Top 10 Index Heavyweights
            heavyweights = [
                ("HDFCBANK", "HEAVYWEIGHT", "2026-11-04", 856.00, 821.80, 800.00, 975.00, 100000.0, 11.60, "INTACT", "INTACT", ""),
                ("RELIANCE", "HEAVYWEIGHT", "2026-11-02", 1254.00, 1375.60, 1255.00, 1450.00, 100000.0, 9.20, "INTACT", "INTACT", ""),
                ("ICICIBANK", "HEAVYWEIGHT", "2026-11-04", 1480.00, 1608.90, 1450.00, 1750.00, 100000.0, 7.90, "INTACT", "INTACT", ""),
                ("INFY", "HEAVYWEIGHT", "2026-11-04", 1150.00, 1091.90, 1040.00, 1320.00, 100000.0, 5.80, "INTACT", "INTACT", ""),
                ("ITC", "HEAVYWEIGHT", "2026-11-04", 285.00, 301.00, 275.00, 345.00, 100000.0, 4.30, "INTACT", "INTACT", ""),
                ("TCS", "HEAVYWEIGHT", "2026-11-04", 2450.00, 2342.70, 2250.00, 2800.00, 100000.0, 3.90, "INTACT", "INTACT", ""),
                ("LT", "HEAVYWEIGHT", "2026-11-04", 3850.00, 4211.00, 3750.00, 4600.00, 100000.0, 3.60, "INTACT", "INTACT", ""),
                ("AXISBANK", "HEAVYWEIGHT", "2026-11-04", 1260.00, 1380.80, 1240.00, 1550.00, 100000.0, 3.20, "INTACT", "INTACT", ""),
                ("KOTAKBANK", "HEAVYWEIGHT", "2026-11-04", 460.00, 503.00, 450.00, 580.00, 100000.0, 2.80, "INTACT", "INTACT", ""),
                ("SBIN", "HEAVYWEIGHT", "2026-11-04", 1050.00, 1156.00, 1020.00, 1300.00, 100000.0, 2.80, "INTACT", "INTACT", "")
            ]
            for row in heavyweights:
                cursor.execute("""
                INSERT OR IGNORE INTO stocks 
                (ticker, asset_type, callout_date, entry_price, current_spot, safe_floor, target_price, capital_inr, weight_pct, status, action, probation_notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (*row, now_str, now_str))

            # Top 10 High Potential / Momentum Swings
            swings = [
                ("DIXON", "SWING", "2026-10-28", 12615.00, 13054.00, 12400.00, 14885.00, 100000.0, 0.0, "ACTIVE", "HOLD", ""),
                ("HAL", "SWING", "2026-11-04", 4210.00, 4760.00, 4100.00, 4967.00, 100000.0, 0.0, "ACTIVE", "ACTIVE_ACCUMULATION", ""),
                ("BEL", "SWING", "2026-11-09", 395.80, 404.20, 385.00, 467.00, 100000.0, 0.0, "ACTIVE", "ACTIVE_ACCUMULATION", ""),
                ("TRENT", "SWING", "2026-11-04", 3190.00, 3225.00, 3050.00, 3764.00, 100000.0, 0.0, "ACTIVE", "HOLD", ""),
                ("MARUTI", "SWING", "2026-11-19", 12632.00, 13589.00, 12500.00, 14905.00, 100000.0, 0.0, "ACTIVE", "ACTIVE_ACCUMULATION", ""),
                ("M&M", "SWING", "2026-11-19", 3359.10, 3509.00, 3300.00, 3963.00, 100000.0, 0.0, "ACTIVE", "ACTIVE_ACCUMULATION", ""),
                ("EICHERMOT", "SWING", "2026-11-19", 7700.00, 8058.50, 7550.00, 9086.00, 100000.0, 0.0, "ACTIVE", "ACTIVE_ACCUMULATION", ""),
                ("BAJAJ-AUTO", "SWING", "2026-11-19", 10570.00, 10817.00, 10400.00, 12472.00, 100000.0, 0.0, "ACTIVE", "HOLD", ""),
                ("POWERGRID", "SWING", "2026-11-19", 259.10, 264.50, 252.00, 305.00, 100000.0, 0.0, "ACTIVE", "HOLD", ""),
                ("MAXHEALTH", "SWING", "2026-11-19", 1022.85, 1040.65, 995.00, 1206.00, 100000.0, 0.0, "ACTIVE", "HOLD", "")
            ]
            for row in swings:
                cursor.execute("""
                INSERT OR IGNORE INTO stocks 
                (ticker, asset_type, callout_date, entry_price, current_spot, safe_floor, target_price, capital_inr, weight_pct, status, action, probation_notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (*row, now_str, now_str))

            # Strangle Option Legs
            # NSE lot sizes revised Nov 2026: Nifty=75, BankNifty=30
            options = [
                ("Nifty 25,500 CE", 75, 34.50, 12.50, 162.00, 150000.0, "CLOSED_SETTLED", "SETTLED"),
                ("Nifty 25,100 PE", 75, 31.20, 14.20, 20.40, 150000.0, "CLOSED_SETTLED", "SETTLED"),
                ("Bank Nifty 61,800 CE", 30, 115.00, 42.00, 1406.95, 90000.0, "CLOSED_SETTLED", "SETTLED"),
                ("Bank Nifty 60,900 PE", 30, 108.00, 48.00, 19.60, 90000.0, "CLOSED_SETTLED", "SETTLED")
            ]
            for row in options:
                cursor.execute("""
                INSERT OR IGNORE INTO options_legs
                (name, lot_qty, entry_prem, prev_prem, curr_prem, min_margin_inr, action, status, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (*row, now_str))

            c.commit()

        if conn is not None:
            _run(conn)
        else:
            with self._get_connection() as c:
                _run(c)

    def upgrade_options_schema(self, conn: Optional[sqlite3.Connection] = None):
        """
        Phase B1: Migrates options_legs table to first-class schema:
        underlying, expiry_date, strike_price, option_type, lots, lot_size.
        Safe to run repeatedly — dynamically queries PRAGMA table_info.
        """
        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            cur.execute("PRAGMA table_info(options_legs)")
            cols = {row["name"] for row in cur.fetchall()}
            
            # Add missing columns
            new_cols = [
                ("underlying", "TEXT DEFAULT 'NIFTY'"),
                ("expiry_date", "TEXT DEFAULT ''"),
                ("strike_price", "REAL DEFAULT 0.0"),
                ("option_type", "TEXT DEFAULT 'CE'"),
                ("lots", "INTEGER DEFAULT 1"),
                ("lot_size", f"INTEGER DEFAULT {current_lot_size('NIFTY')}"),
                ("instrument_id", "TEXT DEFAULT ''")
            ]
            for col_name, col_def in new_cols:
                if col_name not in cols:
                    cur.execute(f"ALTER TABLE options_legs ADD COLUMN {col_name} {col_def}")
                    _logger.info("[PORTFOLIO DB] Added column '%s' to options_legs.", col_name)

            # Backfill parsed attributes from name
            cur.execute("SELECT name, lot_qty FROM options_legs")
            rows = cur.fetchall()
            for r in rows:
                name = r["name"]
                qty = r["lot_qty"]
                # Default parsing heuristics
                underlying = "BANKNIFTY" if "Bank" in name else "NIFTY"
                lot_size = current_lot_size(underlying)
                lots = max(1, qty // lot_size)
                opt_type = "PE" if "PE" in name.upper() else "CE"
                
                # Extract strike price
                import re
                strike_m = re.search(r'([0-9]{2},[0-9]{3}|[0-9]{5})', name)
                strike = float(strike_m.group(1).replace(",", "")) if strike_m else 0.0

                dyn_exp = get_dynamic_expiry_date(underlying=underlying)
                cur.execute("""
                    UPDATE options_legs 
                    SET underlying = ?, expiry_date = ?, strike_price = ?, 
                        option_type = ?, lots = ?, lot_size = ?
                    WHERE name = ? AND (strike_price IS NULL OR strike_price = 0.0)
                """, (underlying, dyn_exp, strike, opt_type, lots, lot_size, name))
            c.commit()

        if conn is not None:
            _run(conn)
        else:
            with self._get_connection() as c:
                _run(c)

    def upgrade_lot_sizes(self, conn: Optional[sqlite3.Connection] = None):
        """
        Upgrades options_legs lot_qty and min_margin_inr if they still hold the
        pre-Nov-2026 wrong values (Nifty=25, BankNifty=15).
        # NSE lot sizes revised Nov 2026: Nifty=75, BankNifty=30
        Safe to run repeatedly — only updates rows that need it.
        """
        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            nifty_lot = current_lot_size("NIFTY")
            banknifty_lot = current_lot_size("BANKNIFTY")
            # Nifty legs: legacy lot_qty 25 -> current lot size (65 from Jan-2026), min_margin 60000 -> 150000
            cur.execute("""
                UPDATE options_legs
                SET lot_qty = ?, lot_size = ?, min_margin_inr = 150000.0
                WHERE (name LIKE 'Nifty %') AND lot_qty = 25
            """, (nifty_lot, nifty_lot))
            nifty_updated = cur.rowcount
            # Bank Nifty legs: legacy lot_qty 15 -> current lot size (30), min_margin 65000 -> 90000
            cur.execute("""
                UPDATE options_legs
                SET lot_qty = ?, lot_size = ?, min_margin_inr = 90000.0
                WHERE (name LIKE 'Bank Nifty %') AND lot_qty = 15
            """, (banknifty_lot, banknifty_lot))
            bank_updated = cur.rowcount
            c.commit()
            if nifty_updated or bank_updated:
                _logger.info("[PORTFOLIO DB] upgrade_lot_sizes: Nifty legs updated=%s, BankNifty legs updated=%s.", nifty_updated, bank_updated)

        if conn is not None:
            _run(conn)
        else:
            with self._get_connection() as c:
                _run(c)

    def upgrade_derivatives_and_forecast_schema(self, conn: Optional[sqlite3.Connection] = None):
        """
        Phase 1: Migrates portfolio.db to institutional derivatives & forecast schema:
        - derivatives_snapshot
        - forecast_ledger
        - forecast_evaluation
        - stock_decision_matrix
        - forecast_rolling_metrics
        - adaptive_thresholds

        Safeguards:
        1. Takes an automated timestamped backup before migration if tables don't exist yet.
        2. Validates existing table record counts before and after migration to ensure zero data loss.
        3. Configures WAL mode and compound B-tree indexing for ultra-fast sub-5ms queries.
        4. Seeds default Fibonacci-anchored adaptive thresholds for today if empty.
        """
        def _run(c: sqlite3.Connection):
            cur = c.cursor()

            # Check if derivatives_snapshot already exists
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='derivatives_snapshot'")
            already_migrated = cur.fetchone() is not None

            # Capture pre-migration counts for data integrity invariant check
            pre_counts = {}
            for tbl in ["stocks", "options_legs", "trade_history"]:
                cur.execute(f"SELECT COUNT(*) as cnt FROM {tbl}")
                pre_counts[tbl] = cur.fetchone()["cnt"]

            if not already_migrated:
                # Automated backup before first migration
                if os.path.exists(self.db_path):
                    ts_backup = now_ist().strftime("%Y%m%d_%H%M%S")
                    backup_path = f"{os.path.splitext(self.db_path)[0]}_backup_{ts_backup}.db"
                    try:
                        shutil.copy2(self.db_path, backup_path)
                        # ENH-21: INFO once per database file per process, DEBUG after (test suites create many)
                        _lvl = logging.DEBUG if self.db_path in _BACKUP_NOTICE_SEEN else logging.INFO
                        _BACKUP_NOTICE_SEEN.add(self.db_path)
                        _logger.log(_lvl, "[PORTFOLIO DB] Pre-migration automated snapshot created at '%s'.", backup_path)
                    except (OSError, shutil.Error) as e:
                        _logger.warning("[PORTFOLIO DB WARNING] Backup creation note: %s", e)

            # Enable WAL mode and normal synchronous for non-blocking concurrent performance
            try:
                cur.execute("PRAGMA journal_mode = WAL;")
                cur.execute("PRAGMA synchronous = NORMAL;")
            except sqlite3.Error as _e:
                _logger.debug("SQLite WAL/synchronous pragma skipped: %s", _e)

            # 1. Derivatives Snapshot Table
            cur.execute("""
            CREATE TABLE IF NOT EXISTS derivatives_snapshot (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trading_date TEXT NOT NULL,           -- 'YYYY-MM-DD'
                interval_id INTEGER NOT NULL,         -- 0 to 25
                timestamp_str TEXT NOT NULL,          -- '08:45 PM', '09:02 AM', etc.
                nifty_spot REAL NOT NULL,
                nifty_fut REAL NOT NULL,
                nifty_basis REAL NOT NULL,
                nifty_coc REAL NOT NULL,              -- Annualized Cost of Carry %
                banknifty_spot REAL NOT NULL,
                banknifty_fut REAL NOT NULL,
                banknifty_basis REAL NOT NULL,
                banknifty_coc REAL NOT NULL,
                pcr_oi REAL NOT NULL,
                pcr_vol REAL NOT NULL,
                max_pain_strike REAL NOT NULL,
                iv_skew_25d REAL NOT NULL,
                net_gex REAL NOT NULL,
                roll_pace_pct REAL DEFAULT 0.0,
                created_at TEXT NOT NULL
            )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_deriv_date_int ON derivatives_snapshot(trading_date, interval_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_deriv_created ON derivatives_snapshot(created_at)")

            # 2. Forecast Ledger Table
            cur.execute("""
            CREATE TABLE IF NOT EXISTS forecast_ledger (
                forecast_id TEXT PRIMARY KEY,         -- 'FCST_YYYYMMDD_HHMM' | 'FCSTBN_...' (ENH-15)
                underlying TEXT NOT NULL DEFAULT 'NIFTY',  -- ENH-15: 'NIFTY' | 'BANKNIFTY'
                generation_date TEXT NOT NULL,        -- 'YYYY-MM-DD'
                generation_interval INTEGER NOT NULL, -- e.g. 25 (08:45 PM)
                target_date TEXT NOT NULL,            -- e.g. 'YYYY-MM-DD' (T+1)
                target_interval INTEGER NOT NULL,     -- e.g. 0 (09:02 AM) or 1 (09:15 AM)
                forecast_type TEXT NOT NULL,          -- 'OVERNIGHT_GAP', 'INTRADAY_DIRECTION'
                predicted_gap_pts REAL NOT NULL,
                predicted_band_low REAL NOT NULL,
                predicted_band_high REAL NOT NULL,
                directional_bias TEXT NOT NULL,       -- 'BULLISH', 'BEARISH', 'RANGEBOUND'
                confidence_score REAL NOT NULL,       -- 0.0 to 100.0%
                bias_offset_applied REAL NOT NULL,    -- mu_err applied in this prediction
                status TEXT DEFAULT 'PENDING',        -- 'PENDING', 'EVALUATED'
                created_at TEXT NOT NULL
            )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_fcst_target ON forecast_ledger(target_date, target_interval, status)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_fcst_gen ON forecast_ledger(generation_date, generation_interval)")

            # 3. Forecast Evaluation Table
            cur.execute("""
            CREATE TABLE IF NOT EXISTS forecast_evaluation (
                eval_id INTEGER PRIMARY KEY AUTOINCREMENT,
                forecast_id TEXT UNIQUE NOT NULL,     -- References forecast_ledger(forecast_id)
                evaluation_date TEXT NOT NULL,
                evaluation_time TEXT NOT NULL,
                realized_spot REAL NOT NULL,
                realized_gap_pts REAL NOT NULL,
                absolute_error_pts REAL NOT NULL,
                directional_hit INTEGER NOT NULL,     -- 1 = Correct Sign, 0 = Miss
                amplitude_accuracy_pct REAL NOT NULL, -- 0.0 to 100.0%
                composite_success_score REAL NOT NULL,-- 0.0 to 100.0%
                new_bias_offset REAL NOT NULL,        -- Recalibrated mu_err for next cycle
                notes TEXT DEFAULT '',
                FOREIGN KEY(forecast_id) REFERENCES forecast_ledger(forecast_id)
            )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_eval_date ON forecast_evaluation(evaluation_date)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_eval_fcst_id ON forecast_evaluation(forecast_id)")

            # 4. Multi-Factor Stock Decision Matrix Table
            cur.execute("""
            CREATE TABLE IF NOT EXISTS stock_decision_matrix (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trading_date TEXT NOT NULL,
                interval_id INTEGER NOT NULL,
                ticker TEXT NOT NULL,
                asset_type TEXT NOT NULL,             -- 'HEAVYWEIGHT' or 'SWING'
                composite_score REAL NOT NULL,        -- -100.0 to +100.0
                action_directive TEXT NOT NULL,       -- 'ENTRY', 'PARTIALLY_ACCUMULATE', 'HOLD', 'PARTIALLY_EXIT', 'EXIT', 'FULL_SETTLE'
                tech_score REAL NOT NULL,
                deriv_score REAL NOT NULL,
                floor_score REAL NOT NULL,
                cushion_pct REAL NOT NULL,
                rationale TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_dec_date_ticker ON stock_decision_matrix(trading_date, ticker)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_dec_int ON stock_decision_matrix(trading_date, interval_id)")

            # 5. Pre-Calculated Rolling Success Metrics Cache Table
            cur.execute("""
            CREATE TABLE IF NOT EXISTS forecast_rolling_metrics (
                trading_date TEXT PRIMARY KEY,        -- 'YYYY-MM-DD'
                total_forecasts INTEGER NOT NULL,
                directional_accuracy_7d REAL NOT NULL,
                amplitude_accuracy_7d REAL NOT NULL,
                composite_success_7d REAL NOT NULL,
                directional_accuracy_30d REAL NOT NULL,
                composite_success_30d REAL NOT NULL,
                all_time_hit_rate REAL NOT NULL,
                current_bias_offset REAL NOT NULL,
                updated_at TEXT NOT NULL
            )
            """)

            # 6. Adaptive Thresholds Table
            cur.execute("""
            CREATE TABLE IF NOT EXISTS adaptive_thresholds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trading_date TEXT UNIQUE NOT NULL,    -- 'YYYY-MM-DD'
                regime_type TEXT NOT NULL,            -- 'NORMAL_VOL', 'HIGH_VOL_EXPANSION', 'LOW_VOL_COMPRESSION'
                vix_level REAL NOT NULL,
                vol_multiplier REAL NOT NULL,         -- M_vol(T) multiplier
                entry_threshold REAL NOT NULL,        -- e.g. +61.8 * M_vol
                accumulate_threshold REAL NOT NULL,   -- e.g. +38.2 * M_vol
                hold_min REAL NOT NULL,               -- e.g. -23.6 * M_vol
                hold_max REAL NOT NULL,               -- e.g. +38.2 * M_vol
                trim_threshold REAL NOT NULL,         -- e.g. -38.2 * M_vol
                exit_threshold REAL NOT NULL,         -- e.g. -61.8 * M_vol
                calibration_reason TEXT NOT NULL,
                created_at TEXT NOT NULL,
                vix_source TEXT DEFAULT 'UNKNOWN'
            )
            """)
            _at_cols = {r[1] for r in c.execute("PRAGMA table_info(adaptive_thresholds)").fetchall()}
            if "vix_source" not in _at_cols:
                c.execute("ALTER TABLE adaptive_thresholds ADD COLUMN vix_source TEXT DEFAULT 'UNKNOWN'")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_thresh_date ON adaptive_thresholds(trading_date)")

            # ENH-15 (2026-12-22): underlying scoping for multi-index parity.
            # Guarded ALTERs keep legacy DBs compatible; DEFAULT 'NIFTY' marks all
            # pre-existing rows so NIFTY-only queries stay byte-identical.
            for _u_tbl in ("forward_strike_forecasts", "forecast_ledger"):
                _u_cols = {r[1] for r in c.execute(f"PRAGMA table_info({_u_tbl})").fetchall()}
                if "underlying" not in _u_cols:
                    c.execute(f"ALTER TABLE {_u_tbl} ADD COLUMN underlying TEXT NOT NULL DEFAULT 'NIFTY'")
                    _logger.info("[PORTFOLIO DB] ENH-15: added 'underlying' column to %s (legacy rows default 'NIFTY').", _u_tbl)

            # ENH-23 (2026-12-25): store the factor breakdown with every forecast so walk-forward learning
            # has real inputs (previously four of six features were hard-coded to 0.0). Nullable: forecasts
            # made before this column existed stay NULL and are excluded from learning, never zero-filled.
            _fl_cols = {r[1] for r in c.execute("PRAGMA table_info(forecast_ledger)").fetchall()}
            if "factors_json" not in _fl_cols:
                c.execute("ALTER TABLE forecast_ledger ADD COLUMN factors_json TEXT")
                _logger.info("[PORTFOLIO DB] ENH-23: added 'factors_json' column to forecast_ledger.")

            # ENH-24 (2026-12-25): outcome scoring for stock decisions.
            #  * stock_decision_matrix.spot: the price the decision was made at (nullable; older rows stay NULL
            #    and are never scored, because a return cannot be computed without a starting price).
            #  * stock_daily_close: one post-close price per ticker per trading day, captured from the fresh
            #    quote the mark-to-market step already fetches (no extra API call).
            #  * stock_decision_outcomes: forward returns and hit/miss per decision and horizon.
            _sdm_cols = {r[1] for r in c.execute("PRAGMA table_info(stock_decision_matrix)").fetchall()}
            if "spot" not in _sdm_cols:
                c.execute("ALTER TABLE stock_decision_matrix ADD COLUMN spot REAL")
                _logger.info("[PORTFOLIO DB] ENH-24: added 'spot' column to stock_decision_matrix.")
            c.execute("""
            CREATE TABLE IF NOT EXISTS stock_daily_close (
                trading_date TEXT NOT NULL,
                ticker TEXT NOT NULL,
                close REAL NOT NULL,
                source TEXT NOT NULL DEFAULT 'UNKNOWN',
                captured_at TEXT NOT NULL,
                PRIMARY KEY (trading_date, ticker)
            )
            """)
            c.execute("""
            CREATE TABLE IF NOT EXISTS stock_decision_outcomes (
                decision_id INTEGER NOT NULL,
                horizon_days INTEGER NOT NULL,
                trading_date TEXT NOT NULL,
                interval_id INTEGER,
                ticker TEXT NOT NULL,
                directive TEXT NOT NULL,
                composite_score REAL,
                spot REAL NOT NULL,
                target_date TEXT NOT NULL,
                close_price REAL NOT NULL,
                ret_pct REAL NOT NULL,
                nifty_ret_pct REAL,
                excess_pct REAL,
                hit_abs INTEGER,
                hit_rel INTEGER,
                scored_at TEXT NOT NULL,
                PRIMARY KEY (decision_id, horizon_days)
            )
            """)
            c.execute("CREATE INDEX IF NOT EXISTS idx_sdo_date ON stock_decision_outcomes(trading_date, horizon_days)")

            # ENH-25 (2026-12-25): was the decision's price fetched fresh?
            #  * stocks.spot_updated_at is set ONLY by update_spot() (stocks.updated_at also changes on status edits,
            #    so it cannot tell a fresh price from a stale one).
            #  * stock_decision_matrix.spot_age_min / spot_fresh are derived when the decision is recorded.
            #    spot_fresh: 1 = price updated within SPOT_FRESH_MAX_MIN minutes, 0 = older, NULL = unknown.
            _st_cols = {r[1] for r in c.execute("PRAGMA table_info(stocks)").fetchall()}
            if "spot_updated_at" not in _st_cols:
                c.execute("ALTER TABLE stocks ADD COLUMN spot_updated_at TEXT")
            for _col, _ddl in (("breach_count", "INTEGER DEFAULT 0"), ("breach_seen_at", "TEXT")):
                if _col not in _st_cols:
                    c.execute(f"ALTER TABLE stocks ADD COLUMN {_col} {_ddl}")
            _srt_cols = {r[1] for r in c.execute("PRAGMA table_info(swing_realized_trades)").fetchall()}
            for _col in ("asset_type", "exit_source", "directive_date"):
                if _srt_cols and _col not in _srt_cols:
                    c.execute(f"ALTER TABLE swing_realized_trades ADD COLUMN {_col} TEXT")
            _sdm_cols2 = {r[1] for r in c.execute("PRAGMA table_info(stock_decision_matrix)").fetchall()}
            for _col, _ddl in (("spot_age_min", "REAL"), ("spot_fresh", "INTEGER")):
                if _col not in _sdm_cols2:
                    c.execute(f"ALTER TABLE stock_decision_matrix ADD COLUMN {_col} {_ddl}")

            c.commit()

            # Data Integrity Assertion: Ensure no rows lost during migration
            for tbl, expected_cnt in pre_counts.items():
                cur.execute(f"SELECT COUNT(*) as cnt FROM {tbl}")
                actual_cnt = cur.fetchone()["cnt"]
                assert actual_cnt == expected_cnt, f"Data Loss Invariant Violation in table '{tbl}': Expected {expected_cnt}, found {actual_cnt}!"

            # Seed initial adaptive thresholds if empty
            cur.execute("SELECT COUNT(*) as cnt FROM adaptive_thresholds")
            if cur.fetchone()["cnt"] == 0:
                today_str = now_ist().strftime("%Y-%m-%d")
                now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")
                cur.execute("""
                INSERT OR IGNORE INTO adaptive_thresholds
                (trading_date, regime_type, vix_level, vol_multiplier, entry_threshold, accumulate_threshold, hold_min, hold_max, trim_threshold, exit_threshold, calibration_reason, created_at, vix_source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    today_str, "NORMAL_VOL", 0.0, 1.0000,
                    61.80, 38.20, -23.60, 38.20, -38.20, -61.80,
                    "Initial Fibonacci Harmonic Baseline (SEED)", now_str, "SEED"
                ))
                c.commit()
                _logger.info("[PORTFOLIO DB] Seeded initial Fibonacci adaptive thresholds for '%s'.", today_str)

        if conn is not None:
            _run(conn)
        else:
            with self._get_connection() as c:
                _run(c)

    # =========================================================================
    # DERIVATIVES & FORECAST ACCESS HELPERS
    # =========================================================================

    def record_derivatives_snapshot(self, snapshot: Dict[str, Any], conn: Optional[sqlite3.Connection] = None) -> int:
        """Stores interval-level derivatives snapshot with Basis, CoC, PCR, GEX, and Skew."""
        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")
            cur.execute("""
            INSERT INTO derivatives_snapshot (
                trading_date, interval_id, timestamp_str,
                nifty_spot, nifty_fut, nifty_basis, nifty_coc,
                banknifty_spot, banknifty_fut, banknifty_basis, banknifty_coc,
                pcr_oi, pcr_vol, max_pain_strike, iv_skew_25d, net_gex, roll_pace_pct, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                snapshot.get("trading_date", now_ist().strftime("%Y-%m-%d")),
                snapshot.get("interval_id", 0),
                snapshot.get("timestamp_str", "—"),
                float(snapshot.get("nifty_spot", 0.0)),
                float(snapshot.get("nifty_fut", 0.0)),
                float(snapshot.get("nifty_basis", 0.0)),
                float(snapshot.get("nifty_coc", 0.0)),
                float(snapshot.get("banknifty_spot", 0.0)),
                float(snapshot.get("banknifty_fut", 0.0)),
                float(snapshot.get("banknifty_basis", 0.0)),
                float(snapshot.get("banknifty_coc", 0.0)),
                float(snapshot.get("pcr_oi", 1.0)),
                float(snapshot.get("pcr_vol", 1.0)),
                float(snapshot.get("max_pain_strike", 0.0)),
                float(snapshot.get("iv_skew_25d", 0.0)),
                float(snapshot.get("net_gex", 0.0)),
                float(snapshot.get("roll_pace_pct", 0.0)),
                now_str
            ))
            c.commit()
            return cur.lastrowid

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_latest_derivatives_snapshot(self, trading_date: Optional[str] = None, conn: Optional[sqlite3.Connection] = None) -> Optional[Dict[str, Any]]:
        """Retrieves the most recent derivatives snapshot for today or specified trading date."""
        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            t_date = trading_date or now_ist().strftime("%Y-%m-%d")
            cur.execute("""
            SELECT * FROM derivatives_snapshot 
            WHERE trading_date = ? 
            ORDER BY id DESC LIMIT 1
            """, (t_date,))
            row = cur.fetchone()
            if not row and trading_date is None:
                cur.execute("""
                SELECT * FROM derivatives_snapshot 
                ORDER BY id DESC LIMIT 1
                """)
                row = cur.fetchone()
            return dict(row) if row else None

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_historical_nifty_closes(self, limit: int = 180, conn: Optional[sqlite3.Connection] = None) -> List[float]:
        """ENH-07 + E1 (2026-12-10): Returns ascending daily Nifty 50 close series.

        Prefers the authoritative `daily_market_snapshot` closes (246+ days via
        backfill + daily capture); falls back to per-day last ticks from
        `derivatives_snapshot` when the snapshot store is empty/thin. The two
        sources are merged by date with snapshot values winning, so history
        stays correct across weekends/restarts.
        """
        def _run(c: sqlite3.Connection) -> List[float]:
            by_date: Dict[str, float] = {}
            # Fallback first (per-day last ticks), snapshot overwrites on overlap.
            try:
                cur = c.cursor()
                cur.execute("""
                SELECT trading_date, nifty_spot FROM derivatives_snapshot
                WHERE id IN (SELECT MAX(id) FROM derivatives_snapshot GROUP BY trading_date)
                ORDER BY trading_date ASC
                """)
                for r in cur.fetchall():
                    if r and r[0] and r[1] and float(r[1]) > 0:
                        by_date[str(r[0])[:10]] = float(r[1])
            except sqlite3.Error:
                pass
            try:
                for d, px in c.execute("""
                SELECT trading_date, nifty_close FROM daily_market_snapshot
                WHERE nifty_close IS NOT NULL AND nifty_close > 0 AND COALESCE(source,'') != 'MISSING_GAP'
                ORDER BY trading_date ASC
                """).fetchall():
                    by_date[str(d)[:10]] = float(px)
            except sqlite3.Error:
                pass
            dates = sorted(by_date.keys())
            return [by_date[d] for d in dates[-int(limit):]]

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_snapshot_close_for_date(self, trading_date: str, conn: Optional[sqlite3.Connection] = None, underlying: str = "NIFTY") -> Optional[float]:
        """ENH-05 + E1 (2026-12-10) + ENH-15 (2026-12-22): Nifty/Bank Nifty close on or before trading_date.

        Prefers `daily_market_snapshot` (authoritative daily close incl.
        backfilled history); falls back to the last `derivatives_snapshot`
        tick on/before the date when no snapshot row exists.
        ENH-15: `underlying='BANKNIFTY'` reads banknifty_close / banknifty_spot.
        """
        _u_norm = str(underlying).upper()
        _close_col = "banknifty_close" if _u_norm == "BANKNIFTY" else "nifty_close"
        _spot_col = "banknifty_spot" if _u_norm == "BANKNIFTY" else "nifty_spot"
        def _run(c: sqlite3.Connection) -> Optional[float]:
            try:
                row = c.execute(f"""
                SELECT {_close_col} FROM daily_market_snapshot
                WHERE trading_date <= ? AND {_close_col} IS NOT NULL AND {_close_col} > 0
                  AND COALESCE(source,'') != 'MISSING_GAP'
                ORDER BY trading_date DESC
                LIMIT 1
                """, (str(trading_date)[:10],)).fetchone()
                if row and row[0] and float(row[0]) > 0:
                    return float(row[0])
            except sqlite3.Error:
                pass
            cur = c.cursor()
            cur.execute(f"""
            SELECT {_spot_col} FROM derivatives_snapshot
            WHERE trading_date <= ?
            ORDER BY trading_date DESC, id DESC
            LIMIT 1
            """, (trading_date,))
            row = cur.fetchone()
            return float(row[0]) if row and row[0] and float(row[0]) > 0 else None

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_clean_eval_pairs(self, limit: int = 30, conn: Optional[sqlite3.Connection] = None) -> List[Dict[str, Any]]:
        """
        ENH-09 / ENH-23: clean overnight forecast evaluation pairs (generation_interval == 25), newest first.

        Features are the factor terms stored with the forecast (``forecast_ledger.factors_json``). Forecasts
        without a stored breakdown (made before ENH-23) are SKIPPED: earlier versions filled four features with
        a constant 0.0, which made the regression singular so it could never run. ``predicted_gap_pts`` is
        included so a candidate correction can be compared with what the engine actually predicted.
        """
        def _run(c: sqlite3.Connection) -> List[Dict[str, Any]]:
            cur = c.cursor()
            cur.execute("""
            SELECT fl.generation_date, fl.predicted_gap_pts, fl.factors_json, fe.realized_gap_pts
            FROM forecast_evaluation fe
            JOIN forecast_ledger fl ON fe.forecast_id = fl.forecast_id
            WHERE fl.generation_interval = 25 AND fl.factors_json IS NOT NULL
            ORDER BY fe.eval_id DESC
            LIMIT ?
            """, (int(limit),))
            pairs: List[Dict[str, Any]] = []
            for r in cur.fetchall():
                try:
                    f = json.loads(r["factors_json"])
                    row = {k: float(f[k]) for k in ("gift_spread", "macro_pts", "hw_pts", "fut_pts", "vwap_pts", "pcr_pts")}
                except (ValueError, TypeError, KeyError):
                    continue  # incomplete breakdown: never fabricate a value
                row["basis"] = float(f.get("basis", 0.0))
                row["predicted_gap_pts"] = float(r["predicted_gap_pts"])
                row["realized_gap_pts"] = float(r["realized_gap_pts"])
                pairs.append(row)
            return pairs

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    # Forecast-dict key -> stored factor name. These are the additive terms of the overnight-gap model.
    _FACTOR_KEYS = (
        ("gift_spread", "gift_spread"),
        ("basis_points", "basis"),
        ("macro_points", "macro_pts"),
        ("heavyweights_points", "hw_pts"),
        ("futures_buildup_points", "fut_pts"),
        ("vwap_spread_points", "vwap_pts"),
        ("pcr_points", "pcr_pts"),
        ("iv_skew_points", "iv_skew_pts"),
    )

    @classmethod
    def _factors_json_from_forecast(cls, forecast: Dict[str, Any]) -> Optional[str]:
        """JSON of the model's factor terms, or None if the forecast carries none (nothing is invented)."""
        out: Dict[str, float] = {}
        for src, dst in cls._FACTOR_KEYS:
            v = forecast.get(src)
            if v is None:
                continue
            try:
                out[dst] = float(v)
            except (TypeError, ValueError):
                continue
        return json.dumps(out, separators=(",", ":")) if out else None

    def record_forecast(self, forecast: Dict[str, Any], conn: Optional[sqlite3.Connection] = None) -> str:
        """Stores a directional/gap forecast into forecast_ledger with status PENDING."""
        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")
            fcst_id = forecast.get("forecast_id", f"FCST_{now_ist().strftime('%Y%m%d_%H%M%S')}")
            cur.execute("""
            INSERT OR REPLACE INTO forecast_ledger (
                forecast_id, underlying, generation_date, generation_interval,
                target_date, target_interval, forecast_type,
                predicted_gap_pts, predicted_band_low, predicted_band_high,
                directional_bias, confidence_score, bias_offset_applied, status, created_at, factors_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                fcst_id,
                str(forecast.get("underlying", "NIFTY")).upper(),
                forecast.get("generation_date", now_ist().strftime("%Y-%m-%d")),
                forecast.get("generation_interval", 25),
                forecast.get("target_date", now_ist().strftime("%Y-%m-%d")),
                forecast.get("target_interval", 0),
                forecast.get("forecast_type", "OVERNIGHT_GAP"),
                float(forecast.get("predicted_gap_pts", 0.0)),
                float(forecast.get("predicted_band_low", 0.0)),
                float(forecast.get("predicted_band_high", 0.0)),
                forecast.get("directional_bias", "RANGEBOUND"),
                float(forecast.get("confidence_score", 50.0)),
                float(forecast.get("bias_offset_applied", 0.0)),
                "PENDING",
                now_str,
                self._factors_json_from_forecast(forecast),
            ))
            c.commit()
            return fcst_id

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_pending_forecasts(self, target_date: Optional[str] = None, target_interval: Optional[int] = None, conn: Optional[sqlite3.Connection] = None) -> List[Dict[str, Any]]:
        """Retrieves pending forecasts due for evaluation at the target milestone."""
        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            if target_date and target_interval is not None:
                cur.execute("""
                SELECT * FROM forecast_ledger 
                WHERE (target_date = ? OR target_date <= ?) AND target_interval = ? AND status = 'PENDING'
                ORDER BY created_at DESC
                """, (target_date, target_date, target_interval))
            elif target_date:
                cur.execute("""
                SELECT * FROM forecast_ledger 
                WHERE (target_date = ? OR target_date <= ?) AND status = 'PENDING'
                ORDER BY created_at DESC
                """, (target_date, target_date))
            else:
                cur.execute("""
                SELECT * FROM forecast_ledger 
                WHERE status = 'PENDING'
                ORDER BY created_at DESC
                """)
            return [dict(r) for r in cur.fetchall()]

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_latest_forecast_evaluation(self, conn: Optional[sqlite3.Connection] = None) -> Optional[Dict[str, Any]]:
        """Retrieves the most recent forecast evaluation."""
        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            cur.execute("SELECT * FROM forecast_evaluation ORDER BY eval_id DESC LIMIT 1")
            row = cur.fetchone()
            return dict(row) if row else None

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def mark_forecast_status(self, forecast_id: str, status: str = "EXPIRED_UNGRADED", conn: Optional[sqlite3.Connection] = None) -> None:
        """Updates forecast_ledger status (e.g. EXPIRED_UNGRADED when trading sessions were missed)."""
        def _run(c: sqlite3.Connection):
            c.execute("UPDATE forecast_ledger SET status = ? WHERE forecast_id = ?", (status, forecast_id))
            c.commit()
        if conn is not None:
            _run(conn)
            return
        with self._get_connection() as c:
            _run(c)

    def record_forecast_evaluation(self, eval_data: Dict[str, Any], conn: Optional[sqlite3.Connection] = None) -> int:
        """Stores evaluation results and marks the corresponding forecast as EVALUATED."""
        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            fcst_id = eval_data["forecast_id"]
            cur.execute("""
            INSERT OR REPLACE INTO forecast_evaluation (
                forecast_id, evaluation_date, evaluation_time,
                realized_spot, realized_gap_pts, absolute_error_pts,
                directional_hit, amplitude_accuracy_pct, composite_success_score,
                new_bias_offset, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                fcst_id,
                eval_data.get("evaluation_date", now_ist().strftime("%Y-%m-%d")),
                eval_data.get("evaluation_time", now_ist().strftime("%I:%M %p")),
                float(eval_data.get("realized_spot", 0.0)),
                float(eval_data.get("realized_gap_pts", 0.0)),
                float(eval_data.get("absolute_error_pts", 0.0)),
                int(eval_data.get("directional_hit", 0)),
                float(eval_data.get("amplitude_accuracy_pct", 0.0)),
                float(eval_data.get("composite_success_score", 0.0)),
                float(eval_data.get("new_bias_offset", 0.0)),
                eval_data.get("notes", "")
            ))
            # Mark forecast as evaluated
            cur.execute("UPDATE forecast_ledger SET status = 'EVALUATED' WHERE forecast_id = ?", (fcst_id,))

            # Automatically synchronize rolling metrics cache
            try:
                cur.execute("SELECT COUNT(*) as total, AVG(directional_hit) as dir_hit, AVG(amplitude_accuracy_pct) as amp_acc, AVG(composite_success_score) as css FROM forecast_evaluation")
                stats = cur.fetchone()
                if stats and stats["total"]:
                    t_date = eval_data.get("evaluation_date", now_ist().strftime("%Y-%m-%d"))
                    tot = stats["total"]
                    dir_acc = round((stats["dir_hit"] or 1.0) * 100.0, 2)
                    amp_acc = round(stats["amp_acc"] or 90.0, 2)
                    css = round(stats["css"] or 90.0, 2)
                    bias_off = float(eval_data.get("new_bias_offset", 0.0))
                    now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")
                    cur.execute("""
                    INSERT OR REPLACE INTO forecast_rolling_metrics (
                        trading_date, total_forecasts,
                        directional_accuracy_7d, amplitude_accuracy_7d, composite_success_7d,
                        directional_accuracy_30d, composite_success_30d, all_time_hit_rate,
                        current_bias_offset, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (t_date, tot, dir_acc, amp_acc, css, dir_acc, css, dir_acc, bias_off, now_str))
            except (sqlite3.Error, ValueError, TypeError) as _e:
                _logger.debug("forecast_rolling_metrics update skipped: %s", _e)

            c.commit()
            return cur.lastrowid

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_rolling_forecast_metrics(self, trading_date: Optional[str] = None, conn: Optional[sqlite3.Connection] = None) -> Optional[Dict[str, Any]]:
        """Retrieves cached rolling 7d/30d forecast accuracy metrics, with dynamic fallback if cache row missing."""
        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            t_date = trading_date or now_ist().strftime("%Y-%m-%d")
            cur.execute("SELECT * FROM forecast_rolling_metrics WHERE trading_date <= ? ORDER BY trading_date DESC LIMIT 1", (t_date,))
            row = cur.fetchone()
            if row:
                res = dict(row)
                # If current_bias_offset is 0.0, check if latest evaluation has a non-zero calibrated bias
                if res.get("current_bias_offset", 0.0) == 0.0:
                    cur.execute("SELECT new_bias_offset FROM forecast_evaluation ORDER BY eval_id DESC LIMIT 1")
                    latest_eval_row = cur.fetchone()
                    if latest_eval_row and latest_eval_row["new_bias_offset"] is not None:
                        res["current_bias_offset"] = float(latest_eval_row["new_bias_offset"])
                return res

            # Fallback: compute dynamically from forecast_evaluation if table is empty
            cur.execute("SELECT COUNT(*) as total, AVG(directional_hit) as dir_hit, AVG(amplitude_accuracy_pct) as amp_acc, AVG(composite_success_score) as css, new_bias_offset FROM forecast_evaluation ORDER BY eval_id DESC LIMIT 30")
            stats = cur.fetchone()
            if stats and stats["total"] and stats["total"] > 0:
                tot = stats["total"]
                dir_acc = round((stats["dir_hit"] or 1.0) * 100.0, 2)
                amp_acc = round(stats["amp_acc"] or 90.0, 2)
                css = round(stats["css"] or 90.0, 2)
                bias_off = float(stats["new_bias_offset"] or 0.0)
                return {
                    "trading_date": t_date,
                    "total_forecasts": tot,
                    "directional_accuracy_7d": dir_acc,
                    "amplitude_accuracy_7d": amp_acc,
                    "composite_success_7d": css,
                    "directional_accuracy_30d": dir_acc,
                    "composite_success_30d": css,
                    "all_time_hit_rate": dir_acc,
                    "current_bias_offset": bias_off,
                    "composite_success_pct": css
                }
            return None

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def record_stock_decisions(self, decisions: List[Dict[str, Any]], conn: Optional[sqlite3.Connection] = None):
        """Bulk inserts or replaces stock action decisions for current interval."""
        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")
            for d in decisions:
                cur.execute("""
                INSERT INTO stock_decision_matrix (
                    trading_date, interval_id, ticker, asset_type,
                    composite_score, action_directive, tech_score, deriv_score,
                    floor_score, cushion_pct, rationale, created_at, spot, spot_age_min, spot_fresh
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    d.get("trading_date", now_ist().strftime("%Y-%m-%d")),
                    d.get("interval_id", 0),
                    d["ticker"],
                    d.get("asset_type", "SWING"),
                    float(d.get("composite_score", 0.0)),
                    d.get("action_directive", "HOLD"),
                    float(d.get("tech_score", 0.0)),
                    float(d.get("deriv_score", 0.0)),
                    float(d.get("floor_score", 0.0)),
                    float(d.get("cushion_pct", 0.0)),
                    d.get("rationale", ""),
                    now_str,
                    self._valid_price(d.get("current_spot")),
                    *self._spot_freshness(d.get("spot_updated_at"), now_str),
                ))
            c.commit()

        if conn is not None:
            _run(conn)
        else:
            with self._get_connection() as c:
                _run(c)

    SPOT_FRESH_MAX_MIN = float(os.getenv("SUTRANA_SPOT_FRESH_MAX_MIN", "20") or 20)

    @classmethod
    def _spot_freshness(cls, spot_updated_at: Any, now_str: str) -> Tuple[Optional[float], Optional[int]]:
        """(age in minutes, fresh flag) of a decision's price. Both None when the update time is unknown or
        implausible (more than 2 minutes in the future): unknown is never silently treated as fresh."""
        try:
            then = datetime.strptime(str(spot_updated_at)[:19], "%Y-%m-%d %H:%M:%S")
            now = datetime.strptime(now_str[:19], "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            return (None, None)
        age = (now - then).total_seconds() / 60.0
        if age < -2.0:
            return (None, None)
        return (round(age, 2), 1 if age <= cls.SPOT_FRESH_MAX_MIN else 0)

    @staticmethod
    def _valid_price(value: Any) -> Optional[float]:
        """A positive, finite price as float, else None (nothing is invented for a missing price)."""
        try:
            v = float(value)
        except (TypeError, ValueError):
            return None
        return v if (v > 0.0 and v == v and v != float("inf")) else None

    def record_stock_daily_closes(self, trading_date: str, closes: Dict[str, Any],
                                  sources: Optional[Dict[str, str]] = None,
                                  default_source: str = "LIVE_QUOTE_POST_CLOSE") -> int:
        """ENH-24: store one post-close price per ticker for ``trading_date`` (later captures the same day
        replace earlier ones, so the last post-close quote wins). Invalid or non-positive prices are skipped.
        Returns the number of rows written."""
        now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")
        rows = []
        for ticker, price in (closes or {}).items():
            px = self._valid_price(price)
            if px is None or not ticker:
                continue
            rows.append((str(trading_date)[:10], str(ticker).upper().strip(), px,
                         (sources or {}).get(ticker, default_source), now_str))
        if not rows:
            return 0
        with self._get_connection() as c:
            c.executemany(
                "INSERT OR REPLACE INTO stock_daily_close (trading_date, ticker, close, source, captured_at) "
                "VALUES (?, ?, ?, ?, ?)", rows)
            c.commit()
        return len(rows)

    def get_latest_stock_decisions(
        self, 
        trading_date: Optional[str] = None, 
        interval_id: Optional[int] = None, 
        conn: Optional[sqlite3.Connection] = None
    ) -> List[Dict[str, Any]]:
        """Retrieves the latest stock decisions for a given trading date and interval."""
        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            t_date = trading_date or now_ist().strftime("%Y-%m-%d")
            if interval_id is not None:
                cur.execute("""
                SELECT * FROM stock_decision_matrix 
                WHERE trading_date = ? AND interval_id = ?
                ORDER BY composite_score DESC
                """, (t_date, interval_id))
            else:
                cur.execute("""
                SELECT * FROM stock_decision_matrix 
                WHERE trading_date = ? 
                ORDER BY id DESC LIMIT 20
                """, (t_date,))
            return [dict(r) for r in cur.fetchall()]

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    # ------------------------------------------------------------------ decision-matrix archive / retention
    def _decision_archive_folder(self, archive_dir: Optional[str] = None) -> str:
        return archive_dir or os.getenv("SUTRANA_ARCHIVE_DIR") or os.path.join(
            os.path.dirname(os.path.abspath(self.db_path)), "archive", "stock_decision_matrix")

    def _read_archive_watermark(self, folder: str) -> int:
        try:
            with open(os.path.join(folder, ".archive_state.json"), "r", encoding="utf-8") as f:
                return int(json.load(f).get("last_id", 0))
        except (OSError, ValueError, TypeError):
            return 0

    def get_decision_archive_watermark(self, archive_dir: Optional[str] = None) -> int:
        """Highest stock_decision_matrix.id that has been safely archived (0 = nothing yet)."""
        return self._read_archive_watermark(self._decision_archive_folder(archive_dir))

    def archive_stock_decision_matrix(self, archive_dir: Optional[str] = None) -> Dict[str, Any]:
        """ENH-22: copy not-yet-archived decision rows to monthly gzip-CSV files. NEVER deletes anything.

        Incremental and idempotent: a watermark (``.archive_state.json``, last archived row id) is advanced only
        after the files were written, so a crash or a second call cannot lose or duplicate rows. Files:
        ``<archive folder>/YYYY-MM.csv.gz`` (default folder: ``<db folder>/archive/stock_decision_matrix``,
        override with ``SUTRANA_ARCHIVE_DIR``). Each run appends a gzip member; gzip/zcat/pandas read the
        concatenation as one file, and the header is written once per file.
        Returns {"archived", "last_id", "files"}; on OSError returns {"archived": 0, ..., "error": str} (never raises).
        """
        folder = self._decision_archive_folder(archive_dir)
        conn = self._get_connection()
        try:
            last = self._read_archive_watermark(folder)
            max_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM stock_decision_matrix").fetchone()[0]
            if last > max_id:
                _logger.warning("[PORTFOLIO DB] decision archive watermark %s is ahead of table max id %s "
                                "(database recreated?); re-archiving from the start.", last, max_id)
                last = 0
            rows = conn.execute("SELECT * FROM stock_decision_matrix WHERE id > ? ORDER BY id", (last,)).fetchall()
            if not rows:
                return {"archived": 0, "last_id": last, "files": []}
            try:
                count, files = self._archive_decision_rows(rows, folder)
                new_last = max(int(r["id"]) for r in rows)
                atomic_write_json(os.path.join(folder, ".archive_state.json"),
                                  {"last_id": new_last, "updated_at": now_ist().strftime("%Y-%m-%d %H:%M:%S")})
            except OSError as _ae:
                _logger.warning("[PORTFOLIO DB] decision-matrix archive failed (nothing deleted): %s", _ae)
                return {"archived": 0, "last_id": last, "files": [], "error": str(_ae)}
            return {"archived": count, "last_id": new_last, "files": files}
        finally:
            conn.close()

    def prune_stock_decision_matrix(self, keep_sessions: int = 5, vacuum: bool = True,
                                    archive: bool = True, archive_dir: Optional[str] = None) -> Dict[str, Any]:
        """ENH-22: delete old stock_decision_matrix rows (opt-in; the runner does NOT call this by default).

        Keeps the newest ``keep_sessions`` distinct trading dates (floor 2: the 09:10 reconcile reads today's
        09:02 rows, and a re-run after midnight must still see the prior session). With ``archive=True`` (default)
        only rows that are already in the archive (id <= watermark) are deleted, after archiving anything
        pending, so a failed archive can never cost data. ``archive=False`` deletes without a copy.
        Optionally checkpoints the WAL and VACUUMs. Returns {"before", "deleted", "after", "vacuumed",
        "archived", "archive_files"} (+ "skipped" when nothing was deleted because archiving failed).
        """
        keep = max(2, int(keep_sessions))
        archived, archive_files, watermark_clause, params = 0, [], "", [keep]
        if archive:
            res = self.archive_stock_decision_matrix(archive_dir)
            archived, archive_files = res.get("archived", 0), res.get("files", [])
            if res.get("error"):
                conn = self._get_connection()
                try:
                    n = conn.execute("SELECT COUNT(*) FROM stock_decision_matrix").fetchone()[0]
                finally:
                    conn.close()
                return {"before": n, "deleted": 0, "after": n, "vacuumed": False, "archived": 0,
                        "archive_files": [], "skipped": "archive_failed"}
            watermark_clause = " AND id <= ?"
            params = [keep, int(res["last_id"])]
        conn = self._get_connection()
        try:
            before = conn.execute("SELECT COUNT(*) FROM stock_decision_matrix").fetchone()[0]
            cur = conn.execute(
                f"""
                DELETE FROM stock_decision_matrix
                WHERE trading_date NOT IN (
                    SELECT DISTINCT trading_date FROM stock_decision_matrix
                    ORDER BY trading_date DESC LIMIT ?
                ){watermark_clause}
                """,
                tuple(params),
            )
            deleted = max(0, cur.rowcount or 0)
            conn.commit()
            vacuumed = False
            if vacuum and deleted:
                try:
                    conn.isolation_level = None  # VACUUM cannot run inside a transaction
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    conn.execute("VACUUM")
                    vacuumed = True
                except sqlite3.Error as _ve:
                    _logger.warning("[PORTFOLIO DB] VACUUM after decision-matrix prune skipped: %s", _ve)
            return {"before": before, "deleted": deleted, "after": before - deleted, "vacuumed": vacuumed,
                    "archived": archived, "archive_files": archive_files}
        finally:
            conn.close()

    def _archive_decision_rows(self, rows, archive_dir: Optional[str] = None):
        """Append rows to monthly gzip-CSV archives. Returns (row_count, [files]). Raises OSError on failure."""
        import csv
        import gzip
        import io
        folder = self._decision_archive_folder(archive_dir)
        os.makedirs(folder, exist_ok=True)
        by_month: Dict[str, list] = {}
        for r in rows:
            by_month.setdefault(str(r["trading_date"])[:7], []).append(r)
        cols = list(rows[0].keys())
        files = []
        for month, group in by_month.items():
            path = os.path.join(folder, f"{month}.csv.gz")
            new_file = not os.path.exists(path) or os.path.getsize(path) == 0
            buf = io.StringIO()
            w = csv.writer(buf)
            if new_file:
                w.writerow(cols)
            for r in group:
                w.writerow([r[c] for c in cols])
            with gzip.open(path, "ab") as f:
                f.write(buf.getvalue().encode("utf-8"))
            files.append(path)
        return len(rows), files

    def record_adaptive_thresholds(self, thresh_data: Dict[str, Any], conn: Optional[sqlite3.Connection] = None) -> int:
        """Stores daily calibrated Fibonacci-Volatility thresholds."""
        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")
            cur.execute("""
            INSERT OR REPLACE INTO adaptive_thresholds (
                trading_date, regime_type, vix_level, vol_multiplier,
                entry_threshold, accumulate_threshold, hold_min, hold_max,
                trim_threshold, exit_threshold, calibration_reason, created_at, vix_source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                thresh_data.get("trading_date", now_ist().strftime("%Y-%m-%d")),
                thresh_data.get("regime_type", "NORMAL_VOL"),
                float(thresh_data.get("vix_level") or 0.0),
                float(thresh_data.get("vol_multiplier", 1.0)),
                float(thresh_data.get("entry_threshold", 61.8)),
                float(thresh_data.get("accumulate_threshold", 38.2)),
                float(thresh_data.get("hold_min", -23.6)),
                float(thresh_data.get("hold_max", 38.2)),
                float(thresh_data.get("trim_threshold", -38.2)),
                float(thresh_data.get("exit_threshold", -61.8)),
                thresh_data.get("calibration_reason", "Fibonacci Harmonic Baseline"),
                now_str,
                thresh_data.get("vix_source", "LIVE_MCP"),
            ))
            c.commit()
            return cur.lastrowid

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_active_thresholds(self, trading_date: Optional[str] = None, conn: Optional[sqlite3.Connection] = None) -> Dict[str, Any]:
        """Retrieves the active calibrated thresholds for today or falls back to standard Fibonacci anchors."""
        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            t_date = trading_date or now_ist().strftime("%Y-%m-%d")
            cur.execute("""
            SELECT * FROM adaptive_thresholds 
            WHERE trading_date <= ? 
            ORDER BY trading_date DESC LIMIT 1
            """, (t_date,))
            row = cur.fetchone()
            if row:
                return dict(row)
            return {
                "trading_date": t_date,
                "regime_type": "NORMAL_VOL",
                "vix_level": 0.0,
                "vix_source": "UNKNOWN",
                "vol_multiplier": 1.0000,
                "entry_threshold": 61.80,
                "accumulate_threshold": 38.20,
                "hold_min": -23.60,
                "hold_max": 38.20,
                "trim_threshold": -38.20,
                "exit_threshold": -61.80,
                "calibration_reason": "Default Fibonacci Harmonic Baseline"
            }

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    @staticmethod
    def calculate_fno_charges(
        entry_prem: float,
        exit_prem: float,
        lot_qty: int,
        is_short: bool = True,
        trade_date: Optional[str] = None,
    ) -> Dict[str, float]:
        """
        V-04: Delegates to config-driven CostModel (dated STT: 0.15% options sell since 1-Apr-2026,
        round-to-nearest-rupee STT rule, brokerage, NSE txn, SEBI, stamp duty, GST).
        """
        from cost_and_tax_model import default_cost_model
        if int(lot_qty) <= 0:
            return {"brokerage": 0.0, "stt": 0.0, "stt_raw": 0.0, "exchange_txn": 0.0, "sebi": 0.0, "stamp_duty": 0.0, "gst": 0.0, "total_charges": 0.0}
        res = default_cost_model.compute_fno_leg_costs(
            entry_prem=entry_prem,
            exit_prem=exit_prem,
            lot_qty=lot_qty,
            is_short=is_short,
            trade_date=trade_date,
        )
        res["stamp_duty"] = res.get("stamp", 0.0)
        return res

    def can_roll_wing(
        self,
        underlying: str,
        option_type: str,
        hard_stop_breached: bool = False,
        cooldown_minutes: int = 45,
        max_rolls_per_day: int = 1,
        session_date: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Anti-churn guard: enforces a minimum cooldown (default 45m) and daily roll budget
        (default 1 defensive roll/day per underlying+option_type, excluding 09:15 open calibration),
        bypassed on loss-minimization stop (>= 1.5x entry credit or |Delta| >= 0.40).
        """
        if hard_stop_breached:
            return True, "LOSS_MINIMIZATION_BYPASS"
        u_clean = "BANKNIFTY" if "BANK" in str(underlying).upper() else "NIFTY"
        opt_clean = str(option_type).upper().strip()
        _now_ist = now_ist()
        today_s = (session_date or _now_ist.strftime("%Y-%m-%d"))[:10]
        with self._get_connection() as c:
            c.row_factory = sqlite3.Row
            rows = c.execute(
                """
                SELECT closed_at FROM options_realized_trades
                WHERE session_date = ? AND underlying = ? AND option_type = ?
                  AND close_reason = 'ROLLED_CLOSED'
                  AND substr(closed_at, 12, 5) >= '09:20'
                ORDER BY id DESC
                """,
                (today_s, u_clean, opt_clean),
            ).fetchall()
        if len(rows) >= max_rolls_per_day:
            return False, f"DAILY_ROLL_CAP ({len(rows)}/{max_rolls_per_day} today for {u_clean} {opt_clean})"
        if rows:
            try:
                last_dt = datetime.strptime(str(rows[0]["closed_at"])[:19], "%Y-%m-%d %H:%M:%S")
                last_dt = last_dt.replace(tzinfo=IST_OFFSET)
                mins_since = (_now_ist - last_dt).total_seconds() / 60.0
                if mins_since < cooldown_minutes:
                    return False, f"COOLDOWN ({mins_since:.0f}m < {cooldown_minutes}m)"
            except (ValueError, TypeError) as _e:
                _logger.debug("can_roll_wing timestamp parse skipped: %s", _e)
        return True, "ALLOWED"

    @staticmethod
    def entry_block_reason(premium: float, expiry: str) -> Optional[str]:
        """Why a new short leg should not be opened, or None if it may be."""
        floor = float(os.getenv("SUTRANA_MIN_CREDIT", "10"))
        if float(premium) < floor:
            return f"premium Rs {float(premium):.2f} is below the Rs {floor:.0f} minimum"
        now = now_ist()
        same_day_rule = os.getenv("SUTRANA_NO_SAME_DAY_LEGS", "true").strip().lower() not in ("0", "false", "no", "off")
        if same_day_rule and str(expiry)[:10] == now.strftime("%Y-%m-%d") and (now.hour, now.minute) > (9, 35):
            return "contract expires today and the calibration window has passed"
        return None

    def exit_option_leg(self, leg_name: str, reason: str = "EXIT_CLOSED") -> bool:
        """Close one short leg at its current premium without opening a replacement."""
        now = now_ist()
        with self._get_connection() as conn:
            cur = conn.cursor()
            row = cur.execute(
                "SELECT * FROM options_legs WHERE name = ? AND status != 'ARCHIVED'", (leg_name,)
            ).fetchone()
            if not row or float(row["curr_prem"] or 0.0) <= 0:
                return False
            self._insert_realized_option_row(
                cur, row["name"], row["underlying"], row["option_type"], float(row["strike_price"]),
                int(row["lot_qty"]), float(row["entry_prem"]), float(row["curr_prem"]), reason,
                now.strftime("%Y-%m-%d %H:%M:%S"), now.strftime("%Y-%m-%d"), row["expiry_date"],
            )
            cur.execute(
                "UPDATE options_legs SET name = name || ' [ARCHIVED ' || ? || ' #' || rowid || ']', "
                "status = 'ARCHIVED', action = ?, updated_at = ? WHERE name = ? AND status != 'ARCHIVED'",
                (now.strftime("%Y-%m-%d %H:%M:%S"), reason, now.strftime("%Y-%m-%d %H:%M:%S"), leg_name),
            )
            conn.commit()
        return True

    def _insert_realized_option_row(
        self,
        cur: sqlite3.Cursor,
        leg_name: str,
        underlying: str,
        option_type: str,
        strike_price: float,
        lot_qty: int,
        entry_prem: float,
        exit_prem: float,
        close_reason: str,
        closed_at: str,
        session_date: str,
        expiry_date: str = "",
    ) -> Tuple[float, float, float, float]:
        """Shared helper to compute NSE charges + incremental cross-trade set-off tax & insert into options_realized_trades."""
        from cost_and_tax_model import default_tax_profile
        gross_pnl = round((entry_prem - exit_prem) * lot_qty, 2)
        chg = self.calculate_fno_charges(entry_prem, exit_prem, lot_qty, is_short=True)["total_charges"]
        net_pretax = round(gross_pnl - chg, 2)
        prior_net_pretax = float(
            cur.execute(
                # V-67 quarantine: phantom rows (monthly-priced weekly leg, 15-Dec-2026)
                # are excluded from set-off so they cannot distort later tax.
                "SELECT COALESCE(SUM(gross_pnl - COALESCE(charges, 0.0)), 0.0) FROM options_realized_trades WHERE session_date = ? AND close_reason != 'QUARANTINED_V67_PHANTOM'",
                (session_date,),
            ).fetchone()[0] or 0.0
        )
        tax_before = round(max(0.0, prior_net_pretax) * default_tax_profile.fno_effective_rate, 2)
        tax_after = round(max(0.0, prior_net_pretax + net_pretax) * default_tax_profile.fno_effective_rate, 2)
        fno_tax = round(tax_after - tax_before, 2)
        net_pnl = round(net_pretax - fno_tax, 2)
        cur.execute(
            """
            SELECT id FROM options_realized_trades
            WHERE leg_name = ? AND underlying = ? AND option_type = ? AND strike_price = ?
              AND ABS(entry_prem - ?) < 0.01 AND ABS(exit_prem - ?) < 0.01
              AND close_reason = ? AND session_date = ?
            LIMIT 1
            """,
            (leg_name, underlying, option_type, strike_price, entry_prem, exit_prem, close_reason, session_date),
        )
        if cur.fetchone() is not None:
            return gross_pnl, chg, fno_tax, net_pnl
        cur.execute(
            """
            INSERT INTO options_realized_trades (
                leg_name, underlying, option_type, strike_price, lot_qty,
                entry_prem, exit_prem, gross_pnl, charges, fno_tax, net_pnl,
                close_reason, closed_at, session_date, expiry_date
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                leg_name, underlying, option_type, strike_price, lot_qty,
                entry_prem, exit_prem, gross_pnl, chg, fno_tax, net_pnl,
                close_reason, closed_at, session_date, str(expiry_date or "")[:10],
            ),
        )
        return gross_pnl, chg, fno_tax, net_pnl

    def rebalance_or_roll_strangle(
        self, 
        nifty_spot: float, 
        banknifty_spot: float, 
        underlying: Optional[str] = None,
        option_types: Optional[List[str]] = None,
        nifty_iv: float = 0.14,
        banknifty_iv: float = 0.18,
        require_live_quote: bool = True,
        conn: Optional[sqlite3.Connection] = None,
        width_scale: float = 1.15,
        target_expiry: Optional[str] = None,
        horizon_tag: Optional[str] = None,
        close_reason_override: Optional[str] = None,
        strike_override: Optional[Dict[Tuple[str, str], float]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Intelligent Options Strangle Calibration & Single-Wing Strike Roll:
        1. Archives only the targeted underlying/option_types (supporting single-wing defensive rolls).
        2. Dynamically centers fresh Out-Of-The-Money (OTM) wings around live spot:
           - Nifty: Spot +/- 250 pts (rounded to nearest 50 strike)
           - Bank Nifty: Spot +/- 800 pts (rounded to nearest 100 strike)
        3. Enforces strict OTM sanity guard so CE strike > spot and PE strike < spot.
        4. Persists rebalanced legs with NSE statutory charges into portfolio.db.
        """
        now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")

        # Resolve canonical contracts dynamically from live broker option chain
        try:
            from kite_mcp_server import resolve_dynamic_option_contract, query_kite_remote_mcp
        except ImportError:
            resolve_dynamic_option_contract = None
            query_kite_remote_mcp = None

        dyn_exp = str(target_expiry)[:10] if target_expiry else get_dynamic_expiry_date(underlying=underlying or "NIFTY")
        target_underlying = underlying.upper() if underlying else None
        target_types = {str(t).upper().strip() for t in option_types} if option_types else {"CE", "PE"}

        def _resolve_otm(u_sym: str, raw_strike: float, opt_t: str, spot_val: float) -> Dict[str, Any]:
            u_exp = str(target_expiry)[:10] if target_expiry else get_dynamic_expiry_date(underlying=u_sym)
            if resolve_dynamic_option_contract is not None:
                c_res = resolve_dynamic_option_contract(u_sym, raw_strike, opt_t, expiry=u_exp)
            else:
                c_res = {"instrument_id": f"NFO:{u_sym}{int(raw_strike)}{opt_t}", "strike": raw_strike, "expiry": u_exp}
            # Hard OTM sanity guard: never accept an ITM/ATM fallback strike
            s_val = float(c_res.get("strike") or raw_strike)
            if (opt_t == "CE" and s_val <= spot_val) or (opt_t == "PE" and s_val >= spot_val):
                c_res = {"instrument_id": f"NFO:{u_sym}{int(raw_strike)}{opt_t}", "strike": raw_strike, "expiry": u_exp}
            return c_res

        inst_ids = []
        new_legs = []
        c_nce = c_npe = c_bnce = c_bnpe = None

        try:
            dte_days = max(1, (datetime.strptime(str(dyn_exp)[:10], "%Y-%m-%d").date() - now_ist().date()).days)
        except Exception:
            dte_days = 4
        import math as _math
        _w_scale = max(1.0, float(width_scale or 1.15))
        n_exp_move = nifty_spot * max(0.08, float(nifty_iv)) * _math.sqrt(dte_days / 365.0) * _w_scale
        n_offset = max(250.0, min(600.0, n_exp_move))
        bn_exp_move = banknifty_spot * max(0.10, float(banknifty_iv)) * _math.sqrt(dte_days / 365.0) * _w_scale
        bn_offset = max(700.0, min(1600.0, bn_exp_move))

        def _delta_safe_strike(spot_val: float, base_offset: float, opt_t: str, iv_val: float, step: int) -> float:
            raw_k = round((spot_val + base_offset) / step) * step if opt_t == "CE" else round((spot_val - base_offset) / step) * step
            try:
                from options_greeks import OptionGreeksEngine
                t_yrs = max(1, dte_days) / 365.0
                for _ in range(6):
                    d_val = abs(OptionGreeksEngine.black_scholes_delta(spot_val, raw_k, t_yrs, 0.07, max(0.08, float(iv_val)), opt_t))
                    if d_val <= 0.25:
                        break
                    raw_k = raw_k + step if opt_t == "CE" else raw_k - step
            except (ImportError, ValueError, TypeError, ZeroDivisionError) as _e:
                _logger.debug("delta_safe_strike BSM refinement skipped: %s", _e)
            return raw_k

        picked = strike_override or {}

        if target_underlying is None or target_underlying == "NIFTY":
            n_ce_strike = _delta_safe_strike(nifty_spot, n_offset, "CE", nifty_iv, 50)
            n_pe_strike = _delta_safe_strike(nifty_spot, n_offset, "PE", nifty_iv, 50)
            if "CE" in target_types:
                c_nce = _resolve_otm("NIFTY", picked.get(("NIFTY", "CE"), n_ce_strike), "CE", nifty_spot)
                inst_ids.append(c_nce.get("instrument_id"))
            if "PE" in target_types:
                c_npe = _resolve_otm("NIFTY", picked.get(("NIFTY", "PE"), n_pe_strike), "PE", nifty_spot)
                inst_ids.append(c_npe.get("instrument_id"))

        if target_underlying is None or target_underlying == "BANKNIFTY":
            bn_ce_strike = _delta_safe_strike(banknifty_spot, bn_offset, "CE", banknifty_iv, 100)
            bn_pe_strike = _delta_safe_strike(banknifty_spot, bn_offset, "PE", banknifty_iv, 100)
            if "CE" in target_types:
                c_bnce = _resolve_otm("BANKNIFTY", picked.get(("BANKNIFTY", "CE"), bn_ce_strike), "CE", banknifty_spot)
                inst_ids.append(c_bnce.get("instrument_id"))
            if "PE" in target_types:
                c_bnpe = _resolve_otm("BANKNIFTY", picked.get(("BANKNIFTY", "PE"), bn_pe_strike), "PE", banknifty_spot)
                inst_ids.append(c_bnpe.get("instrument_id"))

        # Query live entry quotes for dynamically resolved instruments
        live_quotes = {}
        if query_kite_remote_mcp is not None and any(inst_ids):
            try:
                live_quotes = query_kite_remote_mcp([i for i in inst_ids if i], timeout=6)
            except Exception:
                live_quotes = {}

        def _get_entry_prem(c_info, u_spot, opt_t):
            inst = c_info.get("instrument_id")
            bs_fair = None
            try:
                from options_greeks import OptionGreeksEngine
                _u_infer = "BANKNIFTY" if "BANK" in str(inst or "").upper() else "NIFTY"
                exp_s = str(c_info.get("expiry") or get_dynamic_expiry_date(underlying=_u_infer))[:10]
                days = max(0.5, (datetime.strptime(exp_s, "%Y-%m-%d").date() - now_ist().date()).days)
                bs_fair = max(1.0, round(OptionGreeksEngine.black_scholes_price(u_spot, c_info["strike"], days/365.0, 0.07, 0.14, opt_t), 2))
            except Exception:
                bs_fair = None

            if inst and inst in live_quotes and live_quotes[inst] is not None and float(live_quotes[inst]) > 0:
                q_val = float(live_quotes[inst])
                if bs_fair and bs_fair > 15.0 and q_val < (bs_fair * 0.25):
                    _logger.warning("[QUOTE_FAILURE_SKIP] Suspicious illiquid quote ₹%.2f vs BSM ₹%.2f for %s — skipping entry/roll.", q_val, bs_fair, inst)
                    return None
                return q_val
            _logger.warning("[QUOTE_FAILURE_SKIP] Live Kite quote unavailable for %s — skipping entry/roll (never entering on theoretical/hardcoded fallback).", inst)
            return None

        resolved_pairs = set()
        if c_nce is not None:
            n_ce_prem = _get_entry_prem(c_nce, nifty_spot, "CE")
            if n_ce_prem is not None:
                n_ce_lot = contract_lot_size("NIFTY", c_nce["expiry"])
                resolved_pairs.add(("NIFTY", "CE"))
                new_legs.append((f"Nifty {int(c_nce['strike']):,} CE", n_ce_lot, n_ce_prem, n_ce_prem, n_ce_prem, 150000.0, "ACTIVE", "ACTIVE", now_str, "NIFTY", c_nce["expiry"], c_nce["strike"], "CE", 1, n_ce_lot, c_nce.get("instrument_id", "")))
        if c_npe is not None:
            n_pe_prem = _get_entry_prem(c_npe, nifty_spot, "PE")
            if n_pe_prem is not None:
                n_pe_lot = contract_lot_size("NIFTY", c_npe["expiry"])
                resolved_pairs.add(("NIFTY", "PE"))
                new_legs.append((f"Nifty {int(c_npe['strike']):,} PE", n_pe_lot, n_pe_prem, n_pe_prem, n_pe_prem, 150000.0, "ACTIVE", "ACTIVE", now_str, "NIFTY", c_npe["expiry"], c_npe["strike"], "PE", 1, n_pe_lot, c_npe.get("instrument_id", "")))
        if c_bnce is not None:
            bn_ce_prem = _get_entry_prem(c_bnce, banknifty_spot, "CE")
            if bn_ce_prem is not None:
                bn_ce_lot = contract_lot_size("BANKNIFTY", c_bnce["expiry"])
                resolved_pairs.add(("BANKNIFTY", "CE"))
                new_legs.append((f"Bank Nifty {int(c_bnce['strike']):,} CE", bn_ce_lot, bn_ce_prem, bn_ce_prem, bn_ce_prem, 90000.0, "ACTIVE", "ACTIVE", now_str, "BANKNIFTY", c_bnce["expiry"], c_bnce["strike"], "CE", 1, bn_ce_lot, c_bnce.get("instrument_id", "")))
        if c_bnpe is not None:
            bn_pe_prem = _get_entry_prem(c_bnpe, banknifty_spot, "PE")
            if bn_pe_prem is not None:
                bn_pe_lot = contract_lot_size("BANKNIFTY", c_bnpe["expiry"])
                resolved_pairs.add(("BANKNIFTY", "PE"))
                new_legs.append((f"Bank Nifty {int(c_bnpe['strike']):,} PE", bn_pe_lot, bn_pe_prem, bn_pe_prem, bn_pe_prem, 90000.0, "ACTIVE", "ACTIVE", now_str, "BANKNIFTY", c_bnpe["expiry"], c_bnpe["strike"], "PE", 1, bn_pe_lot, c_bnpe.get("instrument_id", "")))

        # Never open a leg for too little credit. A single-wing call (defence, harvest,
        # ITM repair) still closes the old leg; a full re-centring leaves it in place.
        blocked = {}
        for leg in new_legs:
            why = self.entry_block_reason(leg[2], leg[10])
            if why:
                blocked[(leg[9], leg[12])] = why
                _logger.warning("[NO_NEW_LEG] %s: %s", leg[0], why)
        new_legs = [l for l in new_legs if (l[9], l[12]) not in blocked]
        close_only = set(blocked) if target_underlying and option_types else set()
        resolved_pairs = (resolved_pairs - set(blocked)) | close_only

        if not new_legs and not close_only:
            return self.get_options_legs()

        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            where_clause = "WHERE status != 'ARCHIVED'"
            params: List[Any] = []
            if target_underlying:
                where_clause += " AND underlying = ?"
                params.append(target_underlying)
            if option_types:
                placeholders = ",".join("?" for _ in target_types)
                where_clause += f" AND option_type IN ({placeholders})"
                params.extend(sorted(target_types))
            cur.execute(f"SELECT * FROM options_legs {where_clause}", tuple(params))
            active_legs = [
                dict(r) for r in cur.fetchall()
                if (str(r["underlying"]).upper(), str(r["option_type"]).upper()) in resolved_pairs
            ]
            session_d = now_ist().strftime("%Y-%m-%d")
            for leg in active_legs:
                l_name = leg.get("name", "")
                u_lying = leg.get("underlying", "NIFTY")
                opt_t = leg.get("option_type", "CE")
                k_strike = float(leg.get("strike_price", 0.0))
                l_qty = int(leg.get("lot_qty") or current_lot_size(leg.get("underlying", "NIFTY")))
                ent_p = float(leg.get("entry_prem", 0.0))
                curr_p = float(leg.get("curr_prem", ent_p))
                self._insert_realized_option_row(
                    cur, l_name, u_lying, opt_t, k_strike, l_qty,
                    ent_p, curr_p,
                    "EXIT_CLOSED" if (str(u_lying).upper(), str(opt_t).upper()) in close_only
                    else close_reason_override
                    or ("ROLLED_CLOSED" if target_underlying and option_types else "ROLLED_CALIBRATION"),
                    now_str, session_d,
                    expiry_date=str(leg.get("expiry_date") or "")[:10],
                )

            for leg in active_legs:
                cur.execute("""
                UPDATE options_legs 
                SET name = name || ' [ARCHIVED ' || ? || ' #' || rowid || ']',
                    status = 'ARCHIVED', 
                    action = 'ROLLED_CLOSED',
                    updated_at = ?
                WHERE rowid = ?
                """, (now_str, now_str, leg["rowid"]) if "rowid" in leg else None) if "rowid" in leg else cur.execute("""
                UPDATE options_legs 
                SET name = name || ' [ARCHIVED ' || ? || ' #' || rowid || ']',
                    status = 'ARCHIVED', 
                    action = 'ROLLED_CLOSED',
                    updated_at = ?
                WHERE name = ?
                """, (now_str, now_str, leg["name"]))

            for leg in new_legs:
                _u_leg = str(leg[9]).upper()
                _htag = horizon_tag or ("M1" if "BANK" in _u_leg else "W0")
                cur.execute("""
                INSERT INTO options_legs
                (name, lot_qty, entry_prem, prev_prem, curr_prem, min_margin_inr, action, status, updated_at,
                 underlying, expiry_date, strike_price, option_type, lots, lot_size, instrument_id, entered_at,
                 horizon_tag, execution_mode)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE')
                ON CONFLICT(name, entered_at) DO UPDATE SET
                    curr_prem = excluded.curr_prem,
                    prev_prem = excluded.prev_prem,
                    updated_at = excluded.updated_at,
                    status = excluded.status,
                    action = excluded.action
                """, leg + (now_str, _htag))
            c.commit()

        if conn is not None:
            _run(conn)
        else:
            with self._get_connection() as c:
                _run(c)
        return self.get_options_legs()

    def record_realized_option_trade(
        self,
        leg_name: str,
        underlying: str,
        option_type: str,
        strike_price: float,
        lot_qty: int,
        entry_prem: float,
        exit_prem: float,
        close_reason: str = "ROLLED_CLOSED",
        closed_at: Optional[str] = None,
        conn: Optional[sqlite3.Connection] = None,
        expiry_date: str = ""
    ) -> int:
        """Explicitly logs a closed option trade into options_realized_trades with NSE charges & F&O tax."""
        now_str = closed_at or now_ist().strftime("%Y-%m-%d %H:%M:%S")
        session_d = now_str[:10]

        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            self._insert_realized_option_row(
                cur, leg_name, underlying.upper(), option_type.upper(), float(strike_price),
                int(lot_qty), float(entry_prem), float(exit_prem), close_reason, now_str, session_d,
                expiry_date=expiry_date,
            )
            c.commit()
            return cur.lastrowid

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_realized_options_trades(
        self, 
        session_date: Optional[str] = None, 
        since_timestamp: Optional[str] = None,
        conn: Optional[sqlite3.Connection] = None
    ) -> List[Dict[str, Any]]:
        """Queries realized options trades for a session date. If since_timestamp is provided, filters for trades closed after that timestamp.

        V-67: rows quarantined as QUARANTINED_V67_PHANTOM (wrong-contract pricing,
        15-Dec-2026) are excluded from every aggregate by default; the row itself
        stays in the table for audit.
        """
        target_date = session_date or now_ist().strftime("%Y-%m-%d")
        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            if since_timestamp:
                cur.execute("SELECT * FROM options_realized_trades WHERE session_date = ? AND closed_at > ? AND close_reason != 'QUARANTINED_V67_PHANTOM' ORDER BY id ASC", (target_date, since_timestamp))
            else:
                cur.execute("SELECT * FROM options_realized_trades WHERE session_date = ? AND close_reason != 'QUARANTINED_V67_PHANTOM' ORDER BY id ASC", (target_date,))
            return [dict(r) for r in cur.fetchall()]

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_realized_options_summary(self, session_date: Optional[str] = None, conn: Optional[sqlite3.Connection] = None) -> Dict[str, float]:
        """Aggregated realized F&O for the session, plus cumulative and MTD ledgers (SA-03).

        Session keys keep their original meaning (backwards compatible). Cumulative
        covers all booked history; MTD covers the target month. V-67 quarantined
        rows are excluded from every scope.
        """
        def _agg(rows):
            return (round(sum(float(t.get("gross_pnl", 0.0) or 0.0) for t in rows), 2),
                    round(sum(float(t.get("fno_tax", 0.0) or 0.0) for t in rows), 2),
                    round(sum(float(t.get("net_pnl", 0.0) or 0.0) for t in rows), 2),
                    len(rows))

        own_conn = conn is None
        c = conn or self._get_connection()
        try:
            c.row_factory = sqlite3.Row
            all_rows = [dict(r) for r in c.execute(
                "SELECT session_date, gross_pnl, fno_tax, net_pnl FROM options_realized_trades "
                "WHERE close_reason != 'QUARANTINED_V67_PHANTOM'").fetchall()]
        finally:
            if own_conn:
                c.close()

        target_date = (session_date or now_ist().strftime("%Y-%m-%d"))[:10]
        month_prefix = target_date[:7]
        session_rows = [t for t in all_rows if str(t.get("session_date") or "")[:10] == target_date]
        mtd_rows = [t for t in all_rows if str(t.get("session_date") or "")[:7] == month_prefix]
        s_gross, s_tax, s_net, s_n = _agg(session_rows)
        m_gross, m_tax, m_net, m_n = _agg(mtd_rows)
        c_gross, c_tax, c_net, c_n = _agg(all_rows)
        return {
            "total_realized_gross": s_gross,
            "total_realized_tax": s_tax,
            "total_realized_net": s_net,
            "trade_count": s_n,
            "mtd_realized_gross": m_gross,
            "mtd_realized_tax": m_tax,
            "mtd_realized_net": m_net,
            "mtd_trade_count": m_n,
            "cumulative_realized_gross": c_gross,
            "cumulative_realized_tax": c_tax,
            "cumulative_realized_net": c_net,
            "cumulative_trade_count": c_n,
        }

    def roll_profitable_put_wing(
        self, 
        spot_price: float, 
        underlying: str = "NIFTY", 
        conn: Optional[sqlite3.Connection] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Asymmetric Put Wing Roll-Up (Phase U - TODO-U6):
        When spot trends higher and Put wing has decayed >= 70%,
        rolls Put wing up within 150-200 pts of spot (Nifty) or 400-600 pts (Bank Nifty)
        to lock in realized profits and harvest fresh credit.
        """
        now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")
        session_d = now_str[:10]
        step = 100 if "BANK" in underlying.upper() else 50
        offset = 500 if "BANK" in underlying.upper() else 175
        new_strike = round((spot_price - offset) / step) * step

        def _run(c: sqlite3.Connection):
            cur = c.cursor()
            cur.execute("""
            SELECT * FROM options_legs 
            WHERE status != 'ARCHIVED' 
              AND option_type = 'PE' 
              AND underlying = ?
            ORDER BY rowid DESC LIMIT 1
            """, (underlying.upper(),))
            put_leg = cur.fetchone()
            if not put_leg:
                return None
            put_leg = dict(put_leg)
            old_strike = float(put_leg.get("strike_price", 0.0))
            entry_p = float(put_leg.get("entry_prem", 0.0))
            curr_p = float(put_leg.get("curr_prem", entry_p))
            lot_qty = int(put_leg.get("lot_qty") or current_lot_size(put_leg.get("underlying", "NIFTY")))

            if entry_p <= 0:
                return None
            decay_pct = ((entry_p - curr_p) / entry_p) * 100.0

            # Only roll up if decay >= 70% and new strike is strictly higher than old strike
            if decay_pct < 70.0 or new_strike <= old_strike:
                return None

            # V-67 (15-Dec-2026): resolve + verify the NEW contract BEFORE any DB write.
            # The roll must stay within the old leg's expiry (same contract series); the
            # resolved instrument's expiry token must match that expiry, and the entry
            # premium must be a LIVE quote — never a Black-Scholes theoretical or a
            # hardcoded fallback (that priced a weekly leg off monthly premiums on
            # 15-Dec: entry 151.20 vs real ~28.45 prev close). Any failure aborts the
            # roll fail-closed: old leg stays ACTIVE, nothing is booked.
            intended_expiry = str(put_leg.get("expiry_date") or "")[:10] or get_dynamic_expiry_date(underlying=underlying)
            try:
                from kite_mcp_server import (resolve_dynamic_option_contract, query_kite_remote_mcp,
                                             instrument_expiry_matches)
            except ImportError:
                resolve_dynamic_option_contract = None
                query_kite_remote_mcp = None
                instrument_expiry_matches = None

            def _roll_aborted(reason: str) -> Dict[str, Any]:
                _logger.warning("[ROLL_ABORTED] roll_profitable_put_wing %s %s PE: %s",
                                underlying.upper(), int(new_strike), reason)
                return {"status": "ROLL_ABORTED", "reason": reason,
                        "underlying": underlying.upper(), "old_strike": old_strike,
                        "new_strike": new_strike}

            if resolve_dynamic_option_contract is not None:
                c_pe = resolve_dynamic_option_contract(underlying.upper(), new_strike, "PE", expiry=intended_expiry)
            else:
                c_pe = {}
            inst_id = str(c_pe.get("instrument_id") or "")
            if not inst_id:
                return _roll_aborted(f"no contract resolved for expiry {intended_expiry} (resolver unavailable)")
            if instrument_expiry_matches is not None and not instrument_expiry_matches(inst_id, intended_expiry, underlying.upper()):
                return _roll_aborted(
                    f"contract identity mismatch: resolved {inst_id} does not carry expiry token for {intended_expiry}")

            new_prem: Optional[float] = None
            if query_kite_remote_mcp is not None:
                try:
                    q = query_kite_remote_mcp([inst_id], timeout=4)
                    if q.get(inst_id) is not None and float(q[inst_id]) > 0:
                        new_prem = float(q[inst_id])
                except (ValueError, TypeError, KeyError, RuntimeError, OSError) as _e:
                    _logger.debug("roll_profitable_put_wing live quote skipped: %s", _e)
            if new_prem is None:
                return _roll_aborted(f"live quote unavailable for {inst_id}; refusing theoretical/hardcoded entry premium")

            blocked_why = self.entry_block_reason(new_prem, intended_expiry)
            if blocked_why:
                return None  # old leg stays; the harvest step can book it without a replacement

            # 1. Record realized trade with incremental cross-trade set-off
            gross_pnl, _chg, fno_tax, net_pnl = self._insert_realized_option_row(
                cur, put_leg["name"], underlying.upper(), "PE", old_strike, lot_qty,
                entry_p, curr_p, "HARVEST_PROFIT_ROLL_UP", now_str, session_d,
                expiry_date=intended_expiry,
            )

            # 2. Archive old Put leg
            cur.execute("""
            UPDATE options_legs
            SET name = name || ' [ARCHIVED ' || ? || ']',
                status = 'ARCHIVED',
                action = 'HARVEST_PROFIT_ROLL_UP',
                updated_at = ?
            WHERE name = ?
            """, (now_str, now_str, put_leg["name"]))

            lot_size = int(put_leg.get("lot_size") or current_lot_size(underlying))
            min_margin = float(put_leg.get("min_margin_inr", 150000.0 if "NIFTY" in underlying.upper() else 90000.0))
            new_leg_name = f"{'Bank Nifty' if 'BANK' in underlying.upper() else 'Nifty'} {int(new_strike):,} PE"

            cur.execute("""
            INSERT INTO options_legs
            (name, lot_qty, entry_prem, prev_prem, curr_prem, min_margin_inr, action, status, updated_at,
             underlying, expiry_date, strike_price, option_type, lots, lot_size, instrument_id, entered_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(name, entered_at) DO UPDATE SET
                curr_prem = excluded.curr_prem,
                prev_prem = excluded.prev_prem,
                updated_at = excluded.updated_at,
                status = excluded.status,
                action = excluded.action
            """, (
                new_leg_name, lot_qty, new_prem, new_prem, new_prem, min_margin, "ACTIVE", "ACTIVE", now_str,
                underlying.upper(), intended_expiry, new_strike, "PE", 1, lot_size, inst_id, now_str
            ))
            c.commit()

            return {
                "status": "ROLLED_UP",
                "underlying": underlying.upper(),
                "old_strike": old_strike,
                "new_strike": new_strike,
                "harvested_gross": gross_pnl,
                "harvested_net": net_pnl,
                "new_entry_prem": new_prem
            }

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_expiry_settlement_status(self, expiry_date: str, underlying: str) -> Dict[str, Any]:
        """ENH-17 CAS-5: Returns stored settlement status (FINAL / PROVISIONAL / PENDING) and basis for an expiry."""
        exp_d = str(expiry_date)[:10]
        und = normalize_underlying(underlying)
        basis = settlement_basis(exp_d)
        with self._get_connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT price, source, status, recorded_at FROM expiry_settlement WHERE expiry_date = ? AND underlying = ?",
                (exp_d, und),
            ).fetchone()
        if row:
            return {
                "expiry_date": exp_d,
                "underlying": und,
                "basis": basis,
                "status": str(row["status"] or "PENDING"),
                "price": float(row["price"]) if row["price"] is not None else None,
                "source": row["source"],
                "recorded_at": row["recorded_at"],
            }
        return {
            "expiry_date": exp_d,
            "underlying": und,
            "basis": basis,
            "status": "PENDING",
            "price": None,
            "source": None,
            "recorded_at": None,
        }

    def record_expiry_settlement(self, expiry_date: str, underlying: str, price: float, source: str,
                                 status: str = "FINAL", conn: Optional[sqlite3.Connection] = None) -> None:
        """ENH-17: stores the exchange-published final settlement price for an expiry date (status FINAL)."""
        und = normalize_underlying(underlying)
        now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")
        sql = ("INSERT INTO expiry_settlement (expiry_date, underlying, price, source, status, recorded_at) "
               "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(expiry_date, underlying) DO UPDATE SET "
               "price=excluded.price, source=excluded.source, status=excluded.status, recorded_at=excluded.recorded_at")
        args = (str(expiry_date)[:10], und, float(price), str(source), str(status).upper(), now_str)
        if conn is not None:
            conn.execute(sql, args); conn.commit(); return
        with self._get_connection() as c:
            c.execute(sql, args); c.commit()

    def settle_expiring_options(
        self,
        nifty_spot: float,
        banknifty_spot: float,
        session_date: Optional[str] = None,
        is_post_close: bool = True,
        conn: Optional[sqlite3.Connection] = None,
        settlement_prices: Optional[Dict[str, float]] = None,
        data_ok: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Settles ACTIVE option legs whose expiry_date <= session_date.

        V-54 / V-55 (ENH-17): a leg is booked ONLY against a trustworthy settlement price:
          1. `settlement_prices` (exchange-published final price, applied to legs expiring on `session_date` only),
             or a stored FINAL price for that exact expiry date (see `record_expiry_settlement`);
          2. for expiries before 07-Dec-2026 (INDEX_CLOSE basis): the live spot on the expiry day once the
             official close is final (`is_post_close`) and the feed is healthy (`data_ok`), or the stored
             daily close of the expiry date for legs that expired on an earlier day;
          3. otherwise the leg stays ACTIVE with action PENDING_SETTLEMENT (see `last_settlement_pending`).
        From 07-Dec-2026 (CONSTITUENT_VWAP_30M basis) a published price is required; the index close is not used.
        `is_post_close=False` on the expiry day is the terminal square-off: closes at the current market premium,
        and only when the feed is healthy. Booking is irreversible, so uncertainty means "pending", never a guess.
        """
        _now_ist = now_ist()
        now_str = _now_ist.strftime("%Y-%m-%d %H:%M:%S")
        today_str = (session_date or _now_ist.strftime("%Y-%m-%d"))[:10]
        self.last_settlement_pending = []
        pub_prices: Dict[str, float] = {}
        for k, v in (settlement_prices or {}).items():
            try:
                if v is not None and float(v) > 0:
                    pub_prices[normalize_underlying(k)] = float(v)
            except (TypeError, ValueError):
                continue

        def _run(c: sqlite3.Connection) -> List[Dict[str, Any]]:
            c.row_factory = sqlite3.Row
            cur = c.cursor()
            cur.execute("""
            UPDATE options_legs
            SET name = name || ' [ARCHIVED ' || ? || ']',
                status = 'ARCHIVED',
                updated_at = ?
            WHERE status = 'SETTLED' AND substr(expiry_date, 1, 10) <= ?
            """, (now_str, now_str, today_str))

            cur.execute(
                "SELECT * FROM options_legs WHERE status = 'ACTIVE' AND substr(expiry_date, 1, 10) <= ?",
                (today_str,)
            )
            expiring = [dict(r) for r in cur.fetchall()]
            if not expiring:
                return []

            def _price_for(und: str, expiry_d: str, u_spot: float):
                if und in pub_prices and expiry_d == today_str:   # a supplied price belongs to the session date only
                    return pub_prices[und], "PUBLISHED_INPUT"
                row = cur.execute(
                    "SELECT price FROM expiry_settlement WHERE expiry_date = ? AND underlying = ? AND status = 'FINAL'",
                    (expiry_d, und)).fetchone()
                if row:
                    return float(row["price"]), "STORED_FINAL"
                if settlement_basis(expiry_d) != "INDEX_CLOSE":
                    # If the exchange has only published a DERIVED (preliminary) price for this expiry,
                    # do NOT provisionally book on the live close — wait for FINAL.
                    derived_row = cur.execute(
                        "SELECT 1 FROM expiry_settlement WHERE expiry_date = ? AND underlying = ? AND status = 'DERIVED'",
                        (expiry_d, und)).fetchone()
                    if derived_row:
                        return None, "AWAITING_PUBLISHED_VWAP_SETTLEMENT"
                    # ENH-17 provisional fallback: until the exchange publishes the final
                    # VWAP settlement price, fall back to the exchange closing price
                    # (daily_market_snapshot close, or the post-close live spot for a
                    # same-day expiry) and flag it CLOSING_PRICE_PROVISIONAL.
                    if expiry_d == today_str:
                        if is_post_close and data_ok and u_spot > 0:
                            return u_spot, "CLOSING_PRICE_PROVISIONAL"
                    snap_p = cur.execute(
                        "SELECT nifty_close, banknifty_close, source FROM daily_market_snapshot WHERE trading_date = ?",
                        (expiry_d,)).fetchone()
                    if snap_p and "STALE" not in str(snap_p["source"] or "").upper():
                        px_p = float(snap_p["banknifty_close"] if und == "BANKNIFTY" else snap_p["nifty_close"] or 0.0)
                        if px_p > 0:
                            return px_p, "CLOSING_PRICE_PROVISIONAL"
                    return None, "AWAITING_PUBLISHED_VWAP_SETTLEMENT"
                if expiry_d == today_str:
                    if not is_post_close:
                        return None, "OFFICIAL_CLOSE_NOT_FINAL"
                    if not data_ok or u_spot <= 0:
                        return None, "STALE_OR_MISSING_SPOT"
                    return u_spot, "LIVE_SPOT_CLOSE"
                snap = cur.execute(
                    "SELECT nifty_close, banknifty_close, source FROM daily_market_snapshot WHERE trading_date = ?",
                    (expiry_d,)).fetchone()
                if snap and "STALE" not in str(snap["source"] or "").upper():
                    px = float(snap["banknifty_close"] if und == "BANKNIFTY" else snap["nifty_close"] or 0.0)
                    if px > 0:
                        return px, "SNAPSHOT_CLOSE"
                return None, "NO_SETTLEMENT_PRICE_FOR_EXPIRY_DATE"

            settled: List[Dict[str, Any]] = []
            for leg in expiring:
                underlying = normalize_underlying(str(leg.get("underlying") or ("BANKNIFTY" if "BANK" in str(leg.get("name", "")).upper() else "NIFTY")))
                u_spot = float(banknifty_spot or 0.0) if underlying == "BANKNIFTY" else float(nifty_spot or 0.0)
                opt_type = str(leg.get("option_type") or ("PE" if "PE" in str(leg.get("name", "")).upper() else "CE")).upper()
                strike = float(leg.get("strike_price") or 0.0)
                entry_p = float(leg.get("entry_prem") or 0.0)
                curr_p = float(leg.get("curr_prem") or 0.0)
                expiry_d = str(leg.get("expiry_date") or today_str)[:10]
                lot_qty = int(leg.get("lot_qty") or (int(leg.get("lot_size") or current_lot_size(leg.get("underlying", "NIFTY"))) * int(leg.get("lots", 1))))

                if expiry_d == today_str and not is_post_close:
                    price, src = (None, "STALE_FEED_NO_MARKET_EXIT") if not data_ok else (0.0, "MARKET_PREMIUM_SQUAREOFF")
                else:
                    price, src = _price_for(underlying, expiry_d, u_spot)

                if price is None:
                    cur.execute("UPDATE options_legs SET action = 'PENDING_SETTLEMENT', updated_at = ? WHERE name = ?",
                                (now_str, leg["name"]))
                    self.last_settlement_pending.append({
                        "leg_name": leg["name"], "underlying": underlying, "expiry_date": expiry_d, "reason": src,
                    })
                    continue

                if src == "MARKET_PREMIUM_SQUAREOFF":
                    exit_p = round(max(0.0, curr_p), 2)
                elif strike > 0:
                    exit_p = round(max(0.0, price - strike) if opt_type == "CE" else max(0.0, strike - price), 2)
                else:
                    self.last_settlement_pending.append({"leg_name": leg["name"], "underlying": underlying,
                                                         "expiry_date": expiry_d, "reason": "MISSING_STRIKE"})
                    continue

                gross_pnl, _chg, fno_tax, net_pnl = self._insert_realized_option_row(
                    cur, leg["name"], underlying, opt_type, strike, lot_qty,
                    entry_p, exit_p, "EXPIRED_SETTLED", now_str, today_str,
                    expiry_date=expiry_d,
                )

                cur.execute("""
                UPDATE options_legs
                SET name = name || ' [ARCHIVED ' || ? || ']',
                    curr_prem = ?,
                    status = 'ARCHIVED',
                    action = 'EXPIRED_SETTLED',
                    updated_at = ?
                WHERE name = ?
                """, (now_str, exit_p, now_str, leg["name"]))

                settled.append({
                    "leg_name": leg["name"],
                    "underlying": underlying,
                    "option_type": opt_type,
                    "strike_price": strike,
                    "entry_prem": entry_p,
                    "exit_prem": exit_p,
                    "gross_pnl": gross_pnl,
                    "fno_tax": fno_tax,
                    "net_pnl": net_pnl,
                    "close_reason": "EXPIRED_SETTLED",
                    "settlement_price": price if src != "MARKET_PREMIUM_SQUAREOFF" else None,
                    "settlement_source": src,
                })
            c.commit()
            return settled

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def record_forward_strike_forecast(self, row: Dict[str, Any]) -> None:
        """Persists 1 forward multi-horizon strangle strike forecast per (underlying, created_date, target_expiry, horizon_label)."""
        created_date = str(row["created_date"])[:10]
        target_expiry = str(row["target_expiry"])[:10]
        underlying = str(row.get("underlying", "NIFTY")).upper()
        horizon_label = str(row.get("horizon_label", ""))
        # ENH-15 B1 fix (2026-12-22): PK now includes underlying + horizon_label so
        # (a) NIFTY and BANKNIFTY rows sharing (created_date, target_expiry) coexist,
        # (b) two horizons sharing one expiry no longer clobber each other via
        # INSERT OR REPLACE. Legacy IDs (FWD_{date}_{expiry}) keep their old format
        # and never collide with new-format IDs.
        fcst_id = f"FWD_{underlying}_{created_date.replace('-', '')}_{target_expiry.replace('-', '')}_{horizon_label}"
        with self._get_connection() as conn:
            conn.execute("""
            INSERT OR REPLACE INTO forward_strike_forecasts (
                fcst_id, underlying, created_date, target_expiry, horizon_label,
                spot_at_forecast, hurst_h, daily_sigma, safety_multiplier,
                ce_strike, pe_strike, ce_entry_prem, pe_entry_prem,
                ce_theta_day, pe_theta_day, call_wall_strike, put_wall_strike,
                status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING')
            """, (
                fcst_id, underlying, created_date, target_expiry, horizon_label,
                float(row["spot_at_forecast"]), float(row.get("hurst_h", 0.5)),
                float(row.get("daily_sigma", 0.008)), float(row.get("safety_multiplier", 1.0)),
                float(row["ce_strike"]), float(row["pe_strike"]),
                float(row["ce_entry_prem"]), float(row["pe_entry_prem"]),
                float(row.get("ce_theta_day", 0.0)), float(row.get("pe_theta_day", 0.0)),
                float(row.get("call_wall_strike", 0.0)), float(row.get("put_wall_strike", 0.0)),
            ))
            conn.commit()

    def evaluate_due_forward_strike_forecasts(self, current_date: str, current_spot: float) -> List[Dict[str, Any]]:
        """Evaluates PENDING forward strike forecasts whose target_expiry <= current_date."""
        if not current_spot or current_spot <= 0:
            return []
        today_s = str(current_date)[:10]
        now_s = now_ist().strftime("%Y-%m-%d %H:%M:%S")
        evaluated: List[Dict[str, Any]] = []
        with self._get_connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM forward_strike_forecasts WHERE status = 'PENDING' AND substr(target_expiry, 1, 10) <= ?",
                (today_s,)
            ).fetchall()]
            for r in rows:
                ce_k = float(r["ce_strike"])
                pe_k = float(r["pe_strike"])
                entry_credit = float(r["ce_entry_prem"]) + float(r["pe_entry_prem"])
                intrinsic_loss = max(0.0, float(current_spot) - ce_k) + max(0.0, pe_k - float(current_spot))
                realized_pts = round(entry_credit - intrinsic_loss, 2)
                contained = 1 if (pe_k <= float(current_spot) <= ce_k) else 0
                conn.execute("""
                UPDATE forward_strike_forecasts
                SET status = 'EVALUATED', spot_at_expiry = ?, contained = ?, realized_net_pts = ?, evaluated_at = ?
                WHERE fcst_id = ?
                """, (float(current_spot), contained, realized_pts, now_s, r["fcst_id"]))
                evaluated.append({
                    "fcst_id": r["fcst_id"],
                    "target_expiry": r["target_expiry"],
                    "horizon_label": r["horizon_label"],
                    "contained": bool(contained),
                    "realized_net_pts": realized_pts,
                    "spot_at_expiry": float(current_spot),
                })
            if evaluated:
                conn.commit()
        return evaluated

    def get_forward_strike_learning_stats(self) -> Dict[str, Any]:
        """Returns historical containment rate and adaptive safety multiplier for forward strangle wings."""
        with self._get_connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = [dict(r) for r in conn.execute(
                "SELECT contained, realized_net_pts FROM forward_strike_forecasts WHERE status = 'EVALUATED' ORDER BY target_expiry DESC LIMIT 30"
            ).fetchall()]
            pending_cnt = conn.execute(
                "SELECT COUNT(*) FROM forward_strike_forecasts WHERE status = 'PENDING'"
            ).fetchone()[0]
        n_eval = len(rows)
        if n_eval == 0:
            return {
                "total_evaluated": 0,
                "pending_count": int(pending_cnt),
                "win_rate_pct": None,
                "avg_net_pts": None,
                "safety_multiplier": 1.0,
            }
        wins = sum(1 for r in rows if int(r.get("contained") or 0) == 1)
        win_rate = round((wins / n_eval) * 100.0, 1)
        avg_pts = round(sum(float(r.get("realized_net_pts") or 0.0) for r in rows) / n_eval, 2)
        # Closed-loop calibration: widen wings if containment < 75%, gently tighten if >= 90%
        mult = 1.0
        if n_eval >= 3:
            if win_rate < 65.0:
                mult = 1.20
            elif win_rate < 75.0:
                mult = 1.10
            elif win_rate >= 90.0:
                mult = 0.95
        return {
            "total_evaluated": n_eval,
            "pending_count": int(pending_cnt),
            "win_rate_pct": win_rate,
            "avg_net_pts": avg_pts,
            "safety_multiplier": mult,
        }

    def _book_exit(
        self, c: sqlite3.Connection, row: Dict[str, Any], exit_p: float, close_reason: str,
        exit_source: str, action: str, note: str, now_str: str, today_str: str,
        probation_notes: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Close one holding and book it once. Returns None if it was already closed.

        The status change is claimed first, so a repeat or concurrent call cannot book twice.
        The caller owns the transaction.
        """
        from cost_and_tax_model import default_tax_profile
        import exit_aging

        ticker = row["ticker"]
        cur = c.execute(
            "UPDATE stocks SET status = 'CLOSED', action = ?, probation_notes = COALESCE(?, probation_notes), "
            "updated_at = ? WHERE ticker = ? AND status != 'CLOSED'",
            (action, probation_notes, now_str, ticker))
        if cur.rowcount != 1:
            return None
        entry_p = float(row.get("entry_price") or 0.0)
        cap = float(row.get("capital_inr") or 100000.0)
        shares = int(cap // entry_p) if entry_p > 0 else 0
        gross = round((exit_p - entry_p) * shares, 2)
        tax = round(max(0.0, gross * default_tax_profile.stcg_effective_rate), 2)
        trade = {
            "ticker": ticker, "shares_qty": shares, "entry_price": entry_p, "exit_price": exit_p,
            "gross_pnl": gross, "stcg_tax": tax, "net_pnl": round(gross - tax, 2),
            "close_reason": close_reason, "closed_at": now_str, "session_date": today_str,
            "asset_type": str(row.get("asset_type") or "SWING"), "exit_source": exit_source,
            "directive_date": exit_aging.first_seen(ticker),
        }
        c.execute(
            f"INSERT INTO swing_realized_trades ({', '.join(trade)}) VALUES ({', '.join('?' * len(trade))})",
            tuple(trade.values()))
        c.execute(
            "INSERT INTO trade_history (ticker, event_type, price, timestamp, notes) VALUES (?, 'REMOVED_EXIT', ?, ?, ?)",
            (ticker, exit_p, now_str, note.format(net=trade["net_pnl"])))
        return trade

    def _settle_swing_rows(
        self,
        c: sqlite3.Connection,
        rows: List[Dict[str, Any]],
        close_reason: str,
        note_prefix: str,
        now_str: str,
        today_str: str,
        exit_source: str = "AUTO_STOP",
        max_per_day: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Engine-initiated closes (pillars and swings), capped per day."""
        import exit_aging

        settled: List[Dict[str, Any]] = []
        cap = max_per_day
        if cap is not None:
            done = c.execute(
                "SELECT COUNT(*) FROM swing_realized_trades WHERE session_date = ? "
                "AND exit_source IN ('AUTO_STOP', 'AUTO_TARGET')", (today_str,)).fetchone()[0]
            cap = max(0, cap - done)
        for r in rows:
            if cap is not None and len(settled) >= cap:
                _logger.warning("[SETTLE_CIRCUIT] Daily auto-settle limit reached; %s left open.", r["ticker"])
                continue
            exit_p = float(r.get("current_spot") or 0.0)
            trade = self._book_exit(
                c, r, exit_p, close_reason, exit_source, close_reason,
                f"{note_prefix} at ₹{exit_p:.2f} (Net ₹{{net:+,.2f}})", now_str, today_str)
            if trade:
                settled.append(trade)
        c.commit()
        for trade in settled:
            exit_aging.clear_ticker(trade["ticker"])
        return settled

    def _settle_candidates(
        self, rows: List[Dict[str, Any]], only_tickers: Optional[set], now_dt: datetime
    ) -> List[Dict[str, Any]]:
        """Fail-safe filter: fetched fresh, and a price that is not obviously a bad tick."""
        from exit_settlement import env_int

        max_age = env_int("SUTRANA_SETTLE_SPOT_MAX_AGE_SEC", 900)
        out = []
        for r in rows:
            spot = float(r.get("current_spot") or 0.0)
            floor = float(r.get("safe_floor") or 0.0)
            if only_tickers is not None and str(r["ticker"]).upper() not in only_tickers:
                continue
            try:
                seen = datetime.strptime(str(r.get("spot_updated_at"))[:19], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            if (now_dt.replace(tzinfo=None) - seen).total_seconds() > max_age:
                continue
            if spot <= 0 or spot < 0.5 * floor:
                _logger.warning("[SETTLE_PRICE] Implausible price %.2f for %s; not booked.", spot, r["ticker"])
                continue
            out.append(r)
        return out

    def settle_breached_swings(
        self,
        session_date: Optional[str] = None,
        conn: Optional[sqlite3.Connection] = None,
        only_tickers: Optional[set] = None,
    ) -> List[Dict[str, Any]]:
        """
        Books pillars and swings that stay below safe_floor for the required number of intervals.
        Callers must apply exit_settlement.gate() first (hours, stale data, test/dry run, kill switch).
        """
        from exit_settlement import env_int

        _now_ist = now_ist()
        now_str = _now_ist.strftime("%Y-%m-%d %H:%M:%S")
        today_str = (session_date or _now_ist.strftime("%Y-%m-%d"))[:10]
        need = max(1, env_int("SUTRANA_SETTLE_CONFIRM_INTERVALS", 2))
        gap = env_int("SUTRANA_SETTLE_CONFIRM_MIN_GAP_SEC", 300)

        def _run(c: sqlite3.Connection) -> List[Dict[str, Any]]:
            c.row_factory = sqlite3.Row
            rows = [dict(r) for r in c.execute(
                "SELECT * FROM stocks WHERE status = 'PRE_REMOVAL_WARNING' AND current_spot < safe_floor"
            ).fetchall()]
            confirmed = []
            for r in self._settle_candidates(rows, only_tickers, _now_ist):
                count, seen = int(r.get("breach_count") or 0), str(r.get("breach_seen_at") or "")
                if not seen.startswith(now_str[:10]):
                    count, seen = 0, ""
                if not seen or (
                    datetime.strptime(now_str, "%Y-%m-%d %H:%M:%S")
                    - datetime.strptime(seen, "%Y-%m-%d %H:%M:%S")
                ).total_seconds() >= gap:
                    count += 1
                    c.execute("UPDATE stocks SET breach_count = ?, breach_seen_at = ? WHERE ticker = ?",
                              (count, now_str, r["ticker"]))
                if count >= need:
                    confirmed.append(r)
            return self._settle_swing_rows(
                c, confirmed, "STOP_BREACH_EXIT", "Stage-2 Stop Breach Exit", now_str, today_str,
                exit_source="AUTO_STOP", max_per_day=env_int("SUTRANA_SETTLE_MAX_PER_DAY", 3),
            )

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def settle_target_achieved_swings(
        self,
        decisions_by_ticker: Dict[str, str],
        session_date: Optional[str] = None,
        conn: Optional[sqlite3.Connection] = None,
        only_tickers: Optional[set] = None,
    ) -> List[Dict[str, Any]]:
        """
        Target-Achieved Exit & Runner Promotion:
        - Closes SWING stocks at >= 100% target when action_directive == 'FULL_SETTLE'
          (no strong hold signal for further gains), moving them to swing_realized_trades
          and marking status = 'CLOSED' so they drop out of future scheduled runs.
        - If action_directive == 'HOLD' (Strong Hold Runner), keeps the position open
          and ratchets safe_floor to max(safe_floor, 97% of current_spot) to lock gains.
        """
        _now_ist = now_ist()
        now_str = _now_ist.strftime("%Y-%m-%d %H:%M:%S")
        today_str = (session_date or _now_ist.strftime("%Y-%m-%d"))[:10]

        from exit_settlement import env_int

        def _run(c: sqlite3.Connection) -> List[Dict[str, Any]]:
            c.row_factory = sqlite3.Row
            rows = [dict(r) for r in c.execute(
                "SELECT * FROM stocks WHERE status NOT IN ('CLOSED', 'PRE_REMOVAL_WARNING') AND current_spot >= target_price"
            ).fetchall()]
            rows = self._settle_candidates(rows, only_tickers, _now_ist)
            if not rows:
                return []

            to_close: List[Dict[str, Any]] = []
            for r in rows:
                ticker = r["ticker"]
                directive = decisions_by_ticker.get(ticker, "")
                if directive == "FULL_SETTLE":
                    to_close.append(r)
                elif directive == "HOLD":
                    spot = float(r.get("current_spot") or 0.0)
                    old_floor = float(r.get("safe_floor") or 0.0)
                    trail_floor = max(old_floor, round(spot * 0.97, 2))
                    c.execute(
                        "UPDATE stocks SET action = 'RUNNER_HOLD', safe_floor = ?, updated_at = ? WHERE ticker = ?",
                        (trail_floor, now_str, ticker)
                    )
            if not to_close:
                c.commit()
                return []
            return self._settle_swing_rows(
                c, to_close, "TARGET_ACHIEVED_EXIT", "Target Achieved Exit", now_str, today_str,
                exit_source="AUTO_TARGET", max_per_day=env_int("SUTRANA_SETTLE_MAX_PER_DAY", 3),
            )

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_realized_swing_trades(self, session_date: Optional[str] = None) -> List[Dict[str, Any]]:
        """Returns realized swing exits for the given session date (or today IST)."""
        target_d = (session_date or now_ist().strftime("%Y-%m-%d"))[:10]
        with self._get_connection() as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute(
                "SELECT * FROM swing_realized_trades WHERE session_date = ? ORDER BY id ASC",
                (target_d,)
            ).fetchall()]

    def get_index_heavyweights(self) -> List[Dict[str, Any]]:
        """All pillar rows, held or not: the index signal must not change because a holding was exited."""
        with self._get_connection() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM stocks WHERE asset_type = 'HEAVYWEIGHT' ORDER BY weight_pct DESC").fetchall()]
        for d in rows:
            d["callout_price"] = d["entry_price"]
        return rows

    def get_heavyweights(self) -> List[Dict[str, Any]]:
        """Returns active index heavyweight anchors with dynamically calculated days_active in IST trading days."""
        result = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM stocks WHERE asset_type = 'HEAVYWEIGHT' AND status != 'CLOSED' ORDER BY weight_pct DESC")
            for r in cursor.fetchall():
                d = dict(r)
                callout_dt = datetime.strptime(d["callout_date"], "%Y-%m-%d").date()
                d["days_active"] = count_trading_days(callout_dt)
                d["callout_price"] = d["entry_price"]
                result.append(d)
        return result

    def get_swing_assets(self) -> List[Dict[str, Any]]:
        """Returns active swing positions with dynamically calculated days_active in IST trading days and probation checks."""
        result = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM stocks WHERE asset_type = 'SWING' AND status != 'CLOSED' ORDER BY callout_date ASC")
            for r in cursor.fetchall():
                d = dict(r)
                callout_dt = datetime.strptime(d["callout_date"], "%Y-%m-%d").date()
                d["days_active"] = count_trading_days(callout_dt)
                
                # Floor check for Two-Stage Graceful Pre-Removal (persists status to DB if breached)
                if d["current_spot"] < d["safe_floor"] and d["status"] != "PRE_REMOVAL_WARNING":
                    d["status"] = "PRE_REMOVAL_WARNING"
                    d["action"] = "PRE_REMOVAL_WARNING"
                result.append(d)
        return result

    def _get_market_phase(
        self,
        now_dt: Optional[datetime] = None,
        expiring: bool = False,
    ) -> Tuple[str, bool]:
        """
        Determines current market phase based on IST time and exchange_specs.session_times.
        Returns tuple: (phase_name: str, should_show_active: bool)
        """
        now = now_dt or now_ist()
        if now.weekday() in (5, 6):
            return ("CLOSED_WEEKEND", False)

        def _hm_tuple(hhmm: Optional[str]) -> Optional[Tuple[int, int]]:
            if not hhmm or ":" not in str(hhmm):
                return None
            parts = str(hhmm).split(":")
            return (int(parts[0]), int(parts[1]))

        from exchange_specs import session_times
        specs = session_times(now.date(), expiring=expiring)
        cash_close_hm = _hm_tuple(specs.get("cash_close")) or (15, 30)
        cas_end_hm = _hm_tuple(specs.get("cas_end"))
        fno_close_hm = _hm_tuple(specs.get("fno_close")) or cash_close_hm

        hm = (now.hour, now.minute)
        if hm < (9, 0):
            return ("PRE_MARKET", False)
        elif hm < (9, 15):
            return ("PRE_OPEN_AUCTION", True)
        elif hm < cash_close_hm:
            return ("MARKET_HOURS", True)
        elif cas_end_hm is not None and hm < cas_end_hm:
            return ("CLOSING_AUCTION", True)
        elif hm < fno_close_hm:
            return ("FNO_EXTENDED_SESSION", True)
        elif hm <= (16, 30):
            return ("POST_MARKET", False)
        else:
            return ("AFTER_HOURS", False)

    def get_options_legs(self) -> List[Dict[str, Any]]:
        """Returns active option strangle wings."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM options_legs WHERE status = 'ACTIVE'")
            rows = [dict(r) for r in cursor.fetchall()]

        phase_name, should_show_active = self._get_market_phase()
        _now_ist = now_ist()
        for d in rows:
            d["market_phase"] = phase_name
            if should_show_active and d["action"] in ("CLOSED_SETTLED",) and d["status"] in ("SETTLED",):
                # --- FIX H6: Check if leg is possibly expired before flipping to ACTIVE ---
                possibly_expired = False
                updated_at_str = d.get("updated_at", "")
                if updated_at_str:
                    try:
                        updated_dt = datetime.strptime(updated_at_str, "%Y-%m-%d %H:%M:%S")
                        age_days = (_now_ist.replace(tzinfo=None) - updated_dt).days
                        if age_days > 7:
                            possibly_expired = True
                    except ValueError:
                        possibly_expired = True

                d["action"] = "ACTIVE_TRACKING"
                d["status"] = "ACTIVE"
                # FIX H6: Mark premiums as seed data so report assembler can show disclaimer
                d["premium_note"] = "SEED_DATA — live premiums not yet fetched"
                if possibly_expired:
                    d["possibly_expired"] = True
                    d["premium_note"] = "SEED_DATA — leg possibly expired (>7 days since last update)"
        return rows

    def add_stock(
        self,
        ticker: str,
        asset_type: str,
        entry_price: float,
        safe_floor: float,
        target_price: float,
        callout_date: Optional[str] = None,
        capital_inr: float = 100000.0,
        weight_pct: float = 0.0,
        action: str = "ACTIVE_ACCUMULATION"
    ):
        """Registers a new stock trigger into SQLite with timestamp and audit log."""
        ticker = ticker.upper().strip()
        asset_type = asset_type.upper().strip()
        callout_date = callout_date or now_ist().date().strftime("%Y-%m-%d")
        now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO stocks
            (ticker, asset_type, callout_date, entry_price, current_spot, safe_floor, target_price, capital_inr, weight_pct, status, action, probation_notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, '', ?, ?)
            """, (ticker, asset_type, callout_date, entry_price, entry_price, safe_floor, target_price, capital_inr, weight_pct, action, now_str, now_str))

            cursor.execute("""
            INSERT INTO trade_history (ticker, event_type, price, timestamp, notes)
            VALUES (?, 'TRIGGER_CALLOUT', ?, ?, ?)
            """, (ticker, entry_price, now_str, f"Added to {asset_type} basket at ₹{entry_price:.2f}"))
            conn.commit()

        _logger.info("[PORTFOLIO DB] Successfully triggered & saved: %s (%s) | Entry: ₹%.2f | Floor: ₹%.2f | Target: ₹%.2f | Date: %s", ticker, asset_type, entry_price, safe_floor, target_price, callout_date)
        self._maybe_sync_firebase()

    def remove_stock(self, ticker: str, exit_price: Optional[float] = None, reason: str = "Exit / Rollover"):
        """User-initiated close: books realized P&L once, in the same transaction as the removal."""
        import exit_aging

        ticker = ticker.upper().strip()
        _now = now_ist()
        now_str = _now.strftime("%Y-%m-%d %H:%M:%S")

        with self._get_connection() as conn:
            stock = conn.execute("SELECT * FROM stocks WHERE ticker = ?", (ticker,)).fetchone()
            if not stock:
                _logger.warning("[PORTFOLIO DB] Error: Ticker '%s' not found in active portfolio.", ticker)
                return False
            px = float(stock["current_spot"] if exit_price is None else exit_price)
            if px <= 0:
                _logger.warning("[PORTFOLIO DB] Exit price must be above zero; '%s' not removed.", ticker)
                return False
            trade = self._book_exit(
                conn, dict(stock), px, "MANUAL_EXIT", "MANUAL_REMOVE", "CLOSED_REMOVED",
                "Status: CLOSED. Reason: " + reason.replace("{", "{{").replace("}", "}}") + " (Net ₹{net:+,.2f})",
                now_str, now_str[:10], probation_notes=f"Removed: {reason}")
            if trade is None:
                _logger.warning("[PORTFOLIO DB] '%s' is already closed; nothing booked.", ticker)
                return False
            conn.commit()

        exit_aging.clear_ticker(ticker)
        _logger.info("[PORTFOLIO DB] Removed '%s' at ₹%.2f, net ₹%+.2f. Reason: %s", ticker, px, trade["net_pnl"], reason)
        self._maybe_sync_firebase()
        return True

    def update_spot(self, ticker: str, current_spot: float):
        """Updates live spot price and evaluates safe floor breach probation."""
        ticker = ticker.upper().strip()
        now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT safe_floor, target_price, status FROM stocks WHERE ticker = ?", (ticker,))
            row = cursor.fetchone()
            if not row:
                return

            if row["status"] == "CLOSED":
                # Keep the close reason and notes; only the price moves (index signal for pillars).
                cursor.execute("UPDATE stocks SET current_spot = ?, spot_updated_at = ? WHERE ticker = ?",
                               (current_spot, now_str, ticker))
                conn.commit()
                return
            if current_spot >= row["safe_floor"]:
                cursor.execute("UPDATE stocks SET breach_count = 0, breach_seen_at = NULL WHERE ticker = ?", (ticker,))

            new_status = row["status"]
            notes = ""
            event_type = None
            if current_spot < row["safe_floor"] and row["status"] != "CLOSED":
                new_status = "PRE_REMOVAL_WARNING"
                notes = f"Floor breach at ₹{current_spot:.2f} < ₹{row['safe_floor']:.2f}"
                if row["status"] != "PRE_REMOVAL_WARNING":
                    event_type = "PRE_REMOVAL_WARNING"
            elif current_spot >= row["target_price"] and row["status"] != "CLOSED":
                new_status = "TARGET_ACHIEVED"
                notes = f"Target hit at ₹{current_spot:.2f} >= ₹{row['target_price']:.2f}"
                if row["status"] != "TARGET_ACHIEVED":
                    event_type = "TARGET_HIT"

            action_val = "PRE_REMOVAL_WARNING" if new_status == "PRE_REMOVAL_WARNING" else "HOLD"
            cursor.execute("""
            UPDATE stocks 
            SET current_spot = ?, status = ?, action = ?, probation_notes = ?, updated_at = ?, spot_updated_at = ?
            WHERE ticker = ?
            """, (current_spot, new_status, action_val, notes, now_str, now_str, ticker))

            if event_type:
                cursor.execute("""
                INSERT INTO trade_history (ticker, event_type, price, timestamp, notes)
                VALUES (?, ?, ?, ?, ?)
                """, (ticker, event_type, current_spot, now_str, notes))
            conn.commit()

        # Phase B8: Sync exported JSON snapshot for live dashboard
        try:
            self.export_json()
        except (OSError, TypeError, ValueError, sqlite3.Error) as _e:
            _logger.debug("export_json sync skipped: %s", _e)

    # -------------------------------------------------------------------------
    # DORMANT / OPTIONAL FIREBASE CLOUD MIRROR STRUCTURE
    # -------------------------------------------------------------------------
    def export_firebase_schema(self) -> Dict[str, Any]:
        """Prepares a cloud-ready JSON structure compatible with Firebase Realtime Database."""
        return {
            "metadata": {
                "last_synced": now_ist().isoformat(),
                "engine_version": "V19 Multi-MCP",
                "database_driver": "sqlite3"
            },
            "heavyweights": self.get_heavyweights(),
            "swing_assets": self.get_swing_assets(),
            "options_legs": self.get_options_legs()
        }

    def export_json(self, out_path: Optional[str] = None) -> Dict[str, Any]:
        """Exports current SQLite portfolio tables to a JSON file for the Web UI."""
        if out_path is None:
            out_path = os.path.join(os.path.dirname(os.path.abspath(self.db_path)), "portfolio_state.json")
        payload = self.export_firebase_schema()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM trade_history ORDER BY id DESC LIMIT 50")
            payload["trade_history"] = [dict(r) for r in cursor.fetchall()]
        atomic_write_json(out_path, payload)
        return payload

    def _maybe_sync_firebase(self):
        """
        Dormant Cloud Sync: Only runs if explicitly enabled in .env:
        FIREBASE_SYNC_ENABLED=true
        FIREBASE_DB_URL=https://<your-project>.firebaseio.com/portfolio.json
        """
        sync_enabled = os.getenv("FIREBASE_SYNC_ENABLED", "false").lower() in ("true", "1", "yes")
        firebase_url = os.getenv("FIREBASE_DB_URL", "").strip()

        if not sync_enabled or not firebase_url:
            return  # Kept dormant by default as requested

        import urllib.request
        try:
            payload = json.dumps(self.export_firebase_schema()).encode("utf-8")
            req = urllib.request.Request(firebase_url, data=payload, headers={"Content-Type": "application/json"}, method="PUT")
            with urllib.request.urlopen(req, timeout=5) as resp:
                if resp.status == 200:
                    _logger.info("[FIREBASE SYNC] Mirrored portfolio state to Firebase Realtime DB (%s).", resp.status)
        except Exception as e:
            _logger.warning("[FIREBASE SYNC WARNING] Cloud mirror skipped: %s", e)

    # ── ENH-14 Phase 2: Isolated Paper/Shadow Multi-Horizon Book & Feedback Stats ─────────
    def get_paper_horizon_legs(
        self,
        status: Optional[str] = "PAPER_OPEN",
        underlying: Optional[str] = None,
        horizon_tag: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieves paper/shadow multi-horizon legs (never mixed into active F&O margin/tax)."""
        with self._get_connection() as conn:
            clauses = []
            params: List[Any] = []
            if status:
                clauses.append("status = ?")
                params.append(status)
            if underlying:
                clauses.append("UPPER(underlying) = ?")
                params.append(underlying.upper())
            if horizon_tag:
                clauses.append("UPPER(horizon_tag) = ?")
                params.append(horizon_tag.upper())
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                f"SELECT * FROM paper_horizon_legs {where_sql} ORDER BY horizon_tag, expiry_date, strike_price",
                tuple(params),
            ).fetchall()
            return [dict(r) for r in rows]

    def open_paper_horizon_strangle(
        self,
        underlying: str,
        horizon_tag: str,
        expiry_date: str,
        ce_strike: float,
        ce_prem: float,
        pe_strike: float,
        pe_prem: float,
        ce_inst: str = "",
        pe_inst: str = "",
        now_str: Optional[str] = None,
    ) -> bool:
        """Opens a PAPER_OPEN strangle pair for (underlying, horizon_tag) if none is currently open."""
        if ce_prem <= 0 or pe_prem <= 0 or ce_strike <= 0 or pe_strike <= 0:
            return False
        u_norm = "BANKNIFTY" if "BANK" in str(underlying).upper() else "NIFTY"
        h_tag = str(horizon_tag).upper().strip()
        exp_s = str(expiry_date)[:10]
        ts = now_str or now_ist().strftime("%Y-%m-%d %H:%M:%S")
        from exchange_specs import current_lot_size
        lot_sz = current_lot_size(u_norm)
        u_label = "Bank Nifty" if u_norm == "BANKNIFTY" else "Nifty"

        with self._get_connection() as conn:
            existing = conn.execute(
                "SELECT COUNT(*) FROM paper_horizon_legs WHERE UPPER(underlying) = ? AND UPPER(horizon_tag) = ? AND status = 'PAPER_OPEN'",
                (u_norm, h_tag),
            ).fetchone()[0]
            if existing > 0:
                return False
            for otype, k_val, p_val, inst in (("CE", ce_strike, ce_prem, ce_inst), ("PE", pe_strike, pe_prem, pe_inst)):
                name = f"[PAPER {h_tag}] {u_label} {int(k_val):,} {otype} ({exp_s})"
                conn.execute(
                    """
                    INSERT OR REPLACE INTO paper_horizon_legs
                    (name, underlying, horizon_tag, execution_mode, expiry_date, strike_price, option_type,
                     lot_size, lot_qty, entry_prem, prev_prem, curr_prem, status, exit_reason, entered_at, updated_at, closed_at, instrument_id)
                    VALUES (?, ?, ?, 'PAPER', ?, ?, ?, ?, ?, ?, ?, ?, 'PAPER_OPEN', '', ?, ?, '', ?)
                    """,
                    (name, u_norm, h_tag, exp_s, float(k_val), otype, lot_sz, lot_sz, float(p_val), float(p_val), float(p_val), ts, ts, inst),
                )
            conn.commit()
        return True

    def mark_and_manage_paper_horizon_legs(
        self,
        quotes_by_inst: Optional[Dict[str, float]] = None,
        spot_map: Optional[Dict[str, float]] = None,
        now_str: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Marks open PAPER legs from live quotes and auto-exits at the shared
        harvest decay (SA-12: OPTION_HARVEST_DECAY_PCT, default 50%), 2.0x stop, or expiry."""
        # SA-12: local import -- interval_feedback_loop is not a PM dependency
        # at module load; fall back to the execution value if unavailable.
        try:
            from interval_feedback_loop import OPTION_HARVEST_DECAY_PCT as _harvest_decay_pct
        except Exception:
            _harvest_decay_pct = 50.0
        q_map = quotes_by_inst or {}
        ts = now_str or now_ist().strftime("%Y-%m-%d %H:%M:%S")
        today_s = ts[:10]
        closed_events: List[Dict[str, Any]] = []
        with self._get_connection() as conn:
            rows = conn.execute("SELECT * FROM paper_horizon_legs WHERE status = 'PAPER_OPEN'").fetchall()
            for r in rows:
                leg = dict(r)
                inst = str(leg.get("instrument_id") or "")
                ep = float(leg["entry_prem"])
                cp = float(leg["curr_prem"])
                new_p = float(q_map[inst]) if inst and inst in q_map and float(q_map[inst]) > 0 else cp
                exp_s = str(leg.get("expiry_date") or "")[:10]
                exit_reason = ""
                if exp_s and exp_s < today_s:
                    exit_reason = "EXPIRED_SETTLED"
                elif ep > 0 and new_p <= ep * (1.0 - _harvest_decay_pct / 100.0):
                    # SA-12: shared OPTION_HARVEST_DECAY_PCT (reason string kept
                    # as HARVEST_50_DECAY -- it names the rule, incl. history rows)
                    exit_reason = "HARVEST_50_DECAY"
                elif ep > 0 and new_p >= ep * 2.00:
                    exit_reason = "STOP_2X_CREDIT"
                if exit_reason:
                    conn.execute(
                        "UPDATE paper_horizon_legs SET prev_prem = ?, curr_prem = ?, status = 'PAPER_CLOSED', exit_reason = ?, updated_at = ?, closed_at = ? WHERE name = ?",
                        (cp, new_p, exit_reason, ts, ts, leg["name"]),
                    )
                    qty = int(leg.get("lot_qty") or leg.get("lot_size") or 0)
                    realized_inr = round((ep - new_p) * qty, 2)
                    credit_inr = round(ep * qty, 2)
                    decay_pct = round(((ep - new_p) / ep) * 100.0, 2) if ep > 0 else 0.0
                    leg["curr_prem"] = new_p
                    leg["status"] = "PAPER_CLOSED"
                    leg["exit_reason"] = exit_reason
                    leg["realized_pnl_inr"] = realized_inr
                    leg["entry_credit_inr"] = credit_inr
                    leg["decay_pct"] = decay_pct
                    closed_events.append(leg)
                else:
                    conn.execute(
                        "UPDATE paper_horizon_legs SET prev_prem = ?, curr_prem = ?, updated_at = ? WHERE name = ?",
                        (cp, new_p, ts, leg["name"]),
                    )
            conn.commit()
        # V-47: Record exactly one feedback observation per closed paper trade (never on open snapshots)
        for c_leg in closed_events:
            contained = (c_leg.get("exit_reason") != "STOP_2X_CREDIT") and (float(c_leg.get("realized_pnl_inr", 0.0)) > 0)
            self.record_horizon_feedback(
                horizon_tag=str(c_leg.get("horizon_tag") or "W1"),
                underlying=str(c_leg.get("underlying") or "NIFTY"),
                contained=contained,
                decay_pct=float(c_leg.get("decay_pct") or 0.0),
                realized_pnl_inr=float(c_leg.get("realized_pnl_inr") or 0.0),
                entry_credit_inr=float(c_leg.get("entry_credit_inr") or 0.0),
                reason=f"Closed {c_leg.get('name')} ({c_leg.get('exit_reason')})",
                now_str=ts,
            )
        return closed_events

    @staticmethod
    def _wilson_lower_bound_pct(wins: int, n: int, z: float = 1.96) -> float:
        """95% Wilson score interval lower bound in percent."""
        if n <= 0:
            return 0.0
        import math as _m
        p = wins / n
        z2 = z * z
        denom = 1.0 + z2 / n
        center = p + z2 / (2.0 * n)
        margin = z * _m.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)
        return round(max(0.0, (center - margin) / denom) * 100.0, 2)

    def record_horizon_feedback(
        self,
        horizon_tag: str,
        underlying: str,
        contained: bool,
        decay_pct: float,
        promotion_ready: Optional[bool] = None,
        reason: str = "",
        now_str: Optional[str] = None,
        realized_pnl_inr: float = 0.0,
        entry_credit_inr: float = 0.0,
        baseline_containment_pct: float = 80.0,
    ) -> Dict[str, Any]:
        """
        V-47: Updates per-horizon stats once per CLOSED paper trade with realized INR/lot,
        premium multiple, Wilson lower bound vs baseline containment, expectancy, and tail check.
        """
        h_tag = str(horizon_tag).upper().strip()
        u_norm = "BANKNIFTY" if "BANK" in str(underlying).upper() else "NIFTY"
        ts = now_str or now_ist().strftime("%Y-%m-%d %H:%M:%S")
        today_d = ts[:10]
        DAILY_CAP = 0.03
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM horizon_feedback_stats WHERE horizon_tag = ? AND underlying = ?",
                (h_tag, u_norm),
            ).fetchone()
            if row:
                d = dict(row)
                n_prev = int(d["sample_count"])
                wins_prev = int(d["containment_wins"])
                avg_prev = float(d["avg_decay_pct"])
                tot_inr_prev = float(d.get("total_realized_inr") or 0.0)
                avg_cred_prev = float(d.get("avg_credit_inr") or 0.0)
                try:
                    worst_list = json.loads(d.get("worst_losses_json") or "[]")
                except Exception:
                    worst_list = []
                prev_mult = float(d["safety_multiplier"])
                last_m_date = str(d.get("last_mult_update_date") or "")[:10]
                daily_delta = float(d.get("daily_mult_delta") or 0.0) if last_m_date == today_d else 0.0
                n_new = n_prev + 1
                wins_new = wins_prev + (1 if contained else 0)
                win_rate = round((wins_new / n_new) * 100.0, 2)
                avg_decay = round(((avg_prev * n_prev) + float(decay_pct)) / n_new, 2)
                tot_inr = round(tot_inr_prev + float(realized_pnl_inr), 2)
                avg_cred = round(((avg_cred_prev * n_prev) + float(entry_credit_inr)) / n_new, 2)
            else:
                prev_mult = 1.0
                daily_delta = 0.0
                n_new = 1
                wins_new = 1 if contained else 0
                win_rate = 100.0 if contained else 0.0
                avg_decay = round(float(decay_pct), 2)
                tot_inr = round(float(realized_pnl_inr), 2)
                avg_cred = round(float(entry_credit_inr), 2)
                worst_list = []

            # V-48: Shrinkage toward 1.0 + sample-size shrinkage + daily change cap (<= +-0.03/day)
            shrunk_base = 1.0 + (prev_mult - 1.0) * 0.90
            shrink_w = n_new / (n_new + 10.0)
            raw_step = 0.0
            if not contained and win_rate < 60.0:
                raw_step = 0.03 * shrink_w
            elif contained and win_rate >= 80.0 and avg_decay > 0:
                raw_step = -0.02 * shrink_w
            target_mult = shrunk_base + raw_step
            desired_delta = target_mult - prev_mult
            max_up = max(0.0, DAILY_CAP - daily_delta)
            max_dn = min(0.0, -DAILY_CAP - daily_delta)
            capped_delta = max(max_dn, min(max_up, desired_delta))
            mult = max(0.90, min(1.30, round(prev_mult + capped_delta, 4)))
            new_daily_delta = round(daily_delta + (mult - prev_mult), 4)

            worst_list.append(round(float(realized_pnl_inr), 2))
            worst_5 = sorted(worst_list)[:5]
            worst_5_avg = round(sum(worst_5) / len(worst_5), 2) if worst_5 else 0.0
            max_loss_inr = round(min(worst_5), 2) if worst_5 else 0.0
            expectancy_inr = round(tot_inr / n_new, 2)
            wilson_low = self._wilson_lower_bound_pct(wins_new, n_new)
            tail_ok = True
            if avg_cred > 0:
                tail_ok = (worst_5_avg >= -1.5 * avg_cred) and (max_loss_inr >= -2.5 * avg_cred)
            else:
                tail_ok = (max_loss_inr >= 0.0) or (expectancy_inr > 0 and worst_5_avg >= -3.0 * expectancy_inr)

            computed_ready = (
                n_new >= 30
                and wilson_low > float(baseline_containment_pct)
                and expectancy_inr > 0.0
                and tail_ok
            )
            is_ready = computed_ready if promotion_ready is None else bool(promotion_ready and computed_ready)
            conn.execute(
                """
                INSERT OR REPLACE INTO horizon_feedback_stats
                (horizon_tag, underlying, sample_count, containment_wins, containment_win_rate,
                 avg_decay_pct, total_realized_inr, avg_credit_inr, expectancy_inr, worst_losses_json,
                 max_loss_inr, wilson_low_pct, last_mult_update_date, daily_mult_delta,
                 safety_multiplier, promotion_ready, last_reason, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    h_tag, u_norm, n_new, wins_new, win_rate, avg_decay, tot_inr, avg_cred,
                    expectancy_inr, json.dumps(worst_5), max_loss_inr, wilson_low,
                    today_d, new_daily_delta, mult, 1 if is_ready else 0, reason, ts,
                ),
            )
            conn.commit()
        return {
            "horizon_tag": h_tag,
            "underlying": u_norm,
            "sample_count": n_new,
            "containment_win_rate": win_rate,
            "wilson_low_pct": wilson_low,
            "avg_decay_pct": avg_decay,
            "expectancy_inr": expectancy_inr,
            "max_loss_inr": max_loss_inr,
            "worst_5_avg_inr": worst_5_avg,
            "safety_multiplier": mult,
            "promotion_ready": is_ready,
        }

    def get_horizon_feedback_stats(self) -> List[Dict[str, Any]]:
        """Returns all per-horizon learning metrics."""
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM horizon_feedback_stats ORDER BY underlying, horizon_tag"
            ).fetchall()
            return [dict(r) for r in rows]

    @staticmethod
    def get_next_horizon_expiry(underlying: str, current_expiry: Optional[str] = None) -> str:
        """
        ENH-14 Phase 3: Resolves the next forward expiry (W1 for NIFTY, M2 for BANKNIFTY)
        for calendar rolls when W0/M1 approaches expiry or high gamma.
        """
        from exchange_specs import next_expiry, normalize_underlying
        und = normalize_underlying(underlying)
        kind = "weekly" if und == "NIFTY" else "monthly"
        try:
            base_d = datetime.strptime(str(current_expiry or "")[:10], "%Y-%m-%d").date()
        except ValueError:
            base_d = now_ist().date()
        probe = base_d + timedelta(days=2)
        return next_expiry(und, probe, kind, _get_holidays_set(probe.year)).strftime("%Y-%m-%d")

    def promote_paper_horizon_to_active(
        self,
        horizon_tag: str,
        underlying: str,
        live_quote_map: Optional[Dict[str, Any]] = None,
        now_str: Optional[str] = None,
        spread_map: Optional[Dict[str, float]] = None,
        margin_provider: Optional[Any] = None,
        capital_cap: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """
        ENH-14 / V-49: Graduates PAPER_OPEN legs into ACTIVE options_legs ONLY when:
        (a) live quote > 0 is present (never falls back to paper curr_prem),
        (b) bid-ask spread <= 2.5%,
        (c) broker margin & configured TOTAL_FNO_CAPITAL_CAP (no hardcoded default) allow it,
        (d) no existing ACTIVE leg shares the same name (INSERT collision check).
        """
        h_tag = str(horizon_tag).upper().strip()
        u_norm = "BANKNIFTY" if "BANK" in str(underlying).upper() else "NIFTY"
        ts = now_str or now_ist().strftime("%Y-%m-%d %H:%M:%S")
        q_map = live_quote_map or {}
        sp_map = spread_map or {}
        u_label = "Bank Nifty" if u_norm == "BANKNIFTY" else "Nifty"

        cap_val = capital_cap
        if cap_val is None:
            _raw_cap = os.getenv("TOTAL_FNO_CAPITAL_CAP", "").strip()
            if _raw_cap:
                try:
                    cap_val = float(_raw_cap)
                except ValueError:
                    cap_val = None
        if cap_val is None or cap_val <= 0:
            return []

        promoted: List[Dict[str, Any]] = []
        with self._get_connection() as conn:
            cur_margin = float(
                conn.execute(
                    "SELECT COALESCE(SUM(min_margin_inr), 0.0) FROM options_legs WHERE status = 'ACTIVE'"
                ).fetchone()[0] or 0.0
            )
            rows = conn.execute(
                "SELECT * FROM paper_horizon_legs WHERE UPPER(horizon_tag) = ? AND UPPER(underlying) = ? AND status = 'PAPER_OPEN'",
                (h_tag, u_norm),
            ).fetchall()
            for r in rows:
                p_leg = dict(r)
                inst = str(p_leg.get("instrument_id") or "").strip()
                if not inst or inst not in q_map:
                    continue
                q_entry = q_map[inst]
                spread_pct = sp_map.get(inst)
                if isinstance(q_entry, dict):
                    prem = float(q_entry.get("last_price") or q_entry.get("ltp") or 0.0)
                    if spread_pct is None and q_entry.get("bid") and q_entry.get("ask"):
                        _b, _a = float(q_entry["bid"]), float(q_entry["ask"])
                        _mid = (_b + _a) / 2.0
                        if _mid > 0 and _a >= _b:
                            spread_pct = ((_a - _b) / _mid) * 100.0
                else:
                    prem = float(q_entry or 0.0)
                if prem <= 0:
                    continue
                if spread_pct is None or float(spread_pct) < 0 or float(spread_pct) > 2.5:
                    continue

                k_val = float(p_leg["strike_price"])
                ot = str(p_leg["option_type"]).upper()
                exp_s = str(p_leg["expiry_date"])[:10]
                lot_sz = int(p_leg.get("lot_size") or current_lot_size(u_norm))
                lot_qty = int(p_leg.get("lot_qty") or lot_sz)
                active_name = f"{u_label} {int(k_val):,} {ot}"

                # Collision check: never overwrite an existing ACTIVE leg of the same name
                collision = conn.execute(
                    "SELECT 1 FROM options_legs WHERE name = ? AND status = 'ACTIVE' LIMIT 1",
                    (active_name,),
                ).fetchone()
                if collision is not None:
                    continue

                # Broker margin lookup (no hardcoded default)
                margin_inr = None
                if callable(margin_provider):
                    try:
                        margin_inr = margin_provider(inst, lot_qty)
                    except Exception:
                        margin_inr = None
                if margin_inr is None or float(margin_inr) <= 0:
                    continue
                margin_inr = float(margin_inr)
                if (cur_margin + margin_inr) > (cap_val * 0.80):
                    continue

                conn.execute(
                    """
                    INSERT INTO options_legs
                    (name, lot_qty, entry_prem, prev_prem, curr_prem, min_margin_inr, action, status, updated_at,
                     underlying, expiry_date, strike_price, option_type, lots, lot_size, instrument_id, entered_at,
                     horizon_tag, execution_mode)
                    VALUES (?, ?, ?, ?, ?, ?, 'ACTIVE', 'ACTIVE', ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, 'ACTIVE')
                    """,
                    (active_name, lot_qty, prem, prem, prem, margin_inr, ts, u_norm, exp_s, k_val, ot, lot_sz, inst, ts, h_tag),
                )
                conn.execute(
                    "UPDATE paper_horizon_legs SET status = 'PROMOTED_ACTIVE', exit_reason = 'PROMOTED_TO_ACTIVE', updated_at = ?, closed_at = ? WHERE name = ?",
                    (ts, ts, p_leg["name"]),
                )
                cur_margin += margin_inr
                promoted.append({"name": active_name, "underlying": u_norm, "horizon_tag": h_tag, "expiry_date": exp_s, "entry_prem": prem, "margin_inr": margin_inr})
            conn.commit()
        return promoted

    # -------------------------------------------------------------------------
    # ENH-16 WP-A: DATA FOUNDATION (DAILY SNAPSHOTS, IV, CHAIN, REALIZED VOL, SLOs)
    # -------------------------------------------------------------------------
    def record_daily_market_snapshot(self, row: Dict[str, Any], conn: Optional[sqlite3.Connection] = None) -> None:
        """Persists a daily OHLC/VIX snapshot. Never fabricates values: missing bars remain NULL with source='MISSING_GAP'."""
        t_date = str(row.get("trading_date") or "").strip()[:10]
        if not t_date:
            raise ValueError("record_daily_market_snapshot requires trading_date")
        now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")

        def _num_or_none(val: Any) -> Optional[float]:
            if val in (None, "", "N/A", "NO_DATA"):
                return None
            f = float(val)
            return f if f > 0 else None

        n_c = _num_or_none(row.get("nifty_close"))
        bn_c = _num_or_none(row.get("banknifty_close"))
        vix = _num_or_none(row.get("india_vix"))
        src = str(row.get("source") or ("MISSING_GAP" if n_c is None else "LIVE_MCP"))

        def _run(c: sqlite3.Connection):
            c.execute("""
            INSERT INTO daily_market_snapshot (
                trading_date, nifty_open, nifty_high, nifty_low, nifty_close,
                banknifty_open, banknifty_high, banknifty_low, banknifty_close,
                india_vix, source, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trading_date) DO UPDATE SET
                nifty_open = COALESCE(excluded.nifty_open, daily_market_snapshot.nifty_open),
                nifty_high = COALESCE(excluded.nifty_high, daily_market_snapshot.nifty_high),
                nifty_low = COALESCE(excluded.nifty_low, daily_market_snapshot.nifty_low),
                nifty_close = COALESCE(excluded.nifty_close, daily_market_snapshot.nifty_close),
                banknifty_open = COALESCE(excluded.banknifty_open, daily_market_snapshot.banknifty_open),
                banknifty_high = COALESCE(excluded.banknifty_high, daily_market_snapshot.banknifty_high),
                banknifty_low = COALESCE(excluded.banknifty_low, daily_market_snapshot.banknifty_low),
                banknifty_close = COALESCE(excluded.banknifty_close, daily_market_snapshot.banknifty_close),
                india_vix = COALESCE(excluded.india_vix, daily_market_snapshot.india_vix),
                source = CASE
                    WHEN excluded.nifty_close IS NOT NULL THEN excluded.source
                    WHEN daily_market_snapshot.nifty_close IS NOT NULL THEN daily_market_snapshot.source
                    ELSE excluded.source
                END,
                updated_at = excluded.updated_at
            """, (
                t_date,
                _num_or_none(row.get("nifty_open")),
                _num_or_none(row.get("nifty_high")),
                _num_or_none(row.get("nifty_low")),
                n_c,
                _num_or_none(row.get("banknifty_open")),
                _num_or_none(row.get("banknifty_high")),
                _num_or_none(row.get("banknifty_low")),
                bn_c,
                vix,
                src,
                now_str,
                now_str,
            ))
            c.commit()

        if conn is not None:
            _run(conn)
        else:
            with self._get_connection() as c:
                _run(c)

    def backfill_daily_market_snapshots(self, bars: List[Dict[str, Any]], conn: Optional[sqlite3.Connection] = None) -> Dict[str, int]:
        """Backfills historical daily bars into daily_market_snapshot; records MISSING_GAP for empty/failed days without fabricating."""
        inserted = 0
        gaps = 0

        def _run(c: sqlite3.Connection):
            nonlocal inserted, gaps
            for bar in (bars or []):
                t_date = str(bar.get("trading_date") or bar.get("date") or "").strip()[:10]
                if not t_date:
                    continue
                n_close = bar.get("nifty_close")
                if n_close in (None, "", 0, 0.0, "N/A", "NO_DATA"):
                    bar_copy = dict(bar)
                    bar_copy["trading_date"] = t_date
                    bar_copy["source"] = "MISSING_GAP"
                    self.record_daily_market_snapshot(bar_copy, conn=c)
                    gaps += 1
                else:
                    bar_copy = dict(bar)
                    bar_copy["trading_date"] = t_date
                    bar_copy.setdefault("source", "BHAVCOPY_MCP")
                    self.record_daily_market_snapshot(bar_copy, conn=c)
                    inserted += 1

        if conn is not None:
            _run(conn)
        else:
            with self._get_connection() as c:
                _run(c)
        return {"inserted": inserted, "gaps": gaps}

    def get_daily_market_snapshots(self, limit: int = 1260, conn: Optional[sqlite3.Connection] = None) -> List[Dict[str, Any]]:
        """Returns ascending daily_market_snapshot rows (up to `limit` most recent trading dates)."""
        def _run(c: sqlite3.Connection):
            rows = c.execute(
                "SELECT * FROM (SELECT * FROM daily_market_snapshot ORDER BY trading_date DESC LIMIT ?) sub ORDER BY trading_date ASC",
                (int(limit),),
            ).fetchall()
            return [dict(r) for r in rows]

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_daily_snapshot_count(self, include_gaps: bool = False, conn: Optional[sqlite3.Connection] = None) -> int:
        """Returns count of daily_market_snapshot rows (excluding MISSING_GAP rows by default)."""
        sql = "SELECT COUNT(*) FROM daily_market_snapshot"
        if not include_gaps:
            sql += " WHERE nifty_close IS NOT NULL AND source != 'MISSING_GAP'"

        def _run(c: sqlite3.Connection) -> int:
            return int(c.execute(sql).fetchone()[0])

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def record_iv_snapshot(self, row: Dict[str, Any], conn: Optional[sqlite3.Connection] = None) -> None:
        """Persists an intraday or EOD IV term-structure/skew snapshot."""
        _now_ist = now_ist()
        t_date = str(row.get("trading_date") or _now_ist.strftime("%Y-%m-%d"))[:10]
        ts = str(row.get("timestamp") or _now_ist.strftime("%Y-%m-%d %H:%M:%S"))
        und = normalize_underlying(str(row.get("underlying") or "NIFTY"))
        htag = str(row.get("horizon_tag") or "W0")
        exp = str(row.get("expiry_date") or "")[:10]
        src = str(row.get("source") or "LIVE_MCP")

        def _opt_f(v: Any) -> Optional[float]:
            return float(v) if v not in (None, "", "N/A", "NO_DATA") else None

        def _run(c: sqlite3.Connection):
            c.execute("""
            INSERT INTO iv_snapshot (
                timestamp, trading_date, underlying, horizon_tag, expiry_date,
                atm_iv, put_25d_iv, call_25d_iv, forward_price, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trading_date, underlying, expiry_date, timestamp) DO UPDATE SET
                horizon_tag = excluded.horizon_tag,
                atm_iv = COALESCE(excluded.atm_iv, iv_snapshot.atm_iv),
                put_25d_iv = COALESCE(excluded.put_25d_iv, iv_snapshot.put_25d_iv),
                call_25d_iv = COALESCE(excluded.call_25d_iv, iv_snapshot.call_25d_iv),
                forward_price = COALESCE(excluded.forward_price, iv_snapshot.forward_price),
                source = excluded.source
            """, (
                ts, t_date, und, htag, exp,
                _opt_f(row.get("atm_iv")),
                _opt_f(row.get("put_25d_iv")),
                _opt_f(row.get("call_25d_iv")),
                _opt_f(row.get("forward_price")),
                src,
            ))
            c.commit()

        if conn is not None:
            _run(conn)
        else:
            with self._get_connection() as c:
                _run(c)

    def get_iv_snapshots(self, underlying: str = "NIFTY", limit: int = 252, conn: Optional[sqlite3.Connection] = None) -> List[Dict[str, Any]]:
        und = normalize_underlying(underlying)

        def _run(c: sqlite3.Connection):
            rows = c.execute(
                "SELECT * FROM iv_snapshot WHERE underlying = ? ORDER BY trading_date DESC, timestamp DESC LIMIT ?",
                (und, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_iv_snapshot_history(
        self, underlying: str = "NIFTY", horizon_tag: str = "W0", limit: int = 252,
        conn: Optional[sqlite3.Connection] = None,
    ) -> List[float]:
        """E7 (catalog, 2026-12-11): chronological ATM-IV history for one
        underlying/horizon — feeds the true IV percentile (vs VIX percentile).
        Ascending order; only positive atm_iv values."""
        und = normalize_underlying(underlying)
        htag = str(horizon_tag or "W0").upper()

        def _run(c: sqlite3.Connection) -> List[float]:
            rows = c.execute(
                "SELECT atm_iv FROM iv_snapshot WHERE underlying = ? AND horizon_tag = ? "
                "AND atm_iv IS NOT NULL AND atm_iv > 0 ORDER BY trading_date ASC, timestamp ASC LIMIT ?",
                (und, htag, int(limit)),
            ).fetchall()
            return [float(r[0]) for r in rows]

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_daily_close_vix_series(
        self, conn: Optional[sqlite3.Connection] = None
    ) -> tuple:
        """E4 (catalog, 2026-12-11): aligned (closes, vix) series from
        ``daily_market_snapshot`` for the WP-C walk-forward. Rows with a
        missing/invalid NIFTY close are dropped; missing VIX becomes None
        at that index (never fabricated). Returns (closes, vix_list, dropped)."""
        def _run(c: sqlite3.Connection) -> tuple:
            rows = c.execute(
                "SELECT trading_date, nifty_close, india_vix FROM daily_market_snapshot "
                "WHERE nifty_close IS NOT NULL AND nifty_close > 0 AND source != 'MISSING_GAP' "
                "ORDER BY trading_date ASC"
            ).fetchall()
            closes = [float(r[1]) for r in rows]
            vix = []
            for r in rows:
                try:
                    vix.append(float(r[2]) if r[2] is not None and float(r[2]) > 0 else None)
                except (TypeError, ValueError):
                    vix.append(None)
            total = c.execute(
                "SELECT COUNT(*) FROM daily_market_snapshot"
            ).fetchone()[0]
            return closes, vix, int(total) - len(closes)

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def compute_chain_history_context(
        self, trading_date: Optional[str] = None, conn: Optional[sqlite3.Connection] = None
    ) -> Dict[str, Any]:
        """E6 (catalog, 2026-12-11): history analysis over the per-interval
        ``chain_summary`` time-series (written every interval, previously read
        by nothing live). For NIFTY/BANKNIFTY: latest PCR/max-pain/walls/GEX,
        PCR percentile vs its own history (>=20 points, else None), and
        max-pain migration vs the first row of the day. Descriptive only."""
        def _pct(cur, hist):
            clean = [float(v) for v in hist if v is not None and float(v) > 0]
            if cur is None or len(clean) < 20:
                return None, len(clean)
            return round((sum(1 for v in clean if v <= float(cur)) / len(clean)) * 100.0, 1), len(clean)

        def _run(c: sqlite3.Connection) -> Dict[str, Any]:
            out: Dict[str, Any] = {}
            for und in ("NIFTY", "BANKNIFTY"):
                latest = c.execute(
                    "SELECT trading_date, timestamp, pcr_oi, pcr_vol, max_pain, "
                    "call_wall, put_wall, net_gex_cr, source FROM chain_summary "
                    "WHERE underlying = ? ORDER BY trading_date DESC, timestamp DESC LIMIT 1",
                    (und,),
                ).fetchone()
                if not latest:
                    out[und] = {"status": "NO_DATA", "rows": 0}
                    continue
                latest = dict(latest)
                hist = [r[0] for r in c.execute(
                    "SELECT pcr_oi FROM chain_summary WHERE underlying = ? "
                    "AND pcr_oi IS NOT NULL ORDER BY trading_date ASC, timestamp ASC LIMIT 500",
                    (und,),
                ).fetchall()]
                pcr_pct, n_hist = _pct(latest.get("pcr_oi"), hist)
                tdate = str(latest.get("trading_date") or trading_date or "")[:10]
                first_today = c.execute(
                    "SELECT max_pain FROM chain_summary WHERE underlying = ? AND trading_date = ? "
                    "ORDER BY timestamp ASC LIMIT 1",
                    (und, tdate),
                ).fetchone()
                mig = None
                if first_today and first_today[0] is not None and latest.get("max_pain") is not None:
                    mig = float(latest["max_pain"]) - float(first_today[0])
                out[und] = {
                    "status": "OK",
                    "trading_date": latest.get("trading_date"),
                    "timestamp": latest.get("timestamp"),
                    "pcr_oi": latest.get("pcr_oi"),
                    "pcr_vol": latest.get("pcr_vol"),
                    "max_pain": latest.get("max_pain"),
                    "call_wall": latest.get("call_wall"),
                    "put_wall": latest.get("put_wall"),
                    "net_gex_cr": latest.get("net_gex_cr"),
                    "source": latest.get("source"),
                    "pcr_percentile": pcr_pct,
                    "pcr_history_n": n_hist,
                    "max_pain_migration_today": mig,
                }
            return out

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def record_chain_summary(self, row: Dict[str, Any], conn: Optional[sqlite3.Connection] = None) -> None:
        """Persists per-expiry option chain summary (PCR, max pain, walls, net GEX)."""
        _now_ist = now_ist()
        t_date = str(row.get("trading_date") or _now_ist.strftime("%Y-%m-%d"))[:10]
        ts = str(row.get("timestamp") or _now_ist.strftime("%Y-%m-%d %H:%M:%S"))
        und = normalize_underlying(str(row.get("underlying") or "NIFTY"))
        htag = str(row.get("horizon_tag") or "W0")
        exp = str(row.get("expiry_date") or "")[:10]
        src = str(row.get("source") or "LIVE_MCP")

        def _opt_f(v: Any) -> Optional[float]:
            return float(v) if v not in (None, "", "N/A", "NO_DATA") else None

        def _run(c: sqlite3.Connection):
            c.execute("""
            INSERT INTO chain_summary (
                trading_date, timestamp, underlying, horizon_tag, expiry_date,
                pcr_oi, pcr_vol, max_pain, call_wall, put_wall, net_gex_cr, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trading_date, underlying, expiry_date, timestamp) DO UPDATE SET
                horizon_tag = excluded.horizon_tag,
                pcr_oi = COALESCE(excluded.pcr_oi, chain_summary.pcr_oi),
                pcr_vol = COALESCE(excluded.pcr_vol, chain_summary.pcr_vol),
                max_pain = COALESCE(excluded.max_pain, chain_summary.max_pain),
                call_wall = COALESCE(excluded.call_wall, chain_summary.call_wall),
                put_wall = COALESCE(excluded.put_wall, chain_summary.put_wall),
                net_gex_cr = COALESCE(excluded.net_gex_cr, chain_summary.net_gex_cr),
                source = excluded.source
            """, (
                t_date, ts, und, htag, exp,
                _opt_f(row.get("pcr_oi")),
                _opt_f(row.get("pcr_vol")),
                _opt_f(row.get("max_pain")),
                _opt_f(row.get("call_wall")),
                _opt_f(row.get("put_wall")),
                _opt_f(row.get("net_gex_cr")),
                src,
            ))
            c.commit()

        if conn is not None:
            _run(conn)
        else:
            with self._get_connection() as c:
                _run(c)

    def compute_and_store_realized_vol_daily(
        self, underlying: str = "NIFTY", trading_date: Optional[str] = None, conn: Optional[sqlite3.Connection] = None
    ) -> Optional[Dict[str, Any]]:
        """Computes 10d/20d close-to-close RV, Garman-Klass (20d), and Parkinson (20d) annualized vols from daily_market_snapshot."""
        import math
        und = normalize_underlying(underlying)
        prefix = "banknifty_" if und == "BANKNIFTY" else "nifty_"

        def _run(c: sqlite3.Connection) -> Optional[Dict[str, Any]]:
            sql = f"""
                SELECT trading_date, {prefix}open AS o, {prefix}high AS h, {prefix}low AS l, {prefix}close AS c
                FROM daily_market_snapshot
                WHERE {prefix}close IS NOT NULL AND {prefix}close > 0
            """
            params: Tuple[Any, ...] = ()
            if trading_date:
                sql += " AND trading_date <= ?"
                params = (trading_date[:10],)
            sql += " ORDER BY trading_date DESC LIMIT 25"
            rows = list(reversed([dict(r) for r in c.execute(sql, params).fetchall()]))
            if len(rows) < 11:
                return None

            log_rets = []
            for i in range(1, len(rows)):
                c0, c1 = float(rows[i - 1]["c"]), float(rows[i]["c"])
                if c0 > 0 and c1 > 0:
                    log_rets.append(math.log(c1 / c0))

            def _ann_std(vals: List[float]) -> Optional[float]:
                if len(vals) < 5:
                    return None
                mean_v = sum(vals) / len(vals)
                var = sum((x - mean_v) ** 2 for x in vals) / max(1, len(vals) - 1)
                return round(math.sqrt(var) * math.sqrt(252.0) * 100.0, 2)

            rv_10d = _ann_std(log_rets[-10:]) if len(log_rets) >= 10 else None
            rv_20d = _ann_std(log_rets[-20:]) if len(log_rets) >= 20 else None

            gk_terms, pk_terms = [], []
            for r in rows[-20:]:
                o, h, l, cl = r["o"], r["h"], r["l"], r["c"]
                if o and h and l and cl and o > 0 and h >= l > 0 and cl > 0:
                    ln_hl = math.log(h / l)
                    ln_co = math.log(cl / o)
                    pk_terms.append((ln_hl ** 2) / (4.0 * math.log(2.0)))
                    gk_terms.append(0.5 * (ln_hl ** 2) - (2.0 * math.log(2.0) - 1.0) * (ln_co ** 2))

            parkinson_20d = round(math.sqrt(max(0.0, sum(pk_terms) / len(pk_terms))) * math.sqrt(252.0) * 100.0, 2) if len(pk_terms) >= 10 else None
            garman_klass_20d = round(math.sqrt(max(0.0, sum(gk_terms) / len(gk_terms))) * math.sqrt(252.0) * 100.0, 2) if len(gk_terms) >= 10 else None

            t_dt = str(rows[-1]["trading_date"])[:10]
            now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")
            out = {
                "trading_date": t_dt,
                "underlying": und,
                "rv_10d": rv_10d,
                "rv_20d": rv_20d,
                "garman_klass_20d": garman_klass_20d,
                "parkinson_20d": parkinson_20d,
                "source": "COMPUTED_DAILY_SNAPSHOT",
                "updated_at": now_str,
            }
            c.execute("""
            INSERT INTO realized_vol_daily (
                trading_date, underlying, rv_10d, rv_20d, garman_klass_20d, parkinson_20d, source, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trading_date, underlying) DO UPDATE SET
                rv_10d = excluded.rv_10d,
                rv_20d = excluded.rv_20d,
                garman_klass_20d = excluded.garman_klass_20d,
                parkinson_20d = excluded.parkinson_20d,
                source = excluded.source,
                updated_at = excluded.updated_at
            """, (t_dt, und, rv_10d, rv_20d, garman_klass_20d, parkinson_20d, out["source"], now_str))
            c.commit()
            return out

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def compute_data_health_slos(self, trading_date: Optional[str] = None, conn: Optional[sqlite3.Connection] = None) -> Dict[str, Any]:
        """ENH-16 WP-A: Computes source freshness, total daily rows, and % missing over the last 30 rows."""
        def _run(c: sqlite3.Connection) -> Dict[str, Any]:
            total_valid = int(c.execute(
                "SELECT COUNT(*) FROM daily_market_snapshot WHERE nifty_close IS NOT NULL AND source != 'MISSING_GAP'"
            ).fetchone()[0])
            last_30 = c.execute(
                "SELECT trading_date, nifty_close, india_vix, source, updated_at FROM daily_market_snapshot ORDER BY trading_date DESC LIMIT 30"
            ).fetchall()
            n30 = len(last_30)
            miss_30 = sum(1 for r in last_30 if r["nifty_close"] is None or r["source"] == "MISSING_GAP")
            pct_missing_30d = round((miss_30 / n30) * 100.0, 1) if n30 > 0 else 100.0
            latest_daily = dict(last_30[0]) if last_30 else {}
            latest_iv = c.execute("SELECT trading_date, timestamp, source FROM iv_snapshot ORDER BY trading_date DESC, timestamp DESC LIMIT 1").fetchone()
            latest_chain = c.execute("SELECT trading_date, timestamp, source FROM chain_summary ORDER BY trading_date DESC, timestamp DESC LIMIT 1").fetchone()
            latest_rv = c.execute("SELECT trading_date, rv_20d, garman_klass_20d, updated_at FROM realized_vol_daily ORDER BY trading_date DESC LIMIT 1").fetchone()
            return {
                "daily_valid_rows": total_valid,
                "last_30d_rows": n30,
                "last_30d_missing": miss_30,
                "pct_missing_30d": pct_missing_30d,
                "daily_latest_date": latest_daily.get("trading_date"),
                "daily_latest_source": latest_daily.get("source", "NONE"),
                "iv_latest_ts": dict(latest_iv).get("timestamp") if latest_iv else None,
                "chain_latest_ts": dict(latest_chain).get("timestamp") if latest_chain else None,
                "rv_latest_date": dict(latest_rv).get("trading_date") if latest_rv else None,
                "meets_750_row_slo": total_valid >= 750,
            }

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def record_decision_log(
        self,
        trading_date: str,
        timestamp: str,
        model_versions: str,
        inputs_dict: Dict[str, Any],
        actions_list: List[Dict[str, Any]],
        conn: Optional[sqlite3.Connection] = None,
    ) -> int:
        """ENH-16 WP-H: Persists replayable decision inputs, model versions, and suggested actions."""
        now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")
        in_j = json.dumps(inputs_dict or {}, default=str)
        act_j = json.dumps(actions_list or [], default=str)

        def _run(c: sqlite3.Connection) -> int:
            cur = c.execute("""
                INSERT INTO decision_log (trading_date, timestamp, model_versions, inputs_json, actions_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (trading_date[:10], timestamp, model_versions, in_j, act_j, now_str))
            c.commit()
            return int(cur.lastrowid)

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    def get_decision_logs(
        self, trading_date: Optional[str] = None, limit: int = 50, conn: Optional[sqlite3.Connection] = None
    ) -> List[Dict[str, Any]]:
        """ENH-16 WP-H: Retrieves stored decision logs for deterministic replay."""
        def _run(c: sqlite3.Connection) -> List[Dict[str, Any]]:
            if trading_date:
                rows = c.execute(
                    "SELECT * FROM decision_log WHERE trading_date = ? ORDER BY id DESC LIMIT ?",
                    (trading_date[:10], int(limit)),
                ).fetchall()
            else:
                rows = c.execute(
                    "SELECT * FROM decision_log ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [dict(r) for r in rows]

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    # -------------------------------------------------------------------------
    # ENH-16 WP-F & WP-G: CLOSED TRADE LEDGER, REVIEW METRICS & RISK-BUDGET SIZING
    # -------------------------------------------------------------------------
    def get_closed_trade_ledger(self, book: str = "ALL", conn: Optional[sqlite3.Connection] = None) -> List[Dict[str, Any]]:
        """ENH-16 WP-F: Unified closed-trade ledger across LIVE (options_realized_trades) and PAPER (paper_horizon_legs)."""
        b_up = str(book or "ALL").upper()

        def _days_between(a: Optional[str], b: Optional[str]) -> float:
            if not a or not b:
                return 0.0
            try:
                d0 = datetime.strptime(str(a)[:10], "%Y-%m-%d").date()
                d1 = datetime.strptime(str(b)[:10], "%Y-%m-%d").date()
                return float(max(0, (d1 - d0).days))
            except ValueError:
                return 0.0

        def _run(c: sqlite3.Connection) -> List[Dict[str, Any]]:
            rows: List[Dict[str, Any]] = []
            if b_up in ("ALL", "LIVE"):
                for r in c.execute("SELECT * FROM options_realized_trades ORDER BY closed_at DESC").fetchall():
                    d = dict(r)
                    ep = float(d.get("entry_prem") or 0.0)
                    xp = float(d.get("exit_prem") or 0.0)
                    rows.append({
                        "name": d.get("leg_name") or d.get("name") or "",
                        "book": "LIVE",
                        "underlying": d.get("underlying", "NIFTY"),
                        "horizon_tag": "W0",
                        "entry_prem": ep,
                        "exit_prem": xp,
                        "premium_multiple": round(xp / ep, 3) if ep > 0 else 0.0,
                        "lot_qty": int(d.get("lot_qty") or 65),
                        "charges": float(d.get("charges") or 0.0),
                        "tax": float(d.get("fno_tax") or 0.0),
                        "net_pnl": float(d.get("net_pnl") or 0.0),
                        "days_held": 0.0,
                        "close_reason": d.get("close_reason", "CLOSED"),
                        "closed_at": d.get("closed_at", ""),
                    })
            if b_up in ("ALL", "PAPER"):
                for r in c.execute(
                    "SELECT * FROM paper_horizon_legs WHERE status != 'PAPER_OPEN' AND closed_at IS NOT NULL ORDER BY closed_at DESC"
                ).fetchall():
                    d = dict(r)
                    ep = float(d.get("entry_prem") or 0.0)
                    xp = float(d.get("curr_prem") or 0.0)
                    qty = int(d.get("lot_qty") or 65)
                    gross = (ep - xp) * qty
                    rows.append({
                        "name": d.get("leg_name") or d.get("name") or "",
                        "book": "PAPER",
                        "underlying": d.get("underlying", "NIFTY"),
                        "horizon_tag": d.get("horizon_tag", "W1"),
                        "entry_prem": ep,
                        "exit_prem": xp,
                        "premium_multiple": round(xp / ep, 3) if ep > 0 else 0.0,
                        "lot_qty": qty,
                        "charges": 0.0,
                        "tax": 0.0,
                        "net_pnl": round(gross, 2),
                        "days_held": _days_between(d.get("entered_at"), d.get("closed_at")),
                        "close_reason": d.get("exit_reason") or d.get("status") or "CLOSED",
                        "closed_at": d.get("closed_at", ""),
                    })
            rows.sort(key=lambda x: str(x.get("closed_at") or ""), reverse=True)
            return rows

        if conn is not None:
            return _run(conn)
        with self._get_connection() as c:
            return _run(c)

    @staticmethod
    def compute_trade_review_metrics(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
        """ENH-16 WP-F: Computes win rate (95% Wilson CI), payoff ratio, expectancy/lot, worst-5 avg, and max drawdown."""
        import math
        n = len(trades or [])
        if n == 0:
            return {
                "n_trades": 0, "win_rate_pct": 0.0, "win_rate_ci_95": [0.0, 0.0],
                "payoff_ratio": 0.0, "expectancy_per_lot_inr": 0.0,
                "worst_5_avg_inr": 0.0, "max_drawdown_inr": 0.0, "total_net_pnl_inr": 0.0,
            }
        pnls = [float(t.get("net_pnl") or 0.0) for t in trades]
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p < 0]
        p_hat = len(wins) / n
        z = 1.95996
        z2 = z * z
        denom = 1.0 + z2 / n
        center = (p_hat + z2 / (2.0 * n)) / denom
        half = (z * math.sqrt((p_hat * (1.0 - p_hat) + z2 / (4.0 * n)) / n)) / denom
        ci_lo = round(max(0.0, (center - half) * 100.0), 1)
        ci_hi = round(min(100.0, (center + half) * 100.0), 1)

        avg_win = (sum(wins) / len(wins)) if wins else 0.0
        avg_loss = (abs(sum(losses)) / len(losses)) if losses else 0.0
        payoff_ratio = round(avg_win / avg_loss, 2) if avg_loss > 0 else (round(avg_win, 2) if avg_win > 0 else 0.0)

        # Chronological equity curve for max drawdown
        chron = sorted(trades, key=lambda x: str(x.get("closed_at") or ""))
        eq = 0.0
        peak = 0.0
        max_dd = 0.0
        for tr in chron:
            eq += float(tr.get("net_pnl") or 0.0)
            if eq > peak:
                peak = eq
            dd = peak - eq
            if dd > max_dd:
                max_dd = dd

        worst_5 = sorted(pnls)[:5]
        return {
            "n_trades": n,
            "win_rate_pct": round(p_hat * 100.0, 1),
            "win_rate_ci_95": [ci_lo, ci_hi],
            "payoff_ratio": payoff_ratio,
            "expectancy_per_lot_inr": round(sum(pnls) / n, 2),
            "worst_5_avg_inr": round(sum(worst_5) / len(worst_5), 2),
            "max_drawdown_inr": round(max_dd, 2),
            "total_net_pnl_inr": round(sum(pnls), 2),
        }

    @staticmethod
    def compute_risk_budget_lots(
        capital_inr: float,
        entry_prem: float,
        lot_size: int,
        stop_mult: float = 1.50,
        max_risk_pct: Optional[float] = None,
    ) -> Dict[str, Any]:
        """ENH-16 WP-G: Sizes position lots from configured max risk % of capital at stop-loss (never fixed lot)."""
        pct = float(max_risk_pct) if max_risk_pct is not None else float(os.getenv("MAX_RISK_BUDGET_PCT", "2.0"))
        budget_inr = max(0.0, float(capital_inr)) * (max(0.0, pct) / 100.0)
        risk_per_lot = max(1.0, float(entry_prem) * max(0.1, float(stop_mult) - 1.0) * max(1, int(lot_size)))
        lots = int(budget_inr // risk_per_lot) if budget_inr > 0 else 0
        return {
            "capital_inr": round(float(capital_inr), 2),
            "max_risk_pct": round(pct, 2),
            "risk_budget_inr": round(budget_inr, 2),
            "risk_per_lot_inr": round(risk_per_lot, 2),
            "max_lots": lots,
        }

class _LazyPortfolioProxy(PortfolioManager):
    """V-53: Defer PortfolioManager DB creation/snapshot/seeding until first runtime access."""

    def __init__(self):
        object.__setattr__(self, "_instance", None)

    def _get(self) -> PortfolioManager:
        inst = object.__getattribute__(self, "_instance")
        if inst is None:
            inst = PortfolioManager()
            object.__setattr__(self, "_instance", inst)
        return inst

    def reset(self):
        object.__setattr__(self, "_instance", None)

    def __getattribute__(self, name):
        if name in ("_instance", "_get", "reset", "__class__", "__dict__"):
            return object.__getattribute__(self, name)
        d = object.__getattribute__(self, "__dict__")
        if name in d:
            return d[name]
        return getattr(object.__getattribute__(self, "_get")(), name)

    def __setattr__(self, name, value):
        if name == "_instance":
            object.__setattr__(self, name, value)
        else:
            object.__setattr__(self, name, value)
            inst = object.__getattribute__(self, "_instance")
            if inst is not None:
                setattr(inst, name, value)

    def __delattr__(self, name):
        d = object.__getattribute__(self, "__dict__")
        if name in d:
            del d[name]
        inst = object.__getattribute__(self, "_instance")
        if inst is not None and hasattr(inst, name):
            delattr(inst, name)

    def __repr__(self):
        return repr(self._get())


def get_portfolio() -> PortfolioManager:
    """Returns the initialized singleton PortfolioManager instance."""
    return portfolio._get() if isinstance(portfolio, _LazyPortfolioProxy) else portfolio


# Lazy singleton helper instance (no DB file/snapshot created on import)
portfolio = _LazyPortfolioProxy()

# CLI Utility
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Trading Desk Portfolio & Asset Lifecycle Manager")
    subparsers = parser.add_subparsers(dest="command")

    # List
    parser_list = subparsers.add_parser("list", help="List all active heavyweights and swing assets")

    # Add
    parser_add = subparsers.add_parser("add", help="Add a new stock trigger to tracking")
    parser_add.add_argument("--ticker", required=True, help="Stock symbol (e.g. TATAMOTORS)")
    parser_add.add_argument("--type", choices=["HEAVYWEIGHT", "SWING"], default="SWING", help="Asset type")
    parser_add.add_argument("--entry", type=float, required=True, help="Callout entry price")
    parser_add.add_argument("--floor", type=float, required=True, help="Structural safe floor / stop loss")
    parser_add.add_argument("--target", type=float, required=True, help="Target price (+15% to +18%)")
    parser_add.add_argument("--date", default=None, help="Trigger date YYYY-MM-DD (defaults to today)")
    parser_add.add_argument("--capital", type=float, default=100000.0, help="Capital allocated (₹)")
    parser_add.add_argument("--weight", type=float, default=0.0, help="Index weight pct (for heavyweights)")

    # Remove
    parser_rm = subparsers.add_parser("remove", help="Remove or close an active stock position")
    parser_rm.add_argument("--ticker", required=True, help="Stock symbol to remove")
    parser_rm.add_argument("--reason", default="Target Hit / Manual Rollover", help="Reason for removal")
    parser_rm.add_argument("--price", type=float, default=None, help="Your actual exit price (default: last marked spot)")

    # Export
    parser_exp = subparsers.add_parser("export-firebase", help="Display Firebase JSON structure")

    args = parser.parse_args()

    if args.command == "list" or not args.command:
        pm = PortfolioManager()
        print("\n" + "=" * 75)
        print("ACTIVE INDEX HEAVYWEIGHTS (PORTFOLIO.DB)")
        print("=" * 75)
        for h in pm.get_heavyweights():
            print(f" • {h['ticker']:<10} | Weight: {h['weight_pct']:<5}% | Trigger: {h['callout_date']} ({h['days_active']}d active) | Spot: ₹{h['current_spot']:<8} | Floor: ₹{h['safe_floor']:<8} | Status: {h['status']}")
        
        print("\n" + "=" * 75)
        print("ACTIVE SWING ASSETS (PORTFOLIO.DB)")
        print("=" * 75)
        for s in pm.get_swing_assets():
            print(f" • {s['ticker']:<10} | Trigger: {s['callout_date']} ({s['days_active']}d active) | Entry: ₹{s['entry_price']:<8} | Spot: ₹{s['current_spot']:<8} | Floor: ₹{s['safe_floor']:<8} | Target: ₹{s['target_price']:<8} | Action: {s['action']}")
        print("=" * 75 + "\n")

    elif args.command == "add":
        pm = PortfolioManager()
        pm.add_stock(
            ticker=args.ticker,
            asset_type=args.type,
            entry_price=args.entry,
            safe_floor=args.floor,
            target_price=args.target,
            callout_date=args.date,
            capital_inr=args.capital,
            weight_pct=args.weight
        )

    elif args.command == "remove":
        pm = PortfolioManager()
        pm.remove_stock(ticker=args.ticker, exit_price=args.price, reason=args.reason)

    elif args.command == "export-firebase":
        pm = PortfolioManager()
        print(json.dumps(pm.export_firebase_schema(), indent=2))
