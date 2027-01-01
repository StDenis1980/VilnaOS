<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Connect an AI agent to Vilna (Vilna Agent Access)

**English** · [Українська](connect.uk.md) · [Español](connect.es.md)

Vilna Agent Access lets an AI agent you already use (Claude Desktop, Cursor, Goose, Codex or another MCP client) read parts of this computer through Sandro, the permission layer of Vilna. The agent starts a small program, `vilna-agent-bridge`, as a local MCP server; the bridge asks Sandro, and Sandro decides. The design is in [ADR 0038](../adr/0038-agent-access.md); the protocol in [protocol.md](../../sandro/docs/protocol.md).

What you get in the first release, and nothing more:

- **Observer profile only:** reading files in the folders you allowed, hardware, settings, calendar, weather and the list of installed programs. No changes, no mail, no passwords.
- **Consent only in Sandro's window**, never in the agent's own chat or dialog.
- **Off by default.** Nothing reaches Sandro until you turn it on.

## 1. Before you start

You need the path of `vilna-agent-bridge`. It is in the package of the same name. Check that the program is there:

```sh
command -v vilna-agent-bridge
```

If it prints nothing, install the package and restart the computer:

```sh
sudo transactional-update pkg install vilna-agent-bridge
```

Below, `/path/to/vilna-agent-bridge` stands for that path. The configuration has no token, key or password: Sandro, not the agent, works out which program is asking.

## 2. Turn on agent access in Sandro

Agent access has one main switch, kept by Sandro. Turning it on asks you in Sandro's own window; turning it off works at once. The switch belongs to the "Agents" section of Sandro's Permissions window, which is still being built; until it is there, the switch is only reachable through Sandro's protocol (`sandro.agents.enable`). While the switch is off, every agent gets the answer "agent access is off".

## 3. Add the configuration to your agent

Print the snippet for your client and put it where the tool says (on its second output, stderr):

```sh
python3 tools/agent_client_config.py claude-desktop --bridge /path/to/vilna-agent-bridge
python3 tools/agent_client_config.py cursor --bridge /path/to/vilna-agent-bridge
python3 tools/agent_client_config.py goose --bridge /path/to/vilna-agent-bridge
python3 tools/agent_client_config.py codex --bridge /path/to/vilna-agent-bridge
python3 tools/agent_client_config.py universal --bridge /path/to/vilna-agent-bridge
```

The formats come from each client's public documentation; the tool shows the link and the date it was read. That the clients really run the bridge on Vilna is not confirmed yet. Restart the agent after you change its configuration.

## 4. Pairing

The first time an agent connects, Sandro shows its own window: the program asks for access to the system, the profile is Observer, and Sandro asks whether the program works with a cloud model. The name in the window is the one Sandro found itself, not the one the agent gives. If you do not know, keep the default "cloud". If you say no or do not answer, the agent gets nothing.

## 5. What you see in the permission window

When the agent wants to read something, Sandro asks in its window. The question starts with the agent's name, as Sandro knows it, and shows the agent's reason as the agent's own words. You answer there: deny, once, or a longer permission for reading where Sandro offers it. Changes, sending mail, passwords, Sandro's own settings, the journal, system rollback, clicking in other windows and VPN are never offered to outside agents.

## 6. Check from a terminal

```sh
python3 tools/agent_client_config.py check --bridge /path/to/vilna-agent-bridge
```

It prints two commands: the first shows the bridge version, the second asks the bridge for its list of tools. Sandro sees the second as a new program (your terminal) and asks about pairing: **answer No**. Your terminal is not an agent, and pairing it would let anything started from a terminal like it in. "Agent access is off" or "not paired" still shows that the bridge reaches Sandro.

## 7. Turn it off

Turning the main switch off, or revoking one agent, takes effect on the agent's next message. Sandro keeps a journal of what each agent asked for and got.

## What Vilna does not promise

Sandro shows the agent only what you allowed and keeps a journal. What the agent does next with that data is up to the agent and its owner; for cloud agents, masking of personal data comes after the alpha. Not "your data is safe".
