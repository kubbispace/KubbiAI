.DEFAULT_GOAL := help
.PHONY: help setup test check check-python check-go workflow-lint k8s-check k8s-up k8s-status k8s-down lint sast duplicates dast coverage quality hooks demo api worker agent cli pi web demo-stack images
GOSEC_VERSION := v2.30.0
GOSEC := .local/tools/gosec-$(GOSEC_VERSION)
ACTIONLINT := .local/tools/actionlint-v1.7.12

help: ## List available commands
	@awk 'BEGIN {print "KubbiAI — available commands:\n"} /^[a-zA-Z0-9_-]+:.*## / {split($$0, fields, ":"); description=$$0; sub(/^.*## /, "", description); printf "  make %-20s %s\n", fields[1], description}' $(MAKEFILE_LIST)

setup: ## Install locked dependencies and build the agent runtime & SPA
	uv sync --extra sandbox
	npm --prefix agent-service ci --ignore-scripts
	npm --prefix agent-service run build
	npm --prefix web ci --ignore-scripts --no-audit --no-fund
	npm --prefix web run build

test: ## Run Python, Go (race detector), agent runtime, and SPA test suites
	uv run pytest
	go -C cli test -race ./...
	npm --prefix agent-service run build
	npm --prefix agent-service test
	npm --prefix web test

check: check-python check-go ## Run linters, formatting, and type checks
	agent-service/node_modules/.bin/biome lint agent-service/src web/src src/kubbiai/static/pi.js src/kubbiai/static/markdown.js --error-on-warnings
	npm --prefix agent-service run check
	npm --prefix web run typecheck

check-python: ## Run Ruff lint and format checks
	uv run ruff check .
	uv run ruff format --check .

check-go: ## Run Go formatting and vet checks
	uv run python scripts/check_go_format.py
	go -C cli vet ./...

lint: check ## Alias for check

$(GOSEC):
	mkdir -p .local/tools
	GOBIN="$(CURDIR)/.local/tools" go install github.com/securego/gosec/v2/cmd/gosec@$(GOSEC_VERSION)
	mv .local/tools/gosec $(GOSEC)

sast: $(GOSEC) ## Run Bandit and gosec static analysis
	mkdir -p .local/quality
	uv run bandit -c pyproject.toml -r src/kubbiai -f json -o .local/quality/bandit.json
	cd cli && ../$(GOSEC) -fmt=json -out=../.local/quality/gosec.json ./...

duplicates: ## Measure code duplication with jscpd
	agent-service/node_modules/.bin/jscpd src/kubbiai agent-service/src cli

$(ACTIONLINT):
	mkdir -p .local/tools
	GOBIN="$(CURDIR)/.local/tools" go install github.com/rhysd/actionlint/cmd/actionlint@v1.7.12
	mv .local/tools/actionlint $(ACTIONLINT)

workflow-lint: $(ACTIONLINT) ## Validate GitHub Actions workflows
	$(ACTIONLINT) -shellcheck= -pyflakes= .github/workflows/*.yml

k8s-check: ## Validate Kubernetes Helm charts offline
	uv run pytest -q tests/test_k8s_charts.py

coverage: ## Run Python tests with coverage reporting
	mkdir -p .local/quality
	uv run pytest --cov=kubbiai --cov-report=term:skip-covered --cov-report=json:.local/quality/coverage.json

dast: pi ## Run dynamic security scan with ZAP against local stack
	uv run python scripts/dast.py

quality: check workflow-lint sast duplicates coverage ## Run full local quality gate

hooks: ## Install pre-commit hooks
	uv run pre-commit install

demo: ## Initialize synthetic demo database and keys
	uv run kubbiai --demo init-demo

api: ## Run the demo API server
	uv run kubbiai --demo api

worker: ## Run the demo tool executor worker
	uv run kubbiai --demo worker

agent: ## Run the demo agent worker
	uv run kubbiai --demo agent

cli: ## Build the kubbi Go CLI binary locally
	go -C cli build -o ../.local/bin/kubbi .

pi: ## Build the durable agent runtime
	npm --prefix agent-service run build

web: ## Build the KubbiAI Web SPA into src/kubbiai/static/app
	npm --prefix web ci --ignore-scripts --no-audit --no-fund
	npm --prefix web run build

demo-stack: cli pi web ## Start the full local KubbiAI demo stack
	uv run python scripts/pi_demo_stack.py

images: ## Build all local Docker images (kubbiai, kubbiai-pi, kubbiai-code-runner, kubbiai-sandbox, kubbiai-workspace)
	docker build -t kubbiai:0.1.0 .
	docker build -f Dockerfile.pi --build-arg BASE_IMAGE=kubbiai:0.1.0 -t kubbiai-pi:0.1.0 .
	docker build -f Dockerfile.runner -t kubbiai-code-runner:0.1.0 .
	docker build -f Dockerfile.sandbox -t kubbiai-sandbox:0.1.0 .
	docker build -f Dockerfile.workspace -t kubbiai-workspace:0.1.0 .

k8s-up: ## Spin up a local Kubernetes cluster (k3d + Postgres 19 with pgvector + Dex OIDC + KubbiAI Helm charts)
	uv run python scripts/local_k8s.py up

k8s-status: ## Show pods, PVCs, Ingress, and login URLs for the local Kubernetes cluster
	uv run python scripts/local_k8s.py status

k8s-down: ## Delete the local k3d Kubernetes cluster
	uv run python scripts/local_k8s.py down
