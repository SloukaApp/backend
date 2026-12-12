# Users Module Rules

Inherits the root AGENTS.md. Public interface: `UsersService`; DTOs: `dto.py`;
documented public exceptions: `errors.py`. HTTP handlers belong in `http_errors.py`
and are registered in `main.py`, never imported by services or workers.

## Ownership & Dependencies

- Own user records, account state, email normalization, and password hashing/verification. Do not own refresh tokens or devices.
- Other modules access users through public service methods and DTOs, and may catch documented public exceptions; never access the repository or ORM models.
- The service dependency is `auth → users`. Auth coordinates registration, confirmation and password changes. The users router may use the public `get_current_user` dependency for authentication. Keep `UsersService` independent of auth.
- Credential verification returns a safe user DTO or an authentication failure result; never expose password hashes in public DTOs, HTTP responses, or logs.

## Passwords

- Passwords require at least 8 characters. Do not impose alphabet, case, digit, or special-character composition rules; special characters are allowed. Hash passwords with Argon2. Never persist, return, or log plaintext passwords.
- Keep normalization and password handling inside this module. Database constraints enforce uniqueness; a prior lookup alone does not prevent concurrent duplicates.
- `AuthService` calls `UsersService.reset_password` within the shared operation after verifying the one-time recovery code. UsersService validates and hashes the new password; auth consumes the code and revokes refresh tokens.

## Account Data

- Require a valid unique email and explicit consent at registration; store consent acceptance time and text version in `users`.
- Store email confirmation state, onboarding completion, IANA timezone and reminder settings in `users`; no separate consent/settings tables. Completing onboarding is idempotent and persists across logins.
- `GET /users/me` returns the authenticated profile. `POST /users/me/onboarding` marks onboarding complete. Both return the current profile.
- `PATCH /users/me` preserves omitted fields. A timezone must be a valid IANA name. Store reminder time as local time without a UTC offset. Enabling reminders requires both values in the resulting profile. Either value can be cleared with `null` when reminders are disabled. Invalid combinations return `422`.
- `reminders_enabled` may be omitted but cannot be null. Forward only explicitly supplied PATCH fields to the service. These fields store preferences. Push delivery is planned separately.

## Planned Capabilities

- Account deletion is pending. Auth will coordinate revocation with users. Deletion requires explicit confirmation and the current password. Remove the account's learning data and authorization immediately; delete/anonymize personal data within 30 days. Other users' independent copies remain intact.
