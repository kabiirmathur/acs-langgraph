#!/bin/sh
# One command: sets up the environment the first time, then runs every scenario. Needs uv, git and npm.
# Usage: ./run.sh [repetitions, default 5] [scenario ...]
set -e
cd "$(dirname "$0")"
ACS="acs-adapters @ git+https://github.com/GenAI-Security-Project/agent-control-standard@bcefa01fbc163036ed94530bab55aa8aa99ae579#subdirectory=adapters"
if [ ! -f .venv/ready ]; then  # written last, so an interrupted install starts over
  rm -rf .venv
  uv venv -q --python 3.11 .venv
  uv pip install -q --python .venv/bin/python --compile-bytecode -r requirements.txt "$ACS"
  touch .venv/ready
fi
./reference.sh
exec .venv/bin/python run.py "$@"
