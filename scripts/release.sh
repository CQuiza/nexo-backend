#!/usr/bin/env bash
# Construye imágenes versionadas, congela OpenAPI y genera SBOM del RC.
set -euo pipefail

cd "$(dirname "$0")/.."
VERSION="${NEXO_VERSION:-1.0.0-rc.1}"
RELEASE="${NEXO_RELEASE:-$VERSION}"
ROOT="$(cd .. && pwd)"
DOCS="$ROOT/docs/release"

echo "== NEXO release $VERSION =="
mkdir -p "$DOCS"

echo "== Backend =="
docker build -t "nexo-backend:$VERSION" .
docker tag "nexo-backend:$VERSION" "nexo-backend:$RELEASE"

echo "== Frontend =="
docker build \
  --build-arg "VITE_SENTRY_RELEASE=$RELEASE" \
  --build-arg "VITE_SENTRY_ENVIRONMENT=${SENTRY_ENVIRONMENT:-production}" \
  -t "nexo-frontend:$VERSION" "$ROOT/nexo-frontend"
docker tag "nexo-frontend:$VERSION" "nexo-frontend:$RELEASE"

echo "== OpenAPI =="
if curl -fsS "http://127.0.0.1:8000/openapi.json" -o "$ROOT/nexo-frontend/openapi.json"; then
  (cd "$ROOT/nexo-frontend" && pnpm openapi:generate && pnpm openapi:check)
  echo "OpenAPI congelado en nexo-frontend/openapi.json"
else
  echo "Aviso: API no disponible; se conserva el OpenAPI existente."
fi

echo "== SBOM =="
SBOM="$DOCS/sbom-$VERSION.spdx.json"
if command -v syft >/dev/null 2>&1; then
  syft . -o spdx-json > "$SBOM"
elif docker run --rm -v "$PWD:/src" anchore/syft:latest dir:/src -o spdx-json > "$SBOM" 2>/dev/null; then
  echo "SBOM generado con contenedor syft"
else
  {
    echo "# SBOM de respaldo ($VERSION)"
    echo "## Backend"
    uv run pip list --format=freeze 2>/dev/null || true
    echo "## Frontend"
    (cd "$ROOT/nexo-frontend" && pnpm list --prod --depth 0) 2>/dev/null || true
  } > "$DOCS/sbom-$VERSION.txt"
  echo "Aviso: syft no disponible; se generó inventario de respaldo en $DOCS/sbom-$VERSION.txt"
fi

echo "Listo: nexo-backend:$VERSION nexo-frontend:$VERSION"
