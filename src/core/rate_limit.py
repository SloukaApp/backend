from dataclasses import dataclass, field
from typing import Literal, cast

from redis.asyncio import Redis
from redis.exceptions import RedisError

from src.core.errors import RateLimitExceededError, RateLimitUnavailableError
from src.core.redis import log_redis_failure, redis_call
from src.core.telemetry import record_rate_limit_rejection, stage

# Each hash stores two adjacent intervals. A rejected check leaves its own counters unchanged.
_SCRIPT = """
local time = redis.call('TIME')
local now = tonumber(time[1]) + tonumber(time[2]) / 1000000
local states = {}
local retry = 0
local denied = {}
for i, key in ipairs(KEYS) do
    local window = tonumber(ARGV[2 * i - 1])
    local maximum = tonumber(ARGV[2 * i])
    local interval = math.floor(now / window)
    local elapsed = now - interval * window
    local values = redis.call('HMGET', key, 'interval', 'current', 'previous')
    local stored = tonumber(values[1])
    local current = 0
    local previous = 0
    if stored == interval then
        current = tonumber(values[2]) or 0
        previous = tonumber(values[3]) or 0
    elseif stored == interval - 1 then
        previous = tonumber(values[2]) or 0
    end
    local estimate = current + previous * (1 - elapsed / window)
    if estimate + 1 > maximum then
        table.insert(denied, i)
        local delay
        if current + 1 <= maximum and previous > 0 then
            delay = window * (current + previous + 1 - maximum) / previous - elapsed
        else
            -- After rollover current becomes previous; solve its linear decay.
            delay = window - elapsed
            if current > 0 then
                delay = delay + window * math.max(0, (current + 1 - maximum) / current)
            end
        end
        retry = math.max(retry, math.max(1, math.ceil(delay)))
    end
    states[i] = {interval, current, previous, window}
end
if retry > 0 then return {retry, unpack(denied)} end
for i, key in ipairs(KEYS) do
    local state = states[i]
    redis.call('HSET', key, 'interval', state[1],
               'current', state[2] + 1, 'previous', state[3])
    redis.call('EXPIRE', key, 2 * state[4])
end
return 0
"""


type IpBudgetName = Literal[
    "api:ip",
    "search:ip",
    "login:ip",
    "confirmation:ip",
    "password_reset:ip",
]
type BudgetName = (
    IpBudgetName
    | Literal[
        "search:account",
        "login:account_ip",
        "confirmation:email",
        "password_reset:email",
    ]
)


@dataclass(frozen=True, slots=True)
class Budget:
    name: BudgetName
    subject: str = field(repr=False)
    window: int
    maximum: int


class RateLimiter:
    def __init__(self, redis: Redis, key_prefix: str) -> None:
        self.redis = redis
        self.key_prefix = key_prefix

    async def check_many(self, budgets: list[Budget]) -> None:
        """Check all budgets atomically; a denial consumes none of them."""
        keys = [
            f"{self.key_prefix}:rate_limit:{{rate_limit}}:{item.name}:{item.subject}"
            for item in budgets
        ]
        arguments: list[int] = []
        for budget in budgets:
            arguments.extend((budget.window, budget.maximum))
        try:
            with stage("rate_limit.check"), redis_call("EVAL"):
                result = cast(
                    int | list[int], await self.redis.eval(_SCRIPT, len(keys), *keys, *arguments)
                )
        except RedisError as exc:
            log_redis_failure("rate limit check", exc)
            raise RateLimitUnavailableError() from exc
        if isinstance(result, list):
            retry, *indices = result
            denied: tuple[BudgetName, ...] = tuple(budgets[i - 1].name for i in indices)
            record_rate_limit_rejection(denied)
            raise RateLimitExceededError(retry)
