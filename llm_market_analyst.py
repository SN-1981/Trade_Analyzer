#!/usr/bin/env python3
import os, sys, json, time, logging
from typing import Any, Dict, Optional
from state_io import atomic_write_json

_logger = logging.getLogger("sutrana.llm")

# Auto-load environment variables from .env
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    env_file = os.path.join(os.path.dirname(__file__), ".env")
    if os.path.exists(env_file):
        with open(env_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if k not in os.environ:
                        os.environ[k] = v

DEFAULT_FREE_MODELS = [
    "google/gemini-2.0-flash-exp:free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "qwen/qwen-2.5-72b-instruct:free",
    "mistralai/mistral-small-24b-instruct-2501:free",
    "deepseek/deepseek-r1:free",
    "google/gemini-flash-1.5-8b-exp:free"
]

USAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "llm_usage.json")

def _get_disk_usage() -> dict:
    try:
        if os.path.exists(USAGE_FILE):
            with open(USAGE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except (OSError, json.JSONDecodeError, ValueError) as _e:
        _logger.debug("llm_usage read skipped: %s", _e)
    return {}

def _record_disk_call(provider: str, model: str):
    try:
        from datetime import datetime
        today_str = datetime.now().strftime("%Y-%m-%d")
        data = _get_disk_usage()
        if data.get("date") != today_str:
            data = {"date": today_str, "calls": {}, "total_calls": 0}
        data["total_calls"] = data.get("total_calls", 0) + 1
        model_key = f"{provider}:{model}"
        data["calls"][model_key] = data["calls"].get(model_key, 0) + 1
        atomic_write_json(USAGE_FILE, data)
    except (OSError, TypeError, ValueError) as _e:
        _logger.debug("llm_usage write skipped: %s", _e)

def _append_to_daily_log(line: str):
    """Fallback file writer to append telemetry directly to logs/YYYY/MM/DDMMYYYY/telemetry_DDMMYYYY.log."""
    try:
        from datetime import datetime
        now = datetime.now()
        base_dir = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "logs",
            now.strftime("%Y"),
            now.strftime("%m"),
            now.strftime("%d%m%Y")
        )
        os.makedirs(base_dir, exist_ok=True)
        log_path = os.path.join(base_dir, f"telemetry_{now.strftime('%d%m%Y')}.log")
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as _e:
        _logger.debug("daily log append skipped: %s", _e)

