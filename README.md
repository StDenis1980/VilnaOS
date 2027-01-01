<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/design/logo/Vilna_logo_dark-bg.svg">
    <img src="docs/design/logo/Vilna_logo_color.svg" alt="Vilna" width="180">
  </picture>
</p>

# Vilna

**English** · [Українська](README.uk.md) · [Español](README.es.md)

Vilna is a free Linux operating system for everyone in Europe, with a built-in AI assistant, **Gloxi**, and a security layer, **Sandro**, that every action of the assistant has to pass through.

*Free as in freedom.*

<p align="center">
  <img src="docs/images/gloxi-window.jpg" alt="The Gloxi window (development build): the assistant says at once that it is an AI and can be wrong." width="300">
</p>

> **Status: early development.** The Vilna image has not been released yet. The first preview, **Gloxi 0.2 preview** (a Flatpak for ordinary Linux desktops with GNOME), is planned for 13 December 2026. Until then you can build and run Gloxi from source: see [Getting started](docs/getting-started.md).

## What Vilna is

- **Base:** Aeon Desktop (GNOME) first, Kalpa (KDE) later. The system is immutable, updates are transactional and can be rolled back with btrfs snapshots. Fedora Atomic (bootc) is the fallback.
- **Gloxi** is the assistant. It runs as a system service, can work with files, apps and settings, keeps your calendar and helps organise your time. It never touches the system directly.
- **Sandro** is the security layer. Every action Gloxi wants to take goes through one permission gate, which checks the risk level, asks you when needed and writes a tamper-evident journal. It also includes a prompt-injection filter (Keros) and undo through journal and snapshots (Mitos). Specification: [`sandro/docs/permissions.md`](sandro/docs/permissions.md).
- **Privacy gateway.** Before anything goes to a cloud model, personal data (email addresses, phone numbers, IBANs, document numbers, keys and passwords) is replaced on your device with placeholders like `[EMAIL_1]`, and the real values are put back into the answer.
- **Tools** are MCP servers: files, apps, settings, CalDAV calendar, IMAP mail.
- **Models.** A router sends private and simple requests to a small local model, and complex ones to the cloud only if you turn the cloud on and give your own key. The default local model is Qwen3 4B ([ADR 0008](docs/adr/0008-default-local-model.md)); any OpenAI-compatible server can replace it.
- **Minimum hardware:** Intel Core 8th gen or AMD Ryzen 2000, 8 GB RAM. 16 GB is recommended for comfortable work with the local model.

## Try Gloxi 0.2 preview

Gloxi currently runs as a development build on Aeon Desktop, Fedora, Ubuntu or any other Linux with Python 3.11 or newer. In short:

```sh
llama-server -hf Qwen/Qwen3-4B-GGUF:Q4_K_M --port 8080 -c 4096 --jinja \
  --chat-template-kwargs '{"enable_thinking":false}'

git clone https://github.com/StDenis1980/VilnaOS.git
cd VilnaOS/gloxi
uv sync
uv run gloxi
```

The full guide covers installing llama.cpp and uv, the GTK window, working with files through Sandro, an optional cloud model, and common problems: [docs/getting-started.md](docs/getting-started.md).

## Roadmap

| When | What |
| --- | --- |
| December 2026 | **Gloxi 0.2 preview**: a Flatpak anyone can install, with an English guide; local model, privacy gateway, permission prompts, files with undo and GNOME settings |
| January to February 2027 | Gloxi 0.3: outside testers in several languages, open model benchmarks in 10 languages |
| until May 2027 | First Vilna image on Aeon Desktop, Gloxi as a system service, system Sandro in Rust |
| June to September 2027 | Gloxi 1.0 for any Linux with GNOME, voice |
| October to December 2027 | Open tests of local models in European languages (10 languages today, and 15 soon), checked by native speakers |
| by January 2028 | Vilna alpha |
| January to May 2028 | Privacy gateway as a standalone library; Gloxi that keeps working without any of our servers |
| 2028 | Public beta |

Dates are a plan, not a promise. Details: [`docs/roadmap.md`](docs/roadmap.md) (in Ukrainian).

## Repository layout

This is a monorepo: each component lives in its own top-level folder with its own `README.md`.

| Folder | Contents |
| --- | --- |
| [`gloxi/`](gloxi/) | The Gloxi assistant: terminal chat, GTK window, model router, files tool client |
| [`sandro/`](sandro/) | Security layer: permission gate, Keros, Mitos. Sandro-lite (Python) for Gloxi 0.2 |
| [`privacy-gateway/`](privacy-gateway/) | Privacy gateway library: reversible on-device masking (Apache-2.0) |
| [`mcp/`](mcp/) | MCP tool servers, starting with files (Apache-2.0) |
| [`sdk/`](sdk/) | SDK for third-party developers (Apache-2.0) |
| [`image/`](image/) | The Vilna system image on Aeon Desktop / Kalpa |
| [`shell-extension/`](shell-extension/) | GNOME Shell extension: Latin keyboard layout in password fields, Gloxi above other windows, Gloxi as a side panel of the Shell |
| [`backup/`](backup/) | Encrypted backups of Vilna data (restic, keys in Sandro); prototype `vilna-backup` |
| [`obs/`](obs/) | Vilna project and RPM packages in the Open Build Service |
| [`docs/`](docs/) | Roadmap, [architecture decisions](docs/adr/), [benchmarks](docs/benchmarks.md), [design brief](docs/design/brief.md) |

Most project documents are in Ukrainian for now. The entry points, this README and the getting-started guide, are in English, Ukrainian and Spanish.

## Contributing

The project is not accepting outside code contributions yet: a contributor licence agreement (CLA) has to be in place first. Bug reports and ideas are welcome as issues.

How to build, run the tests and prepare a change: [CONTRIBUTING.md](CONTRIBUTING.md).

## Licence

[GPL-3.0-or-later](LICENSE) by default: the OS, Gloxi and Sandro. Shared components meant to be used outside Vilna (privacy gateway, MCP servers, SDK) are Apache-2.0, each with its own `LICENSE` file. Details: [`LICENSING.md`](LICENSING.md).
