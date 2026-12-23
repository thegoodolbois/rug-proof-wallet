#!/usr/bin/env bash
# Rug Proof Wallet - install (macOS / Linux)
set -e
cd "$(dirname "$0")"
echo "=== Rug Proof Wallet - install ==="

if ! command -v python3 >/dev/null; then
  echo "Python 3 is needed: macOS 'brew install python python-tk' / Debian-Ubuntu 'sudo apt install python3 python3-venv python3-tk'"
  exit 1
fi
python3 -c "import tkinter" 2>/dev/null || {
  echo "Tkinter is missing: macOS 'brew install python-tk' / Debian-Ubuntu 'sudo apt install python3-tk'"; exit 1; }

python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip >/dev/null
.venv/bin/python -m pip install -r requirements.txt

if ! command -v ollama >/dev/null; then
  if [ "$(uname)" = "Darwin" ]; then
    echo "Install Ollama from https://ollama.com/download (or 'brew install ollama'), then run this script again."
    exit 1
  fi
  echo "Installing Ollama (official script)..."
  curl -fsSL https://ollama.com/install.sh | sh
fi

echo "Downloading the two review models (about 2 GB, once)..."
ollama pull gemma3:1b
ollama pull qwen2.5-coder:1.5b

chmod +x run.sh
echo
echo "Done. Start the app with ./run.sh"