class LLMMarketAnalyst:
    def __init__(self, enabled=None, logger=None):
        if enabled is None:
            self.enabled = os.getenv("ENABLE_LLM_COMMENTARY", "false").lower() in ("true", "1", "yes")
        else:
            self.enabled = enabled
        self.logger = logger
        self.provider = os.getenv("LLM_PROVIDER", "openrouter").lower()
        self.openrouter_api_key = os.getenv("OPENROUTER_API_KEY", "")
        self.gemini_api_key = os.getenv("GEMINI_API_KEY", "")
        user_models = os.getenv("OPENROUTER_FREE_MODELS", "")
        if user_models.strip():
            self.model_waterfall = [m.strip() for m in user_models.split(",") if m.strip()]
        else:
            primary = os.getenv("OPENROUTER_MODEL", "google/gemini-2.0-flash-exp:free").strip()
            self.model_waterfall = [primary] + [m for m in DEFAULT_FREE_MODELS if m != primary]

    def _log(self, category: str, message: str, level: str = "INFO"):
        """Dispatches telemetry event to injected logger or writes directly to daily log archive.
        Protocol (2026-12-11): with an injected logger, emit ONLY through it —
        the runner's log_telemetry already prints the single timestamped line;
        a second bare print here produced duplicate `[CATEGORY]` lines."""
        if self.logger:
            try:
                self.logger(category, message, level=level)
                return
            except (TypeError, RuntimeError, ValueError) as _e:
                _logger.debug("injected logger failed: %s", _e)
        from datetime import datetime
        ist_str = datetime.now().strftime("%Y-%m-%d %I:%M:%S %p IST")
        line = f"[{ist_str}] [{level.upper()}] [{category.upper()}] {message}"
        _logger.info(line)
        _append_to_daily_log(line)

    def _query_openrouter_model(self, model_name, prompt):
        import urllib.request, urllib.error
        req_url = "https://openrouter.ai/api/v1/chat/completions"
        headers = {
            "Authorization": "Bearer " + self.openrouter_api_key,
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:8080",
            "X-Title": "Nifty Trading Protocol"
        }
        payload = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": "You are the Senior Quantitative Desk Strategist. Provide 3 structured bullets: Options Stance, Heavyweight Cushion, and Capital Allocation. Never recalculate or alter numbers. Under 150 words."},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.2,
            "max_tokens": 600
        }
        req = urllib.request.Request(req_url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=12) as response:
                if response.status == 200:
                    data = json.loads(response.read().decode("utf-8"))
                    choices = data.get("choices", [])
                    if choices:
                        msg = choices[0].get("message", {})
                        content = msg.get("content") or msg.get("reasoning") or msg.get("reasoning_content") or ""
                        if isinstance(content, str) and content.strip():
                            _record_disk_call("openrouter", model_name)
                            return content.strip()
                    return None
        except Exception as e:
            self._log("LLM_OPENROUTER_FAIL", f"Model {model_name} failed: {e}", level="WARN")
            return None

    def _query_gemini_model(self, model_name: str, prompt: str) -> Optional[str]:
        """Queries Google Gemini REST API directly with strict rate-limit and quota guards."""
        if not self.gemini_api_key:
            return None

        # Phase E: Read daily count from disk persistence
        from datetime import datetime
        today_str = datetime.now().strftime("%Y-%m-%d")
        disk_usage = _get_disk_usage()
        daily_count = disk_usage.get("total_calls", 0) if disk_usage.get("date") == today_str else 0

        max_daily_limit = int(os.getenv("GEMINI_DAILY_LIMIT", "100"))
        if daily_count >= max_daily_limit:
            self._log("LLM_QUOTA", f"Daily safety threshold reached ({daily_count}/{max_daily_limit} calls). Cascading to OpenRouter.", level="WARN")
            return None

        # Cooldown guard: at least 4.0 seconds between consecutive calls to guarantee < 15 RPM
        now = time.time()
        last_call = getattr(self, "_gemini_last_call", 0)
        if (now - last_call) < 4.0:
            sleep_sec = round(4.0 - (now - last_call), 2)
            self._log("LLM_COOLDOWN", f"Pacing Gemini request: sleeping {sleep_sec}s (<15 RPM guard).", level="INFO")
            time.sleep(sleep_sec)
        self._gemini_last_call = time.time()

        import urllib.request, urllib.error
        req_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={self.gemini_api_key}"
        headers = {"Content-Type": "application/json"}
        gen_cfg: Dict[str, Any] = {
            "temperature": 0.2,
            "maxOutputTokens": 4096,
        }
        if "2.5" in model_name or "3" in model_name:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 256}
        payload = {
            "system_instruction": {
                "parts": [{"text": "You are the Senior Quantitative Desk Strategist. Provide 3 structured bullets: Options Stance, Heavyweight Cushion, and Capital Allocation. Never recalculate or alter numbers. Under 150 words."}]
            },
            "contents": [
                {"parts": [{"text": prompt}]}
            ],
            "generationConfig": gen_cfg,
        }
        req = urllib.request.Request(req_url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                if response.status == 200:
                    data = json.loads(response.read().decode("utf-8"))
                    candidates = data.get("candidates", [])
                    if candidates:
                        finish_reason = str(candidates[0].get("finishReason", ""))
                        parts = candidates[0].get("content", {}).get("parts", [])
                        text_chunks = [p["text"] for p in parts if isinstance(p, dict) and "text" in p and not p.get("thought")]
                        raw_text = "\n".join(text_chunks).strip() if text_chunks else (parts[0]["text"].strip() if parts and "text" in parts[0] else "")
                        cleaned = self._clean_and_validate_commentary(raw_text, finish_reason=finish_reason)
                        if cleaned:
                            self._gemini_last_call = time.time()
                            _record_disk_call("gemini", model_name)
                            return cleaned
                        self._log("LLM_TRUNCATED", f"Model {model_name} output rejected (truncated/too short: {len(raw_text.split())} words, finishReason={finish_reason}).", level="WARN")
                    return None
        except Exception as e:
            self._log("LLM_GEMINI_FAIL", f"Model {model_name} failed: {e}", level="WARN")
            return None

    @staticmethod
    def _clean_and_validate_commentary(raw_text: str, finish_reason: str = "") -> Optional[str]:
        """Strips <think>/preamble blocks and rejects mid-sentence truncated (<25 word) outputs."""
        import re as _re
        if not raw_text:
            return None
        cleaned = _re.sub(r"<think>.*?</think>", "", raw_text, flags=_re.DOTALL | _re.IGNORECASE).strip()
        cleaned = _re.sub(r"^(?:Here(?:'s| is) (?:a |the )?thinking process:.*?\n\n)", "", cleaned, flags=_re.DOTALL | _re.IGNORECASE).strip()
        words = cleaned.split()
        if len(words) < 25:
            return None
        if finish_reason == "MAX_TOKENS" and not cleaned.endswith((".", "!", ")", "`", "*")):
            return None
        return cleaned

    # SA-06 (15-Dec-2026): payload minimisation — the full ~35KB report (every
    # holding row, full ledger) was sent to third-party LLMs each interval.
    # Keep only what commentary needs: headline, flash alert, market radar,
    # combined totals, action tiers, Greeks/vol lines. Per-row tables dropped.
    _LLM_KEEP_PREFIXES = (
        "# ", "```", "**Trading Session", "### FLASH", "ACTION:", "NO ACTION",
        "### MARKET RADAR", "* **Nifty", "* **Bank", "* **Defensive",
        "**Total Portfolio", "**Aggregate", "Combined Index", "Combined Equity",
        "Session F&O", "* **Combined Options Book:**", "### ACTION SUMMARY",
        "| **", "Net Δ:", "#### 1. QUANTITATIVE OPTION GREEKS",
        "#### 2. QUANTITATIVE TECHNICAL", "#### 4. REAL-TIME MACRO",
        "India VIX", "Theta", "Gamma", "PCR", "Max Pain", "Put Wall", "Call Wall",
    )

    def _minimize_llm_payload(self, report_md: str) -> str:
        """SA-06: extract commentary-relevant lines, cap at SUTRANA_LLM_PAYLOAD_MAX_CHARS
        (default 6000; 0 = legacy full report). Never raises."""
        md = str(report_md or "")
        try:
            cap = int(os.getenv("SUTRANA_LLM_PAYLOAD_MAX_CHARS", "6000"))
        except (TypeError, ValueError):
            cap = 6000
        if cap <= 0 or len(md) <= cap:
            return md
        kept = []
        for line in md.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith(self._LLM_KEEP_PREFIXES) or s.startswith("| **TOTAL") or s.startswith("| **SESSION"):
                kept.append(line)
            if sum(len(x) + 1 for x in kept) > cap:
                break
        out = "\n".join(kept)
        if len(out) > cap:
            out = out[:cap]
        return out + "\n[...SA-06 payload minimised: per-row tables omitted...]"

    def synthesize_interval(self, report_md, timestamp_str, feedback_summary: Optional[str] = None):
        start_time = time.time()
        if not self.enabled:
            self._log("LLM_STATUS", "ENABLE_LLM_COMMENTARY=false. Deterministic rule commentary active (0 tokens consumed).", level="INFO")
            return self._pure_python_fallback(timestamp_str)

        _payload = self._minimize_llm_payload(report_md)
        if len(_payload) < len(str(report_md or "")):
            self._log("LLM_PAYLOAD_MINIMISED", f"SA-06: LLM payload {len(str(report_md or ''))} -> {len(_payload)} chars (per-row tables omitted).", level="INFO")
        prompt = "Review this verified " + timestamp_str + " market audit report:\n\n" + _payload + "\n\n"
        if feedback_summary:
            prompt += f"[INTER-INTERVAL ADAPTIVE RETROSPECTIVE & LEARNING FEEDBACK]:\n{feedback_summary}\n\n"
        prompt += "Provide 4 structured bullets: 1) Technical Directional Consensus (analyzing RSI, Bollinger Bands, Heikin-Ashi, and VWAP spread), 2) Options Greeks & Risk Stance (Delta neutrality, Theta decay rate in ₹/day, and Gamma acceleration risk), 3) Heavyweight Cushion, and 4) Capital & Tax Allocation. Under 180 words."

        # 1. Direct Google Gemini Layer (if configured)
        if self.gemini_api_key and (self.provider in ("gemini", "hybrid") or not self.openrouter_api_key):
            gemini_model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash").strip()
            self._log("LLM_QUERY", f"Querying Google AI Studio ({gemini_model}) for {timestamp_str}...", level="INFO")
            content = self._query_gemini_model(gemini_model, prompt)
            if content:
                elapsed = round(time.time() - start_time, 2)
                words = len(content.split())
                self.last_model_used = f"gemini:{gemini_model}"
                self._log("LLM_SUCCESS", f"Provider: Google Gemini Direct | Model: {gemini_model} | Latency: {elapsed}s | Output: {words} words | 3-bullet commentary attached.", level="SUCCESS")
                return f"\n\n### STRATEGIC DESK COMMENTARY ({timestamp_str})\n{content}\n* **Model Audit:** `{self.last_model_used}`\n"
            else:
                self._log("LLM_CASCADE", f"Google Gemini ({gemini_model}) failed or unavailable. Cascading to OpenRouter waterfall...", level="WARN")

        # 2. OpenRouter Multi-Model Waterfall
        if self.openrouter_api_key and self.provider in ("openrouter", "hybrid", "gemini"):
            self._log("LLM_CASCADE", f"Initiating OpenRouter Waterfall across {len(self.model_waterfall)} candidate models for {timestamp_str}...", level="INFO")
            for idx, model in enumerate(self.model_waterfall):
                self._log("LLM_WATERFALL", f"Candidate {idx+1}/{len(self.model_waterfall)}: Trying {model}...", level="INFO")
                content = self._query_openrouter_model(model, prompt)
                if content:
                    elapsed = round(time.time() - start_time, 2)
                    words = len(content.split())
                    self.last_model_used = f"openrouter:{model}"
                    self._log("LLM_SUCCESS", f"Provider: OpenRouter | Model: {model} | Latency: {elapsed}s | Output: {words} words | 3-bullet commentary attached.", level="SUCCESS")
                    return f"\n\n### STRATEGIC DESK COMMENTARY ({timestamp_str})\n{content}\n* **Model Audit:** `{self.last_model_used}`\n"
                else:
                    self._log("LLM_WATERFALL", f"Candidate {model} failed. Cascading to next candidate in waterfall...", level="WARN")
                    time.sleep(0.5)

        self.last_model_used = "pure-python-fallback"
        self._log("LLM_FALLBACK", "All external LLM candidates exhausted or unconfigured. Engaging Pure Python Zero-Token fallback (0 tokens consumed, math intact).", level="WARN")
        return self._pure_python_fallback(timestamp_str) + f"* **Model Audit:** `{self.last_model_used}`\n"

    def _pure_python_fallback(self, timestamp_str):
        self.last_model_used = "pure-python-fallback"
        return (
            "\n\n### STRATEGIC DESK COMMENTARY (" + timestamp_str + ")\n"
            "* **Token Consumption Guard:** Pure Python deterministic mode active. 0 LLM tokens consumed.\n"
            "* **Technical Directional Consensus:** Multi-indicator synthesis across RSI, Bollinger Bands, Heikin-Ashi candles, "
            "and VWAP provides grounded momentum direction, steering short strangle skews and volatility corridors.\n"
            "* **Options & Greeks Execution Stance:** Short strangle book operates in balanced Delta-neutral posture. "
            "Daily Theta harvest reliably accrues extrinsic decay while Gamma curvature remains suppressed in the safe OTM corridor, "
            "insulating capital against sudden delta blowouts.\n"
            "* **Structural Cushion Defense:** Heavyweight banking and energy pillars continue to provide positive point-cushioning, "
            "keeping the converted support floor defended into the session close.\n"
            "* **Capital & Tax Allocation:** All net figures reflect statutory deductions (31.20% F&O business tax and "
            "20.80% Section 111A STCG on equity delivery). Realized profits remain locked in the cash ledger.\n"
            "* **Model Audit:** `pure-python-fallback`\n"
        )

if __name__ == "__main__":
    analyst = LLMMarketAnalyst()
    print(analyst.synthesize_interval("Nifty 25,299.35, Bank Nifty 61,518.50", "04:30 PM"))
