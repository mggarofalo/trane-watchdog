# agent-access Specification

## Purpose

Defines how the owner's agents reach the watchdog: the MCP server over
streamable HTTP, its bearer token and Host check, the four schedule tools and
their descriptions, and the rule that agents apply changes only on the
owner's instruction, after showing the preview diff.

## Requirements

### Requirement: MCP endpoint
When `TRANE_MCP_TOKEN` is set, the watchdog SHALL serve the Model Context Protocol over streamable HTTP. The server SHALL be stateless, give JSON responses, and listen at path `/mcp` on `0.0.0.0:8787`, in the same process as the poller and sharing its Trane Home session. When `TRANE_MCP_TOKEN` is unset, nothing SHALL listen. When the server can't start or stops with an error, the watchdog SHALL log `mcp_failed` and keep polling.

#### Scenario: No token
- **WHEN** the watchdog starts without `TRANE_MCP_TOKEN`
- **THEN** no port is opened and polling works as before

#### Scenario: Tools listed
- **WHEN** an agent lists the tools with a valid token
- **THEN** it sees exactly `get_schedule`, `preview_schedule`, `apply_schedule` and `revert_schedule`

#### Scenario: Port 8787 in use
- **WHEN** `TRANE_MCP_TOKEN` is set and another process already listens on port 8787
- **THEN** the watchdog logs `mcp_failed`, keeps running and polling, and exits with code 0 on SIGTERM

### Requirement: Bearer authentication
Every HTTP request SHALL carry `Authorization: Bearer <TRANE_MCP_TOKEN>`. The token SHALL be compared in constant time. A missing or wrong token SHALL get HTTP 401 before any tool runs. The token SHALL NOT be logged.

#### Scenario: Wrong token
- **WHEN** a request carries `Authorization: Bearer wrong`
- **THEN** the response is HTTP 401 and no tool runs

### Requirement: Host check
The server SHALL accept only requests whose `Host` header is listed in `TRANE_MCP_ALLOWED_HOSTS`, and SHALL answer any other with HTTP 421.

#### Scenario: Unknown host name
- **WHEN** `TRANE_MCP_ALLOWED_HOSTS` is `192.168.1.74:8787` and a request arrives with `Host: evil.example`
- **THEN** the response is HTTP 421

### Requirement: Apply only on the owner's instruction
The tool descriptions and the server instructions SHALL tell agents:
- to call `apply_schedule` or `revert_schedule` only for a change the user asked for;
- to call `preview_schedule` first;
- to show the user the preview's diff before applying.

`preview_schedule` and `apply_schedule` SHALL be separate tools, so a client's permission rules can allow one without the other. Only `get_schedule` and `preview_schedule` SHALL be annotated read-only.

#### Scenario: Descriptions
- **WHEN** an agent lists the tools
- **THEN** the description of `apply_schedule` says to apply only a change the user asked for, after showing them the preview diff

### Requirement: Tool surface
The tools SHALL be `get_schedule(zone)`, returning the schedule shape; `preview_schedule(zone, groups, base_version)`, returning `result` (`ready`, `unchanged`, `conflict`, `rejected`, `refused`), `errors`, `warnings` and `diff` without writing; `apply_schedule(zone, groups, base_version, reason)` and `revert_schedule(zone, snapshot_id?)`, returning `result`, `diff`, `snapshot_id`, `version`, `errors` and `warnings`. An unknown zone SHALL be an error listing the known zones.

#### Scenario: Unknown zone
- **WHEN** an agent calls `get_schedule` with zone `Attic`
- **THEN** the call fails with an error naming `Living Room`, `Bedroom` and `Basement`
