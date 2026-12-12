# vilna-mcp-hardware

MCP server (Apache-2.0) that tells Gloxi what hardware this computer has and
how its network adapters are doing. It only reads `/sys` and `/proc` (and asks how much space the disks have free) and uses no network. The one program it runs is `systemctl --failed` (fixed arguments, no shell), for `hardware_services`.

| Tool | What it shows |
|---|---|
| `hardware_report` | system, kernel, model, processor, memory, graphics, NPU, network adapters, each with its kernel driver |
| `hardware_network` | Wi-Fi or cable, connected or not, link speed to the router, Wi-Fi signal, driver |
| `hardware_health` | free space on the disks, free memory and swap, battery wear and charge, hours since the start, and `attention`: what is wrong (empty if nothing). Waiting updates are not looked at |
| `hardware_services` | which services of the system and of the person's session have failed: unit names only, never journal messages; a scope that cannot be asked is listed as not checked |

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
