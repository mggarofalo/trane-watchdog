# Agent access: schedule editing

[Home](../README.md) · [Configuration](configuration.md) · [Operations](operations.md)

The watchdog can serve your zone schedules to your own Claude Code agents
over MCP. You tell an agent what you want ("cool the basement to 80 while
I'm away on weekdays"). The agent reads the schedule, previews the change,
shows you the diff, and applies it. Agents act only on your instruction: the
tools say so, and nothing in the watchdog runs on a timer or on its own.

It is off by default. With no `TRANE_MCP_TOKEN`, nothing listens, and the
watchdog behaves exactly as a read-only monitor.

## What agents can do

| Tool | Does | Writes? |
|---|---|---|
| `get_schedule(zone)` | Returns the zone's week, its `version`, `hold`, whether it is writable, and its `limits` | No |
| `preview_schedule(zone, groups, base_version)` | Checks a proposed week. Returns `ready`, `unchanged`, `conflict`, `rejected` or `refused`, with every error, warnings and the diff | No |
| `apply_schedule(zone, groups, base_version, reason)` | Writes the week. Returns `applied`, `unchanged`, `conflict`, `rejected`, `refused`, `failed` or `unknown`, the diff and a `snapshot_id` | Yes |
| `revert_schedule(zone, snapshot_id?)` | Restores the schedule from before one of the watchdog's writes (the latest by default) | Yes |

**The schedule shape.** A week is a list of day groups. Each group has `days`
(`SUN`..`SAT`) and `periods`. Each period has a `name`, a `start` (`HH:MM`)
and whole-degree `heat` and `cool` setpoints. Identical days are merged into
one group. When an agent writes, every day must appear exactly once. Starts
fall on a 15-minute grid; a day has 1 to 4 periods, with names of up to 10
characters; cool must be at least 3 °F above heat.

**Nothing else.** The tools change only the weekly schedule: never a hold,
resume, mode or fan. If a zone is holding a temperature, the preview warns
that the new schedule takes effect only once the hold ends.

## Guard rails

| Guard | Default | What it does |
|---|---|---|
| Zone write list `TRANE_SCHEDULE_WRITE_ZONES` | empty: read-only | Agents may write only the zones named here; other zones give `refused` |
| Setpoint ranges `TRANE_SCHEDULE_HEAT_RANGE`, `TRANE_SCHEDULE_COOL_RANGE` | `60-74`, `72-85` | Every setpoint in the week must be inside these, else `rejected`. The thermostat's own limits narrow them further |
| Write cap | 6 writes in 24 hours | Counted from the audit file, so it survives restarts; reverts don't count |
| Read cap | 30 schedule reads an hour | Keeps a looping agent off Trane's servers |
| Kill switch | the file `data/writes-disabled` | While it exists, every write gives `refused`. No restart needed |
| Optimistic concurrency | | `apply_schedule` re-reads the schedule. If it changed since the agent's `get_schedule`, the result is `conflict` and nothing is written |
| Snapshot | 20 kept per zone | The old schedule is saved to `data/schedules/<zone>/` before every write |
| Read-back | | After Trane says "saved", the watchdog reads the schedule again. Anything but an exact match is `unknown`. No write is ever retried |
| Notice | | After every write, an ntfy message with the zone, reason, result, diff and snapshot id |
| Audit | | One line per apply or revert in `data/schedule-audit.jsonl` |
| Offline | | No writes while the latest reading of the house is stale or the thermostat is offline |

**No extra sign-ins.** Schedule requests reuse the poller's session, one at a
time, and never sign in. If Trane's session has expired, a tool returns
`refused`, and the next poll signs in through the usual guard.

## Set it up

1. **Make a token** of at least 32 random characters:
   `openssl rand -hex 32`. Treat it like a password: with writes on, it is
   write authority over your schedules.
2. **Edit `compose.yaml`** on the homelab:
   - uncomment `ports` and bind 8787 to the homelab's LAN address only;
   - set `TRANE_MCP_TOKEN`;
   - set `TRANE_MCP_ALLOWED_HOSTS` to the `host:port` your agents will use
     (for example `192.168.1.74:8787`);
   - to allow writes, set `TRANE_SCHEDULE_WRITE_ZONES` to the zones agents may
     write (for example `Basement,Living Room,Bedroom`) and `TRANE_NTFY_URL`
     to your ntfy topic URL.

   Then run `docker compose up -d` once. Remember that each restart is a
   sign-in.
3. **Add the server to Claude Code** on the Mac. Put the token in your shell
   environment (not in a file in git), then add this to `~/.claude.json` or a
   project's `.mcp.json`:

   ```json
   {
     "mcpServers": {
       "trane": {
         "type": "http",
         "url": "http://192.168.1.74:8787/mcp",
         "headers": { "Authorization": "Bearer ${TRANE_MCP_TOKEN}" }
       }
     }
   }
   ```

4. **Permissions.** Preview and apply are separate tools, so you can let
   `get_schedule` and `preview_schedule` run freely and keep a prompt for
   `apply_schedule` and `revert_schedule`. In `settings.json`:
   `"allow": ["mcp__trane__get_schedule", "mcp__trane__preview_schedule"]`.

The traffic is plain HTTP on your LAN. Don't publish port 8787 through a
reverse proxy or tunnel.

## Stop, undo, inspect

- **Stop all writes now:** `touch data/writes-disabled`. Delete the file to
  allow writes again.
- **Undo the last write:** ask an agent to `revert_schedule` the zone. If you
  have since changed the schedule in the phone app, the revert returns
  `conflict` rather than overwrite your edit.
- **See what happened:** `data/schedule-audit.jsonl`, the `schedule_write`
  log lines, and `trane_schedule_writes_total{result}` in Prometheus.

| Result | Meaning | What to do |
|---|---|---|
| `applied` | Written and read back identically | Nothing |
| `unchanged` | The schedule already matched; nothing was sent | Nothing |
| `conflict` | The schedule changed since the agent read it (or since the write being reverted) | Read it again and decide afresh |
| `rejected` | The week broke a rule; `errors` lists every problem | Fix the week |
| `refused` | Kill switch, zone not writable, cap reached, offline or stale, no session, or the snapshot couldn't be saved | Read `detail` |
| `failed` | Trane declined, or the read before the write failed | Check the phone app; try later |
| `unknown` | The write may or may not have landed (timeout, or the read-back differed) | Check the schedule in the app; don't just retry |

## Live checks

The owner ran `scripts/live_schedule_check.py` against the running watchdog
(v0.2.0, the Basement) from 2026-12-14 20:44 to 2026-12-15 00:48 UTC. The
script talks to the watchdog over MCP like an agent, pauses before every step,
reverts each write before the next and writes what it sees to a JSON results
file. Agents never run it: it writes the owner's thermostat. The OpenSpec
change `record-live-schedule-results` holds the full record.

**Verified:**

| Step | Check | Seen |
|---|---|---|
| 1 | +1 °F on a future period | `applied` in 9.6 s; on the thermostat after about 6 minutes |
| 2 | +1 °F on the current period | `applied`; the next poll, 40 s later, showed the new active setpoint |
| 3 | A Saturday-only change | The other days untouched |
| 4 | A write while the zone holds a temperature | The preview warned; `applied`; the hold was kept and the schedule saved |
| 6 | A 3-period day | `applied`; read back with 3 periods |
| 7 | An edit in the phone app between read and apply | `conflict`, nothing written |
| 8 | Revert, then the kill switch | Revert `applied`; then `refused`, with no restart |
| 9 | Notices and sign-ins | One ntfy notice per write or revert, none for `conflict` or `refused`; no sign-ins from the tools |

**Check the thermostat, not the app.** After a write, the iOS app kept
showing the old schedule while the thermostat already had the new one. Look at
the thermostat, or ask an agent to `get_schedule`.

**Not verified:**

- Step 10, a write while the thermostat is offline. The watchdog refuses a
  write when its latest reading is stale or offline; what Trane would do is
  unknown.
- Step 5 and the 07:10 start (`raw` mode): Trane's own answer to a 2 °F gap
  or an off-grid start. The watchdog rejects both itself, so it never sends
  them. `raw` mode runs inside the container and costs one sign-in; the
  script's docstring has the commands.
- Before the first write, the Basement's active heat setpoint was 67 while
  its schedule said 62 and no hold was reported. After a write and revert it
  followed the schedule. Not explained.

The first `get_schedule` after a deploy once timed out at 45 s and answered
in 3.2 s on the retry.

**Write list.** With the checks done, the owner's deployment has
`TRANE_SCHEDULE_WRITE_ZONES` set to `Basement,Living Room,Bedroom` since
2026-12-15.
