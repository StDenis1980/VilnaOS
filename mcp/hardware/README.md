# vilna-mcp-hardware

MCP server (Apache-2.0) that tells Gloxi what hardware this computer has and
how its network adapters are doing. It only reads `/sys` and `/proc` (and asks how much space the disks have free) and uses no network. The programs it runs are `systemctl --failed` (for `hardware_services`) and `vilna-doctor --json` (for `hardware_doctor`), both with fixed arguments and no shell.

| Tool | What it shows |
|---|---|
| `hardware_report` | system, kernel, model, processor, memory, graphics, NPU, network adapters, each with its kernel driver |
| `hardware_network` | Wi-Fi or cable, connected or not, link speed to the router, Wi-Fi signal, driver |
| `hardware_health` | free space on the disks, free memory and swap, battery wear and charge, hours since the start, and `attention`: what is wrong (empty if nothing). Waiting updates are not looked at |
| `hardware_now` | what loads the computer right now: processor load measured over half a second, memory, the five programs that use the most processor and memory (grouped by short program name, never the command line, arguments or owner) and `attention` (the same as `hardware_health`, plus `cpu_busy`); a value that cannot be read is left out, never shown as 0. Graphics card and NPU load are not looked at |
| `hardware_services` | which services of the system and of the person's session have failed: unit names only, never journal messages; a scope that cannot be asked is listed as not checked |
| `hardware_doctor` | the report of `vilna-doctor`: failed services, error counts per service (never messages), space, memory; says so when `vilna-doctor` is not installed |

Program names from `hardware_now` go only to the local model when Gloxi asks. An outside agent paired through Sandro (the "Observer" profile, ADR 0038) can call the same tools, and a cloud agent then sees these names.

Never read or shown: serial numbers, MAC and IP addresses, names of networks,
the computer name, the user name. The speed of the internet is not measured
(that needs the network and the person's permission; a later step). On Vilna
drivers come with the kernel and the system updates, so the answer to "do I
need to update the drivers" is the system update, and the result says so.

Gloxi offers these tools only when `[tools] hardware` (or `GLOXI_HARDWARE`) is
on; it is off by default.

```
cd mcp/hardware && uv sync && uv run pytest
```
