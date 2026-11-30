#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

if ! command -v node >/dev/null 2>&1; then
    echo "Missing required dependency: node"
    exit 1
fi

"$SCRIPT_DIR/build_web.sh"
node "$PROJECT_DIR/tests/web/smoke.mjs" "$PROJECT_DIR/build-web"
node "$SCRIPT_DIR/test_web_lsp.mjs" "$PROJECT_DIR/build-web/dynlex_web.js"
node "$PROJECT_DIR/tests/web/debug_static_values.mjs" "$PROJECT_DIR/build-web"
node "$PROJECT_DIR/tests/web/shader_vertex_inputs.mjs" "$PROJECT_DIR/build-web"
node "$PROJECT_DIR/tests/web/shader_uniforms.mjs" "$PROJECT_DIR/build-web"
node "$PROJECT_DIR/tests/web/shader_resources.mjs" "$PROJECT_DIR/build-web"
node "$PROJECT_DIR/tests/web/shader_derivatives.mjs" "$PROJECT_DIR/build-web"
