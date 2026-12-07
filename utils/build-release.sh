#!/usr/bin/env bash
# Build an arbiter.hub collection tarball for a given semver version.
set -euo pipefail

COLLECTION_DIR="ansible_collections/arbiter/hub"
VERSION="${1:?Usage: $0 <version>}"

# Validate semver
if ! [[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "ERROR: Version must be semver (e.g., 0.2.0)" >&2
    exit 1
fi

# Update galaxy.yml version
sed -i "s/^version: .*/version: $VERSION/" "$COLLECTION_DIR/galaxy.yml"

# Build tarball
cd "$COLLECTION_DIR"
ansible-galaxy collection build --force

echo ""
echo "Built: arbiter-hub-${VERSION}.tar.gz"
echo "Install: ansible-galaxy collection install arbiter-hub-${VERSION}.tar.gz"
echo "Publish: ansible-galaxy collection publish arbiter-hub-${VERSION}.tar.gz"
