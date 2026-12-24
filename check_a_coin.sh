#!/bin/sh
# "Check a coin" window - check any coin before you buy it (no wallet needed)
cd "$(dirname "$0")"
. .venv/bin/activate 2>/dev/null
exec python3 -m rugproof --self-check
