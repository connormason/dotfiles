#
# Makefile for Connor's dotfiles
#
# Auto-generated via `run.py makefile`
#
.PHONY: help install dev shell status doctor clean bootstrap nas-provision nas-deploy ha-pull ha-push stow render markedit-push markedit-pull track-claude inventory-hosts inventory-status update-inventory vault-decrypt vault-encrypt install-uv install-hatch install-hooks prepare-hooks uninstall-hooks run-hooks pre test test-full test-unit test-integration test-cov test-analyze docs-audit lock lock-check lock-upgrade lock-sync prune-branches diagnose makefile config

BRIGHT_GREEN := \033[0;92m
BRIGHT_WHITE := \033[0;97m
YELLOW := \033[0;33m
NC := \033[0m

help: ## Show this help message
	@echo "$(BRIGHT_GREEN)Runner script for Connor's dotfiles$(NC)"
	@echo ""
	@echo "$(BRIGHT_WHITE)Setup & Environment:$(NC)"
	@echo "  $(YELLOW)install             $(NC) Install dependencies into active environment (or .venv if no active environment)"
	@echo "  $(YELLOW)dev                 $(NC) Create .venv, install dependencies + hooks, and enter environment in a subshell"
	@echo "  $(YELLOW)shell               $(NC) Enter .venv in a subshell"
	@echo "  $(YELLOW)status              $(NC) Show environment health status"
	@echo "  $(YELLOW)doctor              $(NC) Check tools, python/uv/venv, overlays, git version and hooks, links, rendered settings, and Brewfiles"
	@echo "  $(YELLOW)clean               $(NC) Remove all environments, build artifacts, caches, and temporary files"
	@echo ""
	@echo "$(BRIGHT_WHITE)Bootstrap & Deploy:$(NC)"
	@echo "  $(YELLOW)bootstrap           $(NC) Run the layered bootstrap stages (bootstrap/bootstrap.sh) on local machine"
	@echo "  $(YELLOW)nas-provision       $(NC) Provision the NAS with the Ansible playbook: system config, the stow engine, then services"
	@echo "  $(YELLOW)nas-deploy          $(NC) Sync services/ to the NAS and run deploy.sh there (the same script CI uses)"
	@echo "  $(YELLOW)ha-pull             $(NC) Pull the tracked Home Assistant YAML from the HAOS VM into services/homeassistant/config/"
	@echo "  $(YELLOW)ha-push             $(NC) Push services/homeassistant/config/ to the HAOS VM, validate it with 'ha core check', and roll back on failure"
	@echo ""
	@echo "$(BRIGHT_WHITE)Dotfiles:$(NC)"
	@echo "  $(YELLOW)stow                $(NC) Link stow packages from every layer into the home directory (stow.sh)"
	@echo "  $(YELLOW)render              $(NC) Render settings files from per-layer fragments (scripts/dotfiles/render.py)"
	@echo "  $(YELLOW)markedit-push       $(NC) Copy the tracked MarkEdit config from the repo into the app's container (scripts/dotfiles/markedit_sync.py)"
	@echo "  $(YELLOW)markedit-pull       $(NC) Copy in-app MarkEdit config edits from the app's container into the repo (scripts/dotfiles/markedit_sync.py)"
	@echo "  $(YELLOW)track-claude        $(NC) Ingest new ~/.claude agents, commands, skills, hooks, and rules into the repo"
	@echo ""
	@echo "$(BRIGHT_WHITE)Inventory:$(NC)"
	@echo "  $(YELLOW)inventory-hosts     $(NC) List available bootstrap targets from inventory"
	@echo "  $(YELLOW)inventory-status    $(NC) Display current status of inventory directory"
	@echo "  $(YELLOW)update-inventory    $(NC) Update inventory repo"
	@echo "  $(YELLOW)vault-decrypt       $(NC) Decrypt all inventory vault files for editing"
	@echo "  $(YELLOW)vault-encrypt       $(NC) Re-encrypt all inventory vault files after editing"
	@echo ""
	@echo "$(BRIGHT_WHITE)Tool Installation:$(NC)"
	@echo "  $(YELLOW)install-uv          $(NC) Install uv Python package installer tool"
	@echo "  $(YELLOW)install-hatch       $(NC) Install hatch Python project management tool"
	@echo ""
	@echo "$(BRIGHT_WHITE)Hooks:$(NC)"
	@echo "  $(YELLOW)install-hooks       $(NC) Install prek git hook shims"
	@echo "  $(YELLOW)prepare-hooks       $(NC) Prepare the environments of all prek hooks"
	@echo "  $(YELLOW)uninstall-hooks     $(NC) Uninstall prek git hook shims"
	@echo "  $(YELLOW)run-hooks           $(NC) Run prek hooks on modified or specified project files"
	@echo "  $(YELLOW)pre                 $(NC) Run prek (pre-commit) hooks on all project files"
	@echo ""
	@echo "$(BRIGHT_WHITE)Testing:$(NC)"
	@echo "  $(YELLOW)test                $(NC) Run the unit tests that are not marked slow (fast feedback)"
	@echo "  $(YELLOW)test-full           $(NC) Run the full test suite (unit + integration), as CI does"
	@echo "  $(YELLOW)test-unit           $(NC) Run all unit tests, including slow ones"
	@echo "  $(YELLOW)test-integration    $(NC) Run the integration tests"
	@echo "  $(YELLOW)test-cov            $(NC) Run the full test suite under coverage and report the result"
	@echo "  $(YELLOW)test-analyze        $(NC) Run the full test suite with coverage and timing analysis"
	@echo ""
	@echo "$(BRIGHT_WHITE)Static Analysis:$(NC)"
	@echo "  $(YELLOW)docs-audit          $(NC) Audit per-directory README documentation (missing, stale, structural, links, policy)"
	@echo ""
	@echo "$(BRIGHT_WHITE)Dependencies:$(NC)"
	@echo "  $(YELLOW)lock                $(NC) Update uv.lock from pyproject.toml"
	@echo "  $(YELLOW)lock-check          $(NC) Check that uv.lock is up to date with pyproject.toml"
	@echo "  $(YELLOW)lock-upgrade        $(NC) Upgrade locked dependency versions in uv.lock"
	@echo "  $(YELLOW)lock-sync           $(NC) Re-sync dependencies, exported requirements, and hook versions from the committed uv.lock"
	@echo ""
	@echo "$(BRIGHT_WHITE)Utilities:$(NC)"
	@echo "  $(YELLOW)prune-branches      $(NC) Delete local branches whose pull request has already merged (dry run unless --delete is given)"
	@echo "  $(YELLOW)diagnose            $(NC) Gather and output local Python environment information to help triage installation/configuration issues"
	@echo "  $(YELLOW)makefile            $(NC) Generate Makefile from project management script commands (run.py)"
	@echo "  $(YELLOW)config              $(NC) Open a tool's config file in $VISUAL / $EDITOR"
	@echo ""

# Setup & Environment
install: ## Install dependencies into active environment (or .venv if no active environment)
	@python3 run.py install

dev: ## Create .venv, install dependencies + hooks, and enter environment in a subshell
	@python3 run.py dev

shell: ## Enter .venv in a subshell
	@python3 run.py shell

status: ## Show environment health status
	@python3 run.py status

doctor: ## Check tools, python/uv/venv, overlays, git version and hooks, links, rendered settings, and Brewfiles
	@python3 run.py doctor

clean: ## Remove all environments, build artifacts, caches, and temporary files
	@python3 run.py clean

# Bootstrap & Deploy
bootstrap: ## Run the layered bootstrap stages (bootstrap/bootstrap.sh) on local machine
	@python3 run.py bootstrap

nas-provision: ## Provision the NAS with the Ansible playbook: system config, the stow engine, then services
	@python3 run.py nas-provision

nas-deploy: ## Sync services/ to the NAS and run deploy.sh there (the same script CI uses)
	@python3 run.py nas-deploy

ha-pull: ## Pull the tracked Home Assistant YAML from the HAOS VM into services/homeassistant/config/
	@python3 run.py ha-pull

ha-push: ## Push services/homeassistant/config/ to the HAOS VM, validate it with 'ha core check', and roll back on failure
	@python3 run.py ha-push

# Dotfiles
stow: ## Link stow packages from every layer into the home directory (stow.sh)
	@python3 run.py stow

render: ## Render settings files from per-layer fragments (scripts/dotfiles/render.py)
	@python3 run.py render

markedit-push: ## Copy the tracked MarkEdit config from the repo into the app's container (scripts/dotfiles/markedit_sync.py)
	@python3 run.py markedit-push

markedit-pull: ## Copy in-app MarkEdit config edits from the app's container into the repo (scripts/dotfiles/markedit_sync.py)
	@python3 run.py markedit-pull

track-claude: ## Ingest new ~/.claude agents, commands, skills, hooks, and rules into the repo
	@python3 run.py track-claude

# Inventory
inventory-hosts: ## List available bootstrap targets from inventory
	@python3 run.py inventory-hosts

inventory-status: ## Display current status of inventory directory
	@python3 run.py inventory-status

update-inventory: ## Update inventory repo
	@python3 run.py update-inventory

vault-decrypt: ## Decrypt all inventory vault files for editing
	@python3 run.py vault-decrypt

vault-encrypt: ## Re-encrypt all inventory vault files after editing
	@python3 run.py vault-encrypt

# Tool Installation
install-uv: ## Install uv Python package installer tool
	@python3 run.py install-uv

install-hatch: ## Install hatch Python project management tool
	@python3 run.py install-hatch

# Hooks
install-hooks: ## Install prek git hook shims
	@python3 run.py install-hooks

prepare-hooks: ## Prepare the environments of all prek hooks
	@python3 run.py prepare-hooks

uninstall-hooks: ## Uninstall prek git hook shims
	@python3 run.py uninstall-hooks

run-hooks: ## Run prek hooks on modified or specified project files
	@python3 run.py run-hooks

pre: ## Run prek (pre-commit) hooks on all project files
	@python3 run.py pre

# Testing
test: ## Run the unit tests that are not marked slow (fast feedback)
	@python3 run.py test

test-full: ## Run the full test suite (unit + integration), as CI does
	@python3 run.py test-full

test-unit: ## Run all unit tests, including slow ones
	@python3 run.py test-unit

test-integration: ## Run the integration tests
	@python3 run.py test-integration

test-cov: ## Run the full test suite under coverage and report the result
	@python3 run.py test-cov

test-analyze: ## Run the full test suite with coverage and timing analysis
	@python3 run.py test-analyze

# Static Analysis
docs-audit: ## Audit per-directory README documentation (missing, stale, structural, links, policy)
	@python3 run.py docs-audit

# Dependencies
lock: ## Update uv.lock from pyproject.toml
	@python3 run.py lock

lock-check: ## Check that uv.lock is up to date with pyproject.toml
	@python3 run.py lock-check

lock-upgrade: ## Upgrade locked dependency versions in uv.lock
	@python3 run.py lock-upgrade

lock-sync: ## Re-sync dependencies, exported requirements, and hook versions from the committed uv.lock
	@python3 run.py lock-sync

# Utilities
prune-branches: ## Delete local branches whose pull request has already merged (dry run unless --delete is given)
	@python3 run.py prune-branches

diagnose: ## Gather and output local Python environment information to help triage installation/configuration issues
	@python3 run.py diagnose

makefile: ## Generate Makefile from project management script commands (run.py)
	@python3 run.py makefile

config: ## Open a tool's config file in $VISUAL / $EDITOR
	@python3 run.py config
