#!/bin/sh
# `node` on the PATH for ARC runner jobs. hashicorp/setup-terraform installs a
# `terraform` wrapper whose first line is `#!/usr/bin/env node`; the stock
# actions-runner image ships Node.js only under /home/runner/externals/, not on
# PATH. Prefer node24 (bundled by runner 2.339.0) and fall back to any
# two-digit glibc node directory (never *_alpine musl builds).
best='/home/runner/externals/node24/bin/node'
if [ ! -f "$best" ] || [ ! -x "$best" ]; then
  best=""
  for n in /home/runner/externals/node[0-9][0-9]/bin/node; do
    [ -f "$n" ] && [ -x "$n" ] && best="$n"
  done
fi
if [ -z "$best" ]; then
  echo "node: the runner ships no Node.js under /home/runner/externals" >&2
  exit 127
fi
exec "$best" "$@"
