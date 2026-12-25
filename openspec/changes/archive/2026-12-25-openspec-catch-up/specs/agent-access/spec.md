## MODIFIED Requirements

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
