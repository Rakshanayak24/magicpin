# Context First Vera

`bot.py` is a stateful FastAPI service for the magicpin AI Challenge. It composes deterministic WhatsApp messages directly from the pushed category, merchant, trigger, and (when consent permits) customer contexts.

The composer prioritizes: a verifiable trigger fact, category-aware vocabulary, the merchant’s own performance/offers/history, and one low-friction CTA. It retrieves referenced digest items from the current category payload, so new judge-injected context is immediately usable. Customer outreach is suppressed when consent or opt-in is absent.

Reply handling is intentionally conservative: it detects repeated WhatsApp Business auto-replies, ends on STOP/hostility, waits when asked, and moves straight into execution after a merchant commits. No merchant or customer payload is transmitted outside the test environment.

Run locally with `uvicorn bot:app --host 0.0.0.0 --port 8080`.

The main tradeoff is using transparent rules instead of an external LLM: outputs are reliably fast, private, deterministic, and grounded, while creative phrasing is constrained to the facts made available by the harness.
