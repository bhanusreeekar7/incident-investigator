# Support Troubleshooting Notes

## General Rules
- Always verify customer claims against `data/app.log` and `data/app.db` before concluding. Customers often blame the wrong component (for example, calling a 403 CORS error an "auth bug").
- If a user says their plan didn't update after paying, check `orders`, `invoices`, `subscriptions`, and whether the endpoint served a cached response.
- If logs only show a generic error without request details, user ID, or matching DB rows, do not guess the root cause. Return `insufficient_evidence` and ask the customer for a request timestamp, user ID, or trace ID.

## Known Patterns
- `401` on webhooks right after secret rotation is often caused by trailing whitespace/newlines in `WEBHOOK_SECRET`.
- `429` on `/orders` means rate limiting, not an invalid API key. Never tell the customer to rotate their API key for a `429`.
- `504` on `/orders/search` indicates a slow SQL query exceeding the 100ms threshold.
- Concurrent credit deductions should update `users.credits` atomically; if two concurrent requests read the same starting balance, it is a race condition.
