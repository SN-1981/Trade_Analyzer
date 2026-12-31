#!/usr/bin/env python3
"""
Configuration validation for SuTrAna.
Validates required environment variables, types, and ranges at startup.
"""
import os
import re
from typing import Dict, Any, List, Tuple  # sweep: Optional was unused
from dataclasses import dataclass
from enum import Enum

from structured_logging import _logger as logger


class ConfigValidationError(Exception):
    """Raised when configuration validation fails."""
    pass


class ValidationSeverity(Enum):
    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"


@dataclass
class ValidationResult:
    severity: ValidationSeverity
    message: str
    key: str
    value: Any = None


class ConfigValidator:
    """
    Validates SuTrAna configuration at startup.
    Checks required env vars, types, ranges, and cross-dependencies.
    """
    
    REQUIRED_VARS = {
        "MAIL_SENDER": {"type": "email", "required": True},
        "MAIL_PASSWORD": {"type": "string", "required": True, "min_length": 1},
        "TARGET_EMAIL": {"type": "email", "required": True},
        "SMTP_HOST": {"type": "string", "required": False, "default": "smtp.gmail.com"},
        "SMTP_PORT": {"type": "int", "required": False, "default": 465, "min": 1, "max": 65535},
        
        "KITE_API_KEY": {"type": "string", "required": False},
        "KITE_ACCESS_TOKEN": {"type": "string", "required": False},
        
        "NSE_MCP_ENABLED": {"type": "bool", "required": False, "default": True},
        "NSE_MCP_1_ENABLED": {"type": "bool", "required": False, "default": True},
        "NSE_MCP_2_ENABLED": {"type": "bool", "required": False, "default": True},
        
        "PORTFOLIO_DB_PATH": {"type": "path", "required": False},
        
        "ENABLE_ONE_MINUTE_VIEW": {"type": "bool", "required": False, "default": False},
        "ENABLE_ONE_MINUTE_ATTACH": {"type": "bool", "required": False, "default": False},
        "ENABLE_ONE_MINUTE_PRIMARY": {"type": "bool", "required": False, "default": False},
        "ENABLE_ONE_MINUTE_EMAIL_INLINE": {"type": "bool", "required": False, "default": True},
        "ENABLE_LLM_COMMENTARY": {"type": "bool", "required": False, "default": True},
        
        "MAX_MEMORY_MB": {"type": "int", "required": False, "default": 512, "min": 64, "max": 4096},
        "MAX_CPU_PERCENT": {"type": "int", "required": False, "default": 80, "min": 10, "max": 100},
        
        "MCP_RATE_LIMIT_PER_MINUTE": {"type": "int", "required": False, "default": 30, "min": 1, "max": 300},
        "NSE_RATE_LIMIT_PER_MINUTE": {"type": "int", "required": False, "default": 20, "min": 1, "max": 300},
        
        "MCP_CIRCUIT_FAILURE_THRESHOLD": {"type": "int", "required": False, "default": 3, "min": 1, "max": 20},
        "MCP_CIRCUIT_TIMEOUT_SECONDS": {"type": "int", "required": False, "default": 30, "min": 5, "max": 300},
        
        "ENABLE_NSE_ARCHIVE_BACKFILL": {"type": "bool", "required": False, "default": False},
        "ENABLE_PAPER_HORIZON_TRACKING": {"type": "bool", "required": False, "default": True},
        "ENABLE_CALENDAR_ROLL_W0_TO_W1": {"type": "bool", "required": False, "default": False},
        "ENABLE_AUTO_PROMOTION": {"type": "bool", "required": False, "default": False},
        "ENABLE_AUTO_RESTART": {"type": "bool", "required": False, "default": False},
        
        "TOTAL_FNO_CAPITAL_CAP": {"type": "float", "required": False, "default": 0, "min": 0},
        "MAX_RISK_BUDGET_PCT": {"type": "float", "required": False, "default": 2.0, "min": 0.1, "max": 10.0},
        
        "LOGS_BASE_DIR": {"type": "path", "required": False, "default": "logs"},
        "REPORTS_BASE_DIR": {"type": "path", "required": False, "default": "reports"},
        "STATE_DIR": {"type": "path", "required": False, "default": "state"},
    }
    
    EMAIL_REGEX = re.compile(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$')
    
    def __init__(self):
        self.results = []
    def _validate_var(self, key: str, spec: Dict[str, Any]):
        required = spec.get("required", False)
        default = spec.get("default")
        var_type = spec.get("type", "string")
        
        raw_value = os.getenv(key)
        
        if raw_value is None or raw_value == "":
            if required:
                self.results.append((
                    ValidationSeverity.ERROR,
                    f"Required environment variable '{key}' is not set",
                    key,
                    None
                ))
                return
            elif default is not None:
                raw_value = str(default)
            else:
                self.validated[key] = None
                return
        
        try:
            if var_type == "bool":
                value = raw_value.strip().lower() in ("true", "1", "yes", "on")
            elif var_type == "int":
                value = int(raw_value)
                if "min" in spec and value < spec["min"]:
                    raise ValueError(f"Value {value} below minimum {spec['min']}")
                if "max" in spec and value > spec["max"]:
                    raise ValueError(f"Value {value} above maximum {spec['max']}")
            elif var_type == "float":
                value = float(raw_value)
                if "min" in spec and value < spec["min"]:
                    raise ValueError(f"Value {value} below minimum {spec['min']}")
                if "max" in spec and value > spec["max"]:
                    raise ValueError(f"Value {value} above maximum {spec['max']}")
            elif var_type == "email":
                if not re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', raw_value):
                    raise ValueError(f"Invalid email format: {raw_value}")
                value = raw_value
            elif var_type == "path":
                value = raw_value
            else:
                value = raw_value
            
            self.validated[key] = value
            
        except ValueError as e:
            severity = ValidationSeverity.ERROR if spec.get("required", False) else ValidationSeverity.WARNING
            self.results.append((
                severity,
                f"Invalid value for '{key}': {e}",
                key,
                raw_value
            ))
    
    def _cross_validate(self):
        if self.validated.get("ENABLE_ONE_MINUTE_PRIMARY"):
            if not self.validated.get("ENABLE_ONE_MINUTE_VIEW"):
                self.results.append((
                    ValidationSeverity.ERROR,
                    "ENABLE_ONE_MINUTE_PRIMARY requires ENABLE_ONE_MINUTE_VIEW=true",
                    "ENABLE_ONE_MINUTE_PRIMARY",
                    True
                ))
            if not self.validated.get("ENABLE_ONE_MINUTE_ATTACH"):
                self.results.append((
                    ValidationSeverity.WARNING,
                    "ENABLE_ONE_MINUTE_PRIMARY should have ENABLE_ONE_MINUTE_ATTACH=true",
                    "ENABLE_ONE_MINUTE_PRIMARY",
                    True
                ))
        
        email_features = [
            "ENABLE_LLM_COMMENTARY",
            "ENABLE_ONE_MINUTE_PRIMARY",
            "ENABLE_ONE_MINUTE_ATTACH",
        ]
        if any(self.validated.get(f) for f in email_features):
            if not self.validated.get("MAIL_SENDER") or not self.validated.get("MAIL_PASSWORD"):
                self.results.append((
                    ValidationSeverity.ERROR,
                    "Email features enabled but MAIL_SENDER/MAIL_PASSWORD not configured",
                    "MAIL_SENDER",
                    self.validated.get("MAIL_SENDER")
                ))
            if not self.validated.get("TARGET_EMAIL"):
                self.results.append((
                    ValidationSeverity.ERROR,
                    "Email features enabled but TARGET_EMAIL not configured",
                    "TARGET_EMAIL",
                    None
                ))
        
        if self.validated.get("MCP_CIRCUIT_TIMEOUT_SECONDS", 30) < 5:
            self.results.append((
                ValidationSeverity.WARNING,
                "MCP_CIRCUIT_TIMEOUT_SECONDS should be >= 5 seconds",
                "MCP_CIRCUIT_TIMEOUT_SECONDS",
                self.validated.get("MCP_CIRCUIT_TIMEOUT_SECONDS")
            ))
        
        if self.validated.get("MCP_RATE_LIMIT_PER_MINUTE", 30) > 300:
            self.results.append((
                ValidationSeverity.WARNING,
                "MCP_RATE_LIMIT_PER_MINUTE unusually high (>300)",
                "MCP_RATE_LIMIT_PER_MINUTE",
                self.validated.get("MCP_RATE_LIMIT_PER_MINUTE")
            ))
    
    def validate_all(self) -> Tuple[bool, List]:
        self.results = []
        self.validated = {}
        
        for key, spec in self.REQUIRED_VARS.items():
            self._validate_var(key, spec)
        
        self._cross_validate()
        
        has_errors = any(r[0].value == "ERROR" for r in self.results)
        return not has_errors, self.results
    
    def get_validated_config(self) -> Dict[str, Any]:
        return self.validated.copy()




class ConfigValidationError(Exception):
    """Raised when configuration validation fails."""
    pass


def validate_config() -> Dict[str, Any]:
    """Main entry point for configuration validation."""
    from structured_logging import _logger as logger

    validator = ConfigValidator()
    is_valid, results = validator.validate_all()

    for severity, message, key, value in validator.results:
        level = "error" if severity.value == "ERROR" else ("warning" if severity.value == "WARNING" else "info")
        log_msg = f"Config validation [{severity.value}]: {key} - {message}"
        if value is not None:
            log_msg += f" (value: {value})"
        getattr(logger, level)("CONFIG_VALIDATION", log_msg)

    errors = [r[1] for r in validator.results if r[0].value == "ERROR"]
    if errors:
        raise ConfigValidationError(f"Configuration validation failed: {'; '.join(errors)}")

    return {k: v for k, v in validator.validated.items()}

