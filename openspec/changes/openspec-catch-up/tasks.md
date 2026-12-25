## 1. Specs and tests

- [ ] 1.1 Add the busy-port scenario to `agent-access`
- [ ] 1.2 State that a read-back is never refused by the read limit, with a test that a write at the 30th read is still read back and `applied`
- [ ] 1.3 Rename `test_revert_skips_the_write_cap_and_envelope` to `test_revert_skips_the_envelope` and make it revert to a setpoint outside the envelope
- [ ] 1.4 Add the OpenSpec check requirement to `image-release`
- [ ] 1.5 Add the Grafana query requirement to `telemetry-contract`
- [ ] 1.6 Check the docs: `docs/agent-access.md`, `docs/configuration.md` and `docs/operations.md` already describe the read limit and `mcp_failed`; change them only if they disagree
