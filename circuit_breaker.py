#!/usr/bin/env python3
"""
Circuit Breaker for external API calls (MCP, Kite, NSE).
Prevents cascade failures when external services are slow/unavailable.
"""
import time
import threading
from enum import Enum
from typing import Callable, Any  # sweep: Optional was unused
from dataclasses import dataclass, field
from functools import wraps
import logging

_logger = logging.getLogger("sutrana.circuit_breaker")


class CircuitState(Enum):
    CLOSED = "closed"      # Normal operation
    OPEN = "open"          # Failing, reject calls fast
    HALF_OPEN = "half_open"  # Testing if service recovered


@dataclass
class CircuitBreaker:
    name: str
    failure_threshold: int = 5          # failures before opening
    success_threshold: int = 2          # successes in half-open before closing
    timeout_seconds: float = 30.0       # time before half-open
    excluded_exceptions: tuple = ()     # exceptions that don't count as failures

    _state: CircuitState = field(default=CircuitState.CLOSED, init=False)
    _failure_count: int = field(default=0, init=False)
    _success_count: int = field(default=0, init=False)
    _last_failure_time: float = field(default=0.0, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def call(self, func: Callable, *args, **kwargs) -> Any:
        """Execute func with circuit breaker protection."""
        with self._lock:
            if self._state == CircuitState.OPEN:
                if time.time() - self._last_failure_time >= self.timeout_seconds:
                    self._state = CircuitState.HALF_OPEN
                    self._success_count = 0
                    _logger.info(f"Circuit '{self.name}' entering HALF_OPEN")
                else:
                    raise CircuitOpenError(f"Circuit '{self.name}' is OPEN")

        try:
            result = func(*args, **kwargs)
            self._on_success()
            return result
        except self.excluded_exceptions:
            raise
        except Exception as e:
            self._on_failure()
            raise

    def _on_success(self):
        with self._lock:
            if self._state == CircuitState.HALF_OPEN:
                self._success_count += 1
                if self._success_count >= self.success_threshold:
                    self._state = CircuitState.CLOSED
                    self._failure_count = 0
                    _logger.info(f"Circuit '{self.name}' CLOSED after recovery")
            else:
                self._failure_count = 0

    def _on_failure(self):
        with self._lock:
            self._failure_count += 1
            self._last_failure_time = time.time()
            if self._state == CircuitState.HALF_OPEN:
                self._state = CircuitState.OPEN
                _logger.warning(f"Circuit '{self.name}' reopened after half-open failure")
            elif self._failure_count >= self.failure_threshold:
                self._state = CircuitState.OPEN
                _logger.warning(f"Circuit '{self.name}' OPENED after {self._failure_count} failures")

    @property
    def state(self) -> CircuitState:
        with self._lock:
            if self._state == CircuitState.OPEN:
                if time.time() - self._last_failure_time >= self.timeout_seconds:
                    return CircuitState.HALF_OPEN
            return self._state


class CircuitOpenError(Exception):
    """Raised when circuit breaker is open and rejecting calls."""
    pass


# Global circuit breakers for external services
MCP_CIRCUIT = CircuitBreaker("mcp_kite", failure_threshold=3, timeout_seconds=60)
NSE_CIRCUIT = CircuitBreaker("nse_api", failure_threshold=5, timeout_seconds=60)
KITE_CIRCUIT = CircuitBreaker("kite_api", failure_threshold=3, timeout_seconds=60)


def with_circuit_breaker(circuit: CircuitBreaker):
    """Decorator to apply circuit breaker to a function."""
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args, **kwargs):
            return circuit.call(func, *args, **kwargs)
        return wrapper
    return decorator