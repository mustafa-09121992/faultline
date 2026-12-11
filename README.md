# faultline

**Chaos Engineering Proxy for Local API & Webhook Development** — sits between your local app and third-party APIs (Stripe, LLMs, payment gateways) to inject realistic production failures before you ship.

## Features
- **Latency Jitter** — Uniformly delays responses between `--latency-min` and `--latency-max` ms.
- **HTTP 429 Rate Limits + `Retry-After`** — Test exponential backoff and rate-limit handling reliably.
- **HTTP 503 Transient Outages** — Simulate upstream gateway drops.
- **Mid-Stream TCP / Body Drops** — Truncates responses mid-transfer to catch brittle HTTP clients.
- **JSON Schema Drift** — Randomly drops a key, renames a key (`_v2`), or coerces types in proxied JSON payloads.
- **Live Chaos Control Plane (`/_faultline/`)** — Adjust fault probabilities in real time via Web UI or REST API without restarting.

## Quickstart
```bash
# Proxy local traffic to any upstream with live chaos injection
python3 -m faultline --upstream https://api.github.com --port 8080 --rate-limit 0.15 --schema-drift 0.2 --latency-max 400

# Open the Chaos Control Dashboard
open http://127.0.0.1:8080/_faultline/
```

## Tests
```bash
python3 -m unittest discover -s tests -v
```

See [`ARCHITECTURE.md`](ARCHITECTURE.md) for the request pipeline and deterministic seeding details.

## License
MIT
