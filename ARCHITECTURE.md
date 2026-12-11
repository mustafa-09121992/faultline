# Architecture — `faultline`

## Request Pipeline
`faultline` sits transparently between your local application and any HTTP upstream (Stripe, OpenAI, internal microservices, or webhook receivers):

```text
Local App ──▶ faultline Proxy (127.0.0.1:8080) ──▶ Real Upstream API
                   │
                   ├─ 1. Latency Jitter      (uniform delay [min_ms, max_ms])
                   ├─ 2. HTTP 429 Rate Limit (short-circuits with Retry-After header)
                   ├─ 3. HTTP 503 Upstream   (simulates transient gateway outage)
                   ├─ 4. Upstream Forward    (streams method, headers, body)
                   ├─ 5. Mid-Stream Drop     (truncates response body / resets socket)
                   ├─ 6. JSON Schema Drift   (drops/renames a JSON key or mutates type)
                   └─ 7. Control Plane UI    (`/_faultline/` live config & event ring buffer)
```

## Design Trade-Offs
- **Deterministic Seed Support (`--seed`)**: Passing a fixed seed makes chaos test suites 100% reproducible in CI.
- **Zero-Dependency Threading Proxy**: Uses Python's stdlib `ThreadingHTTPServer` + `urllib` so it starts in <50ms with zero container or runtime setup.
- **In-Band Control Plane (`/_faultline/*`)**: Operators can dial fault probabilities up or down mid-session without restarting the proxy or changing client URLs.
