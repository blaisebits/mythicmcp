# Changelog

All notable changes to this project will be documented in this file.

## [0.2.0] - Unreleased

Breaking redesign of the MCP surface.

### Added

- Progressive live discovery for callbacks, payload types, C2 profiles, and consuming services
- Capability descriptions with normalized schemas, parameter groups, and dynamic value resolution
- Semantic task, payload-build, C2, file, service, and observation executors
- `mythic_observe` normalizes recognized CustomBrowser, file-browser, and process-list responses losslessly, pages structured results, and exposes response-specific continuation cursors for large plain-text output
- API-token validation and explicit current-operation boundary checks
- `mythic-operations` agent skill and read-only live v0.2 probe

### Changed

- Replaced the generated tool catalog with exactly ten stable MCP tools
- Required a Mythic user API token; username/password login is no longer supported
- Updated release and Docker smoke checks for the static surface

### Removed

- Python/YAML plugin loading, bundled agent plugins, hot-loading, and preload environment variables
- Plugin-only `makefun` and runtime PyYAML dependencies

## [0.1.0] - 2026-05-27

Initial public release.

### Added

- Core Mythic MCP tools for:
  - connection and operation context
  - callbacks, tasks, and task output
  - file upload/download workflows
  - payload creation, validation, and download
  - C2 profile discovery and saved C2 instances
- Generic callback-command workflow:
  - `core_list_callback_commands`
  - `core_get_callback_command`
  - `core_execute_callback_command`
- Bundled typed agent toolsets for Apollo, Poseidon, and Arachne
- YAML-driven plugin system for defining additional agent tools
- Docker Codex harness and integration helpers for fresh-session MCP testing

### Notes

- `callback_id` is the canonical callback identifier for follow-on work.
- `display_id` is returned for Mythic UI/operator correlation.
