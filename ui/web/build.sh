#!/usr/bin/env bash
# Laptop only (needs Node): builds ui/web into ui/static.  The build runs in a folder OUTSIDE OneDrive/S:
# (node_modules is ~300 MB) given as $1; ui/static is what the VDI serves - no Node needed there.
set -euo pipefail
# Find the editable app files and the separate working folder used to build them.
WEB="$(cd "$(dirname "$0")" && pwd)"
B="${1:?usage: build.sh <build folder outside OneDrive>}"
mkdir -p "$B"
# Bring the build tools into the working folder before preparing the app.
cp "$WEB/package.json" "$B/"
[ -d "$B/node_modules" ] || (cd "$B" && npm install --no-audit --no-fund)
rm -rf "$B/app" "$B/components" "$B/lib" "$B/public" "$B/out"
cp -r "$WEB/app" "$WEB/components" "$WEB/lib" "$WEB/public" "$WEB/next.config.mjs" "$WEB/postcss.config.mjs" "$WEB/tsconfig.json" "$B/"
# Create the finished pages first, then refresh the copy served by the VDI.
(cd "$B" && npx next build)
rm -rf "$WEB/../static"
cp -r "$B/out" "$WEB/../static"
echo "Built into ui/static"
