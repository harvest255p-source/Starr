# Hosting adapter integration

No provider was specified, so no provider API call can be authored or verified. `DisabledHostingAdapter` is the only active adapter and intentionally raises `HostingNotConfigured`; no balance is debited when deployment is unavailable.

Before enabling deployment, verify through the provider's official documentation and account: multiple concurrent apps, persistent file storage, process lifecycle, environment secrets, outbound Telegram API, deployment API, stop/restart/status/log APIs, limits and webhook/auth scheme.

Implement the `HostingAdapter` contract in `app/adapters/hosting/` and return the actual provider deployment ID and provider-reported status. Then add a registry in `get_hosting_adapter()`, provider-specific tests, retries/idempotency, resource quotas and deletion policy. Never execute customer-uploaded Python inside the BEKBUILDER API/bot process. Do not enable custom uploads until isolated execution is available and tested.
