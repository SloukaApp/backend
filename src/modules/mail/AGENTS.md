# Mail Module Rules

Inherits the [backend rules](../../../AGENTS.md). The public interface consists of
`MailService.send_confirmation`, `MailService.send_password_reset` and the `CodeEmail` DTO.

## Ownership & Dependencies

- Mail formats code emails and delivers them through the `MailSender` protocol. The worker assembles `SmtpMailer` with worker SMTP settings in `src/worker/bootstrap.py`.
- [Auth](../auth/AGENTS.md) owns reservations, account checks, code derivation, expiry, revocation and consumption. Keep auth and mail independent. The worker coordinates their public operations in `src/worker/tasks/auth_mail.py`.
- Publish only the reservation ID and request context to the queue. Keep addresses, codes and credentials out of logs. Never persist message bodies or codes in the application database.

## Delivery & Retries

- The worker prepares delivery through `AuthService` inside a UoW. Skip inactive or missing reservations. Pass a materialized `CodeEmail` to mail after the transaction closes. SMTP runs outside database transactions.
- Include the case-sensitive code, app instructions, validity period from reservation and single-use rule. Omit links and API details. Use the reservation creation time for `Date` and the reservation UUID plus sender domain for `Message-ID`. Preserve both across attempts.
- Make one initial attempt and up to `SMTP__MAX_RETRIES` retries (default 2). Before each retry, call the worker’s `can_retry` callback. It checks current eligibility through auth in a fresh database scope. Stop on rejection or expiry.
- Bound each SMTP attempt by the smaller of `SMTP__TIMEOUT_SECONDS` and the code’s remaining lifetime. Close the connection on every path. The adapter translates SMTP, network and timeout failures to `SmtpDeliveryError`.
- After the final handled SMTP failure, log a warning and return. The worker acknowledges completed tasks, including skipped and exhausted deliveries. Acknowledgement removes the stream entry and does not certify delivery.
- An interrupted task can be reclaimed before acknowledgement. An active reservation yields the same code on redelivery. Duplicate email is possible if SMTP succeeded before interruption.

## Change Verification

For delivery changes, check both message types with a fake sender. Verify stable headers, expiry, revocation before retry, retry exhaustion and worker acknowledgement. Keep live SMTP out of automated tests.
