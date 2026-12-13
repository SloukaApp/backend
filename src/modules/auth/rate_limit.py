"""Auth budgets; subjects deliberately contain email/IP per the agreed policy."""

from src.core.config import RateLimitConfig
from src.core.rate_limit import Budget, RateLimiter


class AuthRateLimits:
    def __init__(self, limiter: RateLimiter, config: RateLimitConfig) -> None:
        self.limiter = limiter
        self.config = config

    async def confirmation(self, email: str) -> None:
        await self.limiter.check_many(
            [
                Budget(
                    "confirmation:email",
                    email,
                    self.config.confirmation_email_window_seconds,
                    self.config.confirmation_email_max_attempts,
                ),
            ],
        )

    async def login(self, email: str, ip: str) -> None:
        await self.limiter.check_many(
            [
                Budget(
                    "login:account_ip",
                    f"{len(email)}:{email}:{ip}",
                    self.config.login_window_seconds,
                    self.config.login_max_attempts,
                ),
            ],
        )

    async def password_reset(self, email: str) -> None:
        await self.limiter.check_many(
            [
                Budget(
                    "password_reset:email",
                    email,
                    self.config.password_reset_email_window_seconds,
                    self.config.password_reset_email_max_attempts,
                ),
            ],
        )
