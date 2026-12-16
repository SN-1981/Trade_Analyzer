#!/usr/bin/env python3
"""
Rate limiting for external API calls (MCP, NSE, etc.).
Token bucket implementation with configurable limits.
"""
import time
import threading
from functools import wraps
from typing import Dict, Optional
from dataclasses import dataclass, field
# sweep: structured_logging logger import removed (never referenced here)


@dataclass
class TokenBucket:
    """Token bucket for rate limiting."""
    capacity: int
    refill_rate: float  # tokens per second
    tokens: float = field(default=0.0, init=False)
    last_refill: float = field(default_factory=time.time, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)
    
    def __post_init__(self):
        self.tokens = float(self.capacity)
    
    def consume(self, tokens: int = 1) -> bool:
        """Try to consume tokens. Returns True if successful."""
        with self._lock:
            now = time.time()
            # Refill tokens based on elapsed time
            elapsed = now - self.last_refill
            self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_rate)
            self.last_refill = now
            
            if self.tokens >= tokens:
                self.tokens -= tokens
                return True
            return False
    
    def wait_for_tokens(self, tokens: int = 1, timeout: float = 30.0) -> bool:
        """Wait until tokens are available. Returns True if acquired, False on timeout."""
        start = time.time()
        while time.time() - start < timeout:
            if self.consume(tokens):
                return True
            time.sleep(0.1)
        return False
    
    @property
    def available_tokens(self) -> float:
        with self._lock:
            now = time.time()
            elapsed = now - self.last_refill
            return min(self.capacity, self.tokens + (now - self.last_refill) * self.refill_rate)


class RateLimiter:
    """
    Manages rate limits for multiple endpoints/services.
    Each endpoint gets its own token bucket.
    """
    
    def __init__(self):
        self._buckets: Dict[str, TokenBucket] = {}
        self._lock = threading.Lock()
    
    def get_bucket(self, key: str, capacity: int, refill_rate: float) -> TokenBucket:
        """Get or create a token bucket for the given key."""
        with self._lock:
            if key not in self._buckets:
                self._buckets[key] = TokenBucket(capacity=capacity, refill_rate=refill_rate)
            return self._buckets[key]
    
    def acquire(self, key: str, capacity: int, refill_rate: float, tokens: int = 1, timeout: float = 30.0) -> bool:
        """Acquire tokens for the given key. Blocks until available or timeout."""
        bucket = self.get_bucket(key, capacity, refill_rate)
        return bucket.wait_for_tokens(tokens, timeout)
    
    def try_acquire(self, key: str, capacity: int, refill_rate: float, tokens: int = 1) -> bool:
        """Try to acquire tokens without blocking. Returns True if successful."""
        bucket = self.get_bucket(key, capacity, refill_rate)
        return bucket.consume(tokens)
    
    def get_status(self, key: str) -> Optional[Dict]:
        """Get current status of a rate limiter bucket."""
        with self._lock:
            if key in self._buckets:
                bucket = self._buckets[key]
                return {
                    "capacity": bucket.capacity,
                    "refill_rate": bucket.refill_rate,
                    "available_tokens": bucket.available_tokens,
                }
        return None


# Global rate limiters for different services
MCP_RATE_LIMITER = RateLimiter()
NSE_RATE_LIMITER = RateLimiter()
KITE_RATE_LIMITER = RateLimiter()


class MCPRateLimiter:
    """
    Convenience wrapper for MCP-specific rate limiting.
    Uses global MCP_RATE_LIMITER with configurable limits.
    """
    
    def __init__(self, 
                 calls_per_minute: int = 30,
                 burst_allowance: int = 5):
        self.calls_per_minute = calls_per_minute
        self.burst_allowance = burst_allowance
        self.refill_rate = calls_per_minute / 60.0  # tokens per second
        self.capacity = calls_per_minute + burst_allowance
    
    def acquire(self, key: str = "default", tokens: int = 1, timeout: float = 30.0) -> bool:
        """Acquire rate limit tokens for MCP call."""
        return MCP_RATE_LIMITER.acquire(
            key, 
            capacity=self.capacity, 
            refill_rate=self.refill_rate,
            tokens=tokens,
            timeout=timeout
        )
    
    def try_acquire(self, key: str = "default", tokens: int = 1) -> bool:
        """Try to acquire without blocking."""
        return MCP_RATE_LIMITER.try_acquire(
            key,
            capacity=self.capacity,
            refill_rate=self.refill_rate,
            tokens=tokens
        )


# Default instance for MCP calls
DEFAULT_MCP_LIMITER = MCPRateLimiter()


def with_rate_limit(limiter: MCPRateLimiter = None, key: str = "default", tokens: int = 1, timeout: float = 30.0):
    """Decorator to apply rate limiting to a function."""
    if limiter is None:
        limiter = DEFAULT_MCP_LIMITER
    
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            if not limiter.acquire(key, tokens, timeout=timeout):
                raise RateLimitExceeded(f"Rate limit exceeded for {key}")
            return func(*args, **kwargs)
        return wrapper
    return decorator


class RateLimitExceeded(Exception):
    """Raised when rate limit is exceeded and timeout expires."""
    pass