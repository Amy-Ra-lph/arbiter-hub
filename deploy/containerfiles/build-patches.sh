#!/bin/bash
# Build patched container images from fix/assessment-response branch
# Run from repo root: ./deploy/containerfiles/build-patches.sh
#
# Optional: push to quay.io after build
#   ./deploy/containerfiles/build-patches.sh --push
set -euo pipefail

REGISTRY="${REGISTRY:-quay.io/rhel-security}"
TAG="${TAG:-patched}"
PUSH=false
[[ "${1:-}" == "--push" ]] && PUSH=true

cd "$(git rev-parse --show-toplevel)"

echo "=== Building patched API image ==="
podman build -t "${REGISTRY}/arbiter-hub-api:${TAG}" \
    -f deploy/containerfiles/Containerfile.patch-hub-api .

echo "=== Building patched agent image ==="
podman build -t "${REGISTRY}/arbiter-hub-agent:${TAG}" \
    -f deploy/containerfiles/Containerfile.patch-agent .

echo "=== Building patched IdM image ==="
podman build -t "${REGISTRY}/arbiter-hub-idm:${TAG}" \
    -f deploy/containerfiles/Containerfile.patch-idm .

echo "=== Building governed-agent standalone image ==="
podman build -t "${REGISTRY}/arbiter-governed-agent:${TAG}" \
    -f demo/agents/Containerfile.governed-agent demo/agents/

echo ""
echo "=== Built images ==="
podman images --filter "reference=${REGISTRY}/*:${TAG}" \
    --format "{{.Repository}}:{{.Tag}}  {{.Size}}  {{.Created}}"

if $PUSH; then
    echo ""
    echo "=== Pushing to ${REGISTRY} ==="
    for img in arbiter-hub-api arbiter-hub-agent arbiter-hub-idm arbiter-governed-agent; do
        podman push "${REGISTRY}/${img}:${TAG}"
    done
    echo "=== Push complete ==="
fi
