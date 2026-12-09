REGISTRY ?= quay.io/rhel-security
TAG ?= latest
DATE_TAG := $(shell date +%Y%m%d)
SSH_KEY ?= ~/.ssh/idm_ci_key

SERVICES := api mcp kbs ui
BOOTC_IMAGES := idm-identity arbiter-attestation arbiter-signing arbiter-agent

CLUSTER_HUB ?= 10.0.198.15
CLUSTER_AGENT ?= 10.0.198.239
CLUSTER_IDM ?= 10.0.198.108

.PHONY: build-services build-bootc build-selinux build-all
.PHONY: push-services push-bootc push-all
.PHONY: upgrade-hub upgrade-agent upgrade-all service-update
.PHONY: verify audit-selinux qcow2 test lint

# ── Build ─────────────────────────────────────────────────────────

build-selinux:
	$(MAKE) -C deploy/selinux

build-services:
	@for svc in $(SERVICES); do \
	    echo "=== Building $$svc ==="; \
	    podman build -f deploy/containerfiles/Containerfile.$$svc \
	        -t $(REGISTRY)/arbiter-hub-$$svc:$(TAG) .; \
	done

build-bootc: build-selinux
	deploy/bootc/build-all.sh --registry=$(REGISTRY) --tag=$(TAG)

build-all: build-selinux build-services build-bootc

# ── Push ──────────────────────────────────────────────────────────

push-services:
	@for svc in $(SERVICES); do \
	    echo "=== Pushing $$svc ==="; \
	    podman push $(REGISTRY)/arbiter-hub-$$svc:$(TAG); \
	    podman tag $(REGISTRY)/arbiter-hub-$$svc:$(TAG) \
	        $(REGISTRY)/arbiter-hub-$$svc:$(DATE_TAG); \
	    podman push $(REGISTRY)/arbiter-hub-$$svc:$(DATE_TAG); \
	done

push-bootc:
	@for img in $(BOOTC_IMAGES); do \
	    echo "=== Pushing $$img ==="; \
	    podman push $(REGISTRY)/arbiter-bootc:$$img; \
	done

push-all: push-services push-bootc

# ── Upgrade ───────────────────────────────────────────────────────

upgrade-hub:
	tools/arbiter-upgrade $(REGISTRY)/arbiter-bootc:arbiter-attestation \
	    --role=hub --remote=$(CLUSTER_HUB) --ssh-key=$(SSH_KEY)

upgrade-agent:
	tools/arbiter-upgrade $(REGISTRY)/arbiter-bootc:arbiter-agent \
	    --role=agent --remote=$(CLUSTER_AGENT) --ssh-key=$(SSH_KEY)

upgrade-all: upgrade-hub upgrade-agent

service-update:
	@echo "=== Pulling latest service containers on hub ==="
	ssh -i $(SSH_KEY) root@$(CLUSTER_HUB) "podman auto-update"

# ── Verify ────────────────────────────────────────────────────────

verify:
	@echo "=== Hub health ==="
	@ssh -i $(SSH_KEY) root@$(CLUSTER_HUB) \
	    "curl -sf http://localhost:8400/health | python3 -m json.tool"
	@echo "=== Backends ==="
	@ssh -i $(SSH_KEY) root@$(CLUSTER_HUB) '\
	    TOKEN=$$(curl -sk -X POST http://localhost:8400/auth/local \
	        -H "Content-Type: application/json" \
	        -d '"'"'{"password":"REBUILDSVCPASS"}'"'"' \
	        | python3 -c "import sys,json; print(json.load(sys.stdin)[\"access_token\"])"); \
	    curl -s -H "Authorization: Bearer $$TOKEN" http://localhost:8400/backends \
	        | python3 -m json.tool'
	@echo "=== Workloads ==="
	@ssh -i $(SSH_KEY) root@$(CLUSTER_HUB) '\
	    TOKEN=$$(curl -sk -X POST http://localhost:8400/auth/local \
	        -H "Content-Type: application/json" \
	        -d '"'"'{"password":"REBUILDSVCPASS"}'"'"' \
	        | python3 -c "import sys,json; print(json.load(sys.stdin)[\"access_token\"])"); \
	    curl -s -H "Authorization: Bearer $$TOKEN" http://localhost:8400/workloads \
	        | python3 -c "import sys,json; d=json.load(sys.stdin); print(f\"Total: {d[\\\"total\\\"]} workloads\")"'

audit-selinux:
	@echo "=== SELinux audit: hub ==="
	ssh -i $(SSH_KEY) root@$(CLUSTER_HUB) "bash -s" < tools/selinux-audit.sh hub
	@echo "=== SELinux audit: agent ==="
	ssh -i $(SSH_KEY) root@$(CLUSTER_AGENT) "bash -s" < tools/selinux-audit.sh agent

# ── qcow2 (fresh install) ────────────────────────────────────────

qcow2:
	@mkdir -p output
	sudo podman run --rm -it --privileged \
	    --pull=newer --security-opt label=type:unconfined_t \
	    -v ./output:/output \
	    quay.io/centos-bootc/bootc-image-builder:latest \
	    --type qcow2 --rootfs xfs \
	    $(REGISTRY)/arbiter-bootc:arbiter-attestation

# ── Test / Lint ───────────────────────────────────────────────────

test:
	pytest tests/ -v

lint:
	ruff check .
	ruff format --check .
