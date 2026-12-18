#
# Makefile for Connor's dotfiles
#
# Auto-generated via `run.py makefile`
#
.PHONY: help install dev shell status doctor clean bootstrap nas-provision nas-deploy nas-outdated ha-pull ha-push stow render markedit-push markedit-pull track-claude inventory-hosts inventory-status update-inventory vault-decrypt vault-encrypt install-uv install-hatch install-hooks prepare-hooks uninstall-hooks run-hooks pre test test-full test-unit test-integration test-cov test-analyze docs-audit lock lock-check lock-upgrade lock-sync prune-branches diagnose makefile config

BRIGHT_CYAN := \033[0;96m
BRIGHT_GREEN := \033[0;92m
BRIGHT_WHITE := \033[0;97m
BOLD := \033[1m
DIM := \033[2m
DIM_BRIGHT_WHITE := \033[2;97m
NC := \033[0m

help: ## Show this help message
	@echo ""
	@echo "  $(BOLD)$(BRIGHT_GREEN)╭──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────╮$(NC)"
	@echo "  $(BRIGHT_GREEN)│$(NC)                                                                                                                                          $(BRIGHT_GREEN)│$(NC)"
	@echo "  $(BRIGHT_GREEN)│$(NC)  🏠  $(BOLD)$(BRIGHT_GREEN)dotfiles Makefile$(NC)                                                                                                                   $(BRIGHT_GREEN)│$(NC)"
	@echo "  $(BRIGHT_GREEN)│$(NC)$(DIM)      Runner script for Connor's dotfiles$(NC)                                                                                                 $(BRIGHT_GREEN)│$(NC)"
	@echo "  $(BRIGHT_GREEN)│$(NC)                                                                                                                                          $(BRIGHT_GREEN)│$(NC)"
	@echo "  $(BOLD)$(BRIGHT_GREEN)╰──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────╯$(NC)"
	@echo ""
	@echo "  $(BRIGHT_CYAN)💾 Setup & Environment$(NC)"
	@echo "  $(DIM)────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────$(NC)"
	@echo "    $(BRIGHT_WHITE)install             $(NC) $(DIM_BRIGHT_WHITE)Install dependencies into active environment (or .venv if no active environment)$(NC)"
	@echo "    $(BRIGHT_WHITE)dev                 $(NC) $(DIM_BRIGHT_WHITE)Create .venv, install dependencies + hooks, and enter environment in a subshell$(NC)"
	@echo "    $(BRIGHT_WHITE)shell               $(NC) $(DIM_BRIGHT_WHITE)Enter .venv in a subshell$(NC)"
	@echo "    $(BRIGHT_WHITE)status              $(NC) $(DIM_BRIGHT_WHITE)Show environment health status$(NC)"
	@echo "    $(BRIGHT_WHITE)doctor              $(NC) $(DIM_BRIGHT_WHITE)Check tools, python/uv/venv, overlays, git version and hooks, links, rendered settings, and Brewfiles$(NC)"
	@echo "    $(BRIGHT_WHITE)clean               $(NC) $(DIM_BRIGHT_WHITE)Remove all environments, build artifacts, caches, and temporary files$(NC)"
	@echo ""
	@echo "  $(BRIGHT_CYAN)📦 Bootstrap & Deploy$(NC)"
	@echo "  $(DIM)────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────$(NC)"
	@echo "    $(BRIGHT_WHITE)bootstrap           $(NC) $(DIM_BRIGHT_WHITE)Run the layered bootstrap stages (bootstrap/bootstrap.sh) on local machine$(NC)"
	@echo "    $(BRIGHT_WHITE)nas-provision       $(NC) $(DIM_BRIGHT_WHITE)Provision the NAS with the Ansible playbook: system config, the stow engine, then services$(NC)"
	@echo "    $(BRIGHT_WHITE)nas-deploy          $(NC) $(DIM_BRIGHT_WHITE)Sync services/ to the NAS and run deploy.sh there (the same script CI uses)$(NC)"
	@echo "    $(BRIGHT_WHITE)nas-outdated        $(NC) $(DIM_BRIGHT_WHITE)Report which pinned service images have a newer release or a rebuilt tag (reads services/, needs no NAS access)$(NC)"
	@echo "    $(BRIGHT_WHITE)ha-pull             $(NC) $(DIM_BRIGHT_WHITE)Pull the tracked Home Assistant YAML from the HAOS VM into services/homeassistant/config/$(NC)"
	@echo "    $(BRIGHT_WHITE)ha-push             $(NC) $(DIM_BRIGHT_WHITE)Push services/homeassistant/config/ to the HAOS VM, validate it with 'ha core check', and roll back on failure$(NC)"
	@echo ""
	@echo "  $(BRIGHT_CYAN)🔗 Dotfiles$(NC)"
	@echo "  $(DIM)────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────$(NC)"
	@echo "    $(BRIGHT_WHITE)stow                $(NC) $(DIM_BRIGHT_WHITE)Link stow packages from every layer into the home directory (stow.sh)$(NC)"
	@echo "    $(BRIGHT_WHITE)render              $(NC) $(DIM_BRIGHT_WHITE)Render settings files from per-layer fragments (scripts/dotfiles/render.py)$(NC)"
	@echo "    $(BRIGHT_WHITE)markedit-push       $(NC) $(DIM_BRIGHT_WHITE)Copy the tracked MarkEdit config from the repo into the app's container (scripts/dotfiles/markedit_sync.py)$(NC)"
	@echo "    $(BRIGHT_WHITE)markedit-pull       $(NC) $(DIM_BRIGHT_WHITE)Copy in-app MarkEdit config edits from the app's container into the repo (scripts/dotfiles/markedit_sync.py)$(NC)"
	@echo "    $(BRIGHT_WHITE)track-claude        $(NC) $(DIM_BRIGHT_WHITE)Ingest new ~/.claude agents, commands, skills, hooks, and rules into the repo$(NC)"
	@echo ""
	@echo "  $(BRIGHT_CYAN)🔐 Inventory$(NC)"
	@echo "  $(DIM)────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────$(NC)"
	@echo "    $(BRIGHT_WHITE)inventory-hosts     $(NC) $(DIM_BRIGHT_WHITE)List available bootstrap targets from inventory$(NC)"
	@echo "    $(BRIGHT_WHITE)inventory-status    $(NC) $(DIM_BRIGHT_WHITE)Display current status of inventory directory$(NC)"
	@echo "    $(BRIGHT_WHITE)update-inventory    $(NC) $(DIM_BRIGHT_WHITE)Update inventory repo$(NC)"
	@echo "    $(BRIGHT_WHITE)vault-decrypt       $(NC) $(DIM_BRIGHT_WHITE)Decrypt all inventory vault files for editing$(NC)"
	@echo "    $(BRIGHT_WHITE)vault-encrypt       $(NC) $(DIM_BRIGHT_WHITE)Re-encrypt all inventory vault files after editing$(NC)"
	@echo ""
	@echo "  $(BRIGHT_CYAN)💿 Tool Installation$(NC)"
	@echo "  $(DIM)────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────$(NC)"
	@echo "    $(BRIGHT_WHITE)install-uv          $(NC) $(DIM_BRIGHT_WHITE)Install uv Python package installer tool$(NC)"
	@echo "    $(BRIGHT_WHITE)install-hatch       $(NC) $(DIM_BRIGHT_WHITE)Install hatch Python project management tool$(NC)"
	@echo ""
	@echo "  $(BRIGHT_CYAN)🕝 Hooks$(NC)"
	@echo "  $(DIM)────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────$(NC)"
	@echo "    $(BRIGHT_WHITE)install-hooks       $(NC) $(DIM_BRIGHT_WHITE)Install prek git hook shims$(NC)"
	@echo "    $(BRIGHT_WHITE)prepare-hooks       $(NC) $(DIM_BRIGHT_WHITE)Prepare the environments of all prek hooks$(NC)"
	@echo "    $(BRIGHT_WHITE)uninstall-hooks     $(NC) $(DIM_BRIGHT_WHITE)Uninstall prek git hook shims$(NC)"
	@echo "    $(BRIGHT_WHITE)run-hooks           $(NC) $(DIM_BRIGHT_WHITE)Run prek hooks on modified or specified project files$(NC)"
	@echo "    $(BRIGHT_WHITE)pre                 $(NC) $(DIM_BRIGHT_WHITE)Run prek (pre-commit) hooks on all project files$(NC)"
	@echo ""
	@echo "  $(BRIGHT_CYAN)🖥  Testing$(NC)"
	@echo "  $(DIM)────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────$(NC)"
	@echo "    $(BRIGHT_WHITE)test                $(NC) $(DIM_BRIGHT_WHITE)Run the unit tests that are not marked slow (fast feedback)$(NC)"
	@echo "    $(BRIGHT_WHITE)test-full           $(NC) $(DIM_BRIGHT_WHITE)Run the full test suite (unit + integration), as CI does$(NC)"
	@echo "    $(BRIGHT_WHITE)test-unit           $(NC) $(DIM_BRIGHT_WHITE)Run all unit tests, including slow ones$(NC)"
	@echo "    $(BRIGHT_WHITE)test-integration    $(NC) $(DIM_BRIGHT_WHITE)Run the integration tests$(NC)"
	@echo "    $(BRIGHT_WHITE)test-cov            $(NC) $(DIM_BRIGHT_WHITE)Run the full test suite under coverage and report the result$(NC)"
	@echo "    $(BRIGHT_WHITE)test-analyze        $(NC) $(DIM_BRIGHT_WHITE)Run the full test suite with coverage and timing analysis$(NC)"
	@echo ""
	@echo "  $(BRIGHT_CYAN)🔎 Static Analysis$(NC)"
	@echo "  $(DIM)────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────$(NC)"
	@echo "    $(BRIGHT_WHITE)docs-audit          $(NC) $(DIM_BRIGHT_WHITE)Audit per-directory README documentation (missing, stale, structural, links, policy)$(NC)"
	@echo ""
	@echo "  $(BRIGHT_CYAN)🔒 Dependencies$(NC)"
	@echo "  $(DIM)────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────$(NC)"
	@echo "    $(BRIGHT_WHITE)lock                $(NC) $(DIM_BRIGHT_WHITE)Update uv.lock from pyproject.toml$(NC)"
	@echo "    $(BRIGHT_WHITE)lock-check          $(NC) $(DIM_BRIGHT_WHITE)Check that uv.lock is up to date with pyproject.toml$(NC)"
	@echo "    $(BRIGHT_WHITE)lock-upgrade        $(NC) $(DIM_BRIGHT_WHITE)Upgrade locked dependency versions in uv.lock$(NC)"
	@echo "    $(BRIGHT_WHITE)lock-sync           $(NC) $(DIM_BRIGHT_WHITE)Re-sync dependencies, exported requirements, and hook versions from the committed uv.lock$(NC)"
	@echo ""
	@echo "  $(BRIGHT_CYAN)🔧 Utilities$(NC)"
	@echo "  $(DIM)────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────$(NC)"
	@echo "    $(BRIGHT_WHITE)prune-branches      $(NC) $(DIM_BRIGHT_WHITE)Delete local branches whose pull request has already merged (dry run unless --delete is given)$(NC)"
	@echo "    $(BRIGHT_WHITE)diagnose            $(NC) $(DIM_BRIGHT_WHITE)Gather and output local Python environment information to help triage installation/configuration issues$(NC)"
	@echo "    $(BRIGHT_WHITE)makefile            $(NC) $(DIM_BRIGHT_WHITE)Generate Makefile from project management script commands (run.py)$(NC)"
	@echo "    $(BRIGHT_WHITE)config              $(NC) $(DIM_BRIGHT_WHITE)Open a tool's config file in \$$VISUAL / \$$EDITOR$(NC)"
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

nas-outdated: ## Report which pinned service images have a newer release or a rebuilt tag (reads services/, needs no NAS access)
	@python3 run.py nas-outdated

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
