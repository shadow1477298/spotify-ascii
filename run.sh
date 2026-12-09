#!/usr/bin/env bash
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Virtual env not found. Run ./setup.sh first."
  exit 1
fi
exec .venv/bin/python spotify_ascii.py "$@"