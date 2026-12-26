#!/usr/bin/env bash
# Run the merge tests in the backend env, plus what knowledge_pipeline needs.
#   tests/merge/run.sh            # everything (live tests skip if Qdrant is down)
#   tests/merge/run.sh -m 'not live'
#   tests/merge/run.sh -k isolation
set -euo pipefail
repo="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$repo"
exec uv run --project backend \
  --with "qdrant-client==1.20.0" --with "loguru>=0.7.2" \
  python -m pytest -c tests/merge/pytest.ini --rootdir tests/merge tests/merge "$@"
