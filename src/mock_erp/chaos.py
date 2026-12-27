"""Deliberate latency and failures, so clients must cope with a realistic ERP."""

import random
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from fastapi import HTTPException

Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class ChaosConfig:
    min_latency_ms: int = 0
    max_latency_ms: int = 0
    error_rate: float = 0.0
    seed: int = 0

    def __post_init__(self) -> None:
        if not 0 <= self.error_rate <= 1:
            raise ValueError("error_rate must be between 0 and 1")
        if not 0 <= self.min_latency_ms <= self.max_latency_ms:
            raise ValueError("latency must satisfy 0 <= min_latency_ms <= max_latency_ms")

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "ChaosConfig":
        return cls(
            min_latency_ms=int(env.get("ERP_MIN_LATENCY_MS", "0")),
            max_latency_ms=int(env.get("ERP_MAX_LATENCY_MS", "0")),
            error_rate=float(env.get("ERP_ERROR_RATE", "0")),
            seed=int(env.get("ERP_CHAOS_SEED", "0")),
        )


def make_chaos(config: ChaosConfig, sleep: Sleep) -> Callable[[], Awaitable[None]]:
    """Build a FastAPI dependency that delays a request and sometimes fails it."""
    rng = random.Random(config.seed)

    async def chaos() -> None:
        # Draw both numbers up front: concurrent requests must not change the sequence.
        delay = rng.uniform(config.min_latency_ms, config.max_latency_ms) / 1000
        fails = rng.random() < config.error_rate
        if delay:
            await sleep(delay)
        if fails:
            raise HTTPException(503, "ERP temporarily unavailable", headers={"Retry-After": "1"})

    return chaos
