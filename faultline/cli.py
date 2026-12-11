"""Command-line interface for faultline."""

from __future__ import annotations

import argparse

from .chaos import ChaosConfig, ChaosEngine
from .proxy import create_proxy_server


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="faultline",
        description="Chaos engineering reverse proxy for local API and webhook development.",
    )
    parser.add_argument("--upstream", required=True, help="Target upstream base URL (e.g. https://api.stripe.com)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--latency-min", type=int, default=0, help="Min latency jitter in ms")
    parser.add_argument("--latency-max", type=int, default=0, help="Max latency jitter in ms")
    parser.add_argument("--rate-limit", type=float, default=0.0, help="Probability (0.0-1.0) of HTTP 429")
    parser.add_argument("--retry-after", type=int, default=3, help="Retry-After header seconds on 429")
    parser.add_argument("--error-503", type=float, default=0.0, help="Probability (0.0-1.0) of HTTP 503")
    parser.add_argument("--drop-stream", type=float, default=0.0, help="Probability (0.0-1.0) of mid-stream drop")
    parser.add_argument("--schema-drift", type=float, default=0.0, help="Probability (0.0-1.0) of JSON schema drift")
    parser.add_argument("--seed", type=int, default=None, help="Optional deterministic RNG seed")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = ChaosConfig(
        latency_min_ms=args.latency_min,
        latency_max_ms=args.latency_max,
        rate_limit_prob=args.rate_limit,
        retry_after_sec=args.retry_after,
        error_503_prob=args.error_503,
        drop_stream_prob=args.drop_stream,
        schema_drift_prob=args.schema_drift,
    )
    engine = ChaosEngine(cfg, seed=args.seed)
    server = create_proxy_server(args.upstream, engine, host=args.host, port=args.port)
    print(f"faultline proxy listening on http://{args.host}:{args.port} -> {args.upstream}")
    print(f"Chaos Control Dashboard: http://{args.host}:{args.port}/_faultline/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
