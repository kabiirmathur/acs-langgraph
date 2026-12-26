#!/bin/sh
# Fetches the TypeScript reference Guardian at the pinned commit, unmodified, with Bun and its locked dependencies.
# Everything goes into .reference/ (about 200 MB). Needs git and npm.
set -e
cd "$(dirname "$0")"
COMMIT=bcefa01fbc163036ed94530bab55aa8aa99ae579
[ -f .reference/ready ] && exit 0
rm -rf .reference && mkdir .reference && cd .reference
npm install --silent --no-fund --no-audit --prefix bun bun@1.4.5
git init -q acs && cd acs
git remote add origin https://github.com/GenAI-Security-Project/agent-control-standard
git sparse-checkout set reference-implementations/agt specification
git fetch -q --depth 1 --filter=blob:none origin $COMMIT
git checkout -q FETCH_HEAD
cd reference-implementations/agt
../../../bun/node_modules/.bin/bun install --frozen-lockfile --silent
touch ../../../ready
