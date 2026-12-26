# Acme Billing API — Architecture Notes

## Authentication & Authorization
- All authenticated endpoints require `Authorization: Bearer <jwt>`.
- Tokens expire after 1 hour (`HS256`).
- Admin routes (`/admin/*`) require `users.role = 'admin'` in SQLite.

## CORS
- Only origins listed in `ALLOWED_ORIGINS` (`http://localhost:3000`, `https://dashboard.acme.io`) are allowed.
- Requests from unlisted browser origins return `403`.

## Billing & Webhooks
- `POST /webhooks/payment` validates `X-Webhook-Secret` against the `WEBHOOK_SECRET` environment variable.
- Webhook processing must be idempotent by `event_id` in `invoices` so retried webhooks never double-invoice a customer.
- When a payment webhook succeeds, both `invoices` and `subscriptions` must be updated.

## Caching & Timezones
- Subscription timestamps (`subscriptions.expires_at`) are always stored and compared in UTC.
- Any in-memory plan cache must be invalidated whenever a user's subscription changes.

## Rate Limiting
- `GET /orders` allows 5 requests per 10-second window per API key. Exceeding it returns `429` with `Retry-After: 60`.
