#!/usr/bin/env bash
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || { echo "Run ./install_mac_linux.sh first."; exit 1; }
exec .venv/bin/python -m rugproof "$@"
