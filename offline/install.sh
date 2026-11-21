#!/bin/sh
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
exec "$ROOT/python/bin/python3" -I "$ROOT/manage.py" install "$@"
