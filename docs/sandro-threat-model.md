# Sandro threat model
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

State: **public draft, December 2026.** This page tells you what Sandro, the security layer of Vilna, protects you from and what it does not. It is written for testers, reviewers and anyone deciding whether to trust it. It describes code that is in the repository today; where something is planned or untested we say so. A Ukrainian version is in [`sandro-threat-model.uk.md`](sandro-threat-model.uk.md).

Short version: Sandro makes the Gloxi assistant, and other AI agents you connect, act only with your knowledge and consent, and lets you see and undo what they did. It does **not** make your computer safe against everything, and it does not control what a cloud AI does with data after you let it through.

## 1. What Sandro is

Every action the Gloxi assistant wants to take (read a file, change a setting, add a calendar event, install a program) is a request to Sandro. Gloxi has no other way to touch your system. Sandro then:

1. checks the request against a manifest that lists what each tool may do (unknown means refused);
2. looks at the content the model has read for signs of a hidden instruction (prompt injection);
3. gives the action a risk level from R0 (harmless) to R4 (cannot be undone, or speaks for you to the outside world);
4. asks you in its own window when the level requires it;
5. writes the action to an append-only journal and, where possible, keeps what is needed to undo it;
6. runs the tool in a restricted process and checks the answer on the way back.

The same path is used for third-party agents you connect through "Vilna for agents" (a local MCP bridge, off by default). They get stricter rules than Gloxi: see section 4.

Two forms exist, and they are not equally strong:

- **System Sandro** (`sandrod`, written in Rust, runs as its own system user on Vilna). This is the form the protection claims below refer to.
- **Sandro-lite** (Python, runs as you, used in early builds and for development). It uses the same rules but **gives no isolation guarantees**: it runs under the same user as Gloxi.

## 2. What we protect, and from whom

We protect your files, mail, calendar, settings, installed programs, network settings and the journal of what was done. The threats we design for:

- **Text that tries to steer the assistant.** A letter, web page or file contains instructions meant for the model.
- **The model itself getting it wrong**, with no attacker at all.
- **A compromised or buggy Gloxi process, or a tool server.**
- **A third-party agent** that asks for more than you meant to give.
- **Personal data leaving the device** towards a cloud model.
- **Someone hiding what was done.**

## 3. What Sandro protects against

| Threat | What Sandro does | Limit |
| --- | --- | --- |
| A letter, page or file tells the model to do something harmful | Anything that came from outside is marked untrusted. In an untrusted session every change is one risk level higher, so you are asked. A filter looks for typical injection patterns and, if it finds any, raises the risk further | The filter is a hint, not the barrier (see section 5). The barrier is that risky actions need your confirmation, whether or not the filter noticed |
| The model decides to do something you did not ask for | The risk level comes from Sandro's manifest, never from what the model says. The confirmation window is drawn by Sandro, not by Gloxi, and shows what will really happen | If you click "yes" without reading, Sandro cannot help |
| Gloxi is compromised | Gloxi runs as a separate system user and cannot ask polkit, systemd, NetworkManager, Flatpak or PackageKit for anything directly. Its tools run in restricted systemd units | A bug in the kernel or in Sandro itself is outside this protection |
| A tool server is faulty or malicious | Each tool runs in its own sandbox, and a tool without a manifest gets the strictest levels. A tool that changes its description after an update is treated as new and you are asked again. Tool answers are checked like any outside text | We trust the tools that ship with Vilna, and the Vilna catalogue of third-party tools |
| Fake approval (a program or voice "clicks yes") | The confirmation button counts only real mouse or keyboard input, not synthetic input through accessibility interfaces. Secrets do not appear on the accessibility bus. No answer means refusal | See known limits in section 6 |
| Gloxi acts through one person's account for another | Permissions and the journal are separate for each person on the computer; the same user id cannot be both a person and an assistant | |
| Files lost by a mistaken change | The files tool keeps a copy before changing a file; for other changes Sandro keeps the previous value or takes a btrfs snapshot. Undo is available for 30 days | Letters sent, payments, published posts cannot be recalled. These are R4 for exactly that reason |
| Personal data goes to a cloud model | Names, addresses, phone numbers, e-mail, IBAN, card numbers and similar are replaced on the device with placeholders before sending, and put back locally in the answer. Special categories under GDPR article 9 are held back until you agree. You can forbid the cloud entirely | This is pseudonymisation, **not anonymisation**. A clever reader may still work out who is meant from context. We do not call it "anonymous" |
| Someone hides what was done | The journal is append-only and hash-chained, readable by you, writable only by Sandro. `sandro journal verify` checks the chain | Anyone with root on your computer can still replace the whole chain |
| The assistant changes Sandro itself | Switching off Sandro, editing its journal, reading stored passwords and turning off snapshots are forbidden outright, even with confirmation | |
| A device is lost or stolen | This is not Sandro itself. The installer offers disk encryption (LUKS2 with the key in the TPM), so a disk cannot be read without the key. From another of your devices you can block it from your backups (`vilna-backup devices block`, after a theft `vilna-backup protect`) | Without a PIN the TPM unlocks the disk at power-on, and then only your login password protects the data. An unencrypted disk can be read. Blocking does not erase files on the device; remote wipe ([ADR 0014](adr/0014-remote-wipe.md)) is planned, not built |
| A tampered package, model or update (supply chain) | Vilna packages are built from this repository in OBS. CI checks the list of components (SBOM), and a Gloxi release publishes it with its files ([`sbom.md`](sbom.md)). A downloaded language model is checked against a pinned size and SHA-256 | We trust openSUSE, OBS and the model authors. An SBOM shows what is inside, not that it is safe. Planned, not ready: an SBOM with image releases, signed downloads (#615), a nightly update-and-rollback check in front of the stable update channel (#611) |

## 4. Third-party agents

When you turn on "Vilna for agents" and pair an agent such as a desktop chat assistant or a code editor agent:

- It is off until you switch it on, and each agent needs its own permission, asked in a Sandro window that shows the name Sandro itself determined.
- The connection is local only: no network port.
- All its sessions count as untrusted, so every change asks you. The first release offers a read-only profile.
- Never allowed, even with confirmation: sending mail, passwords and the login keyring, changing Sandro, switching off the journal, rolling back the system, clicking in other programs' windows, VPN and kill switch.
- Each agent has its own permissions and journal. Revoking one does not touch the others.
- Answers it receives can be masked the same way as for Gloxi when you mark it as a cloud agent.

**Honest limit:** Sandro controls what the agent *gets from your system* and keeps a journal. What the agent and its vendor do with that afterwards is outside our control. An agent that runs a cloud model has, by definition, seen what you let it see.

## 5. What Sandro does not protect against

We say this plainly, because "protects against everything" is never true.

- **A compromised computer.** Physical access to an unlocked machine, a malicious administrator, malware that already runs as root, a compromised kernel or firmware. The security of Sandro assumes the base system is not already lost.
- **Your own approval.** If you confirm an action, it happens. The window tries to show the point clearly (what, where, whether it can be undone), but it cannot stop a person who confirms everything.
- **Perfect detection of prompt injection.** No filter does this. In our test on a small set of fresh texts (a few dozen attacks in several languages, December 2026) the rules alone caught about a third of the attacks; the local model together with the rules caught all of them but also raised a false alarm on roughly one clean text in four, mostly articles that quote attacks and code. That is why detection only ever *raises* the risk level and never lowers it, and why the real barrier is confirmation. Numbers from a small set are rough; the method and current results are in [`sandro/docs/keros-bench.md`](../sandro/docs/keros-bench.md).
- **What happens after data leaves the device.** Masking reduces what a cloud model sees; it does not undo what you allowed it to see, and it does not control the provider.
- **Things Sandro is not in the path of.** Programs you run yourself, your browser, other Flatpak programs: they are covered by their own permissions, not Sandro. Sandro can *show and reduce* some program permissions on request, but it is not a firewall or an antivirus.
- **Side channels and metadata.** Timing, the fact that a request was made, file names that appear in a confirmation window. We do not claim to hide these.
- **Another Linux system.** The guarantees above are for system Sandro on Vilna. Sandro-lite on a different distribution does not isolate Gloxi from you.
- **Availability.** If Sandro stops, actions are refused (fail closed). We do not promise it never stops.
- **Legal assurance.** This page is not a certification or a compliance statement.

## 6. Known limits today

- **Not independently audited.** We test Sandro ourselves, with conformance tests that run the Python and Rust implementations against the same cases, and a hostile-input sweep. An external penetration test is planned before the testers' release (0.3). Treat Sandro as pre-release software.
- **The confirmation agent in your session.** The window is shown by a small program in your own session. Another program running as you could in principle try to pose as it while the real one is not running. This cannot fool Gloxi (which runs as a different user) and cannot press the button through accessibility interfaces, but it is a known narrow gap that we are closing.
- **Identity of third-party agents is weaker than that of Gloxi.** For Flatpak agents it is strong; for others it rests on how the bridge was started. That is the reason the first release only reads.
- **Not yet verified on every setup.** Behaviour with Wayland and screen readers, the polkit rules on the rolling-release base, and SELinux rules for the agent socket are still being checked on real machines.
- **Permissions can become tiring.** Too many questions make people click "yes". We use "for this session" for R3 and long-lived permissions for reading, and we want testers to tell us where it is too much.

## 7. What we promise and what we do not

We promise: every Gloxi action goes through Sandro; unknown means refused; what Sandro cannot undo it asks you about every time; the journal is yours to read; and we describe weaknesses in public documents like this one.

We do not promise: that your data is "safe" or "anonymous", that Sandro stops every attack, or that a cloud AI you allow will behave.

A rule for us: a new feature that opens a channel out (network, a third-party agent, a new tool with access to data) updates this threat model in the same PR, in both languages.

## 8. Found a weakness?

Please report it privately, following [`SECURITY.md`](../SECURITY.md), not in a public issue. We would rather hear about it before testers do.

## Where to read more

- [`sandro/docs/permissions.md`](../sandro/docs/permissions.md): the permission model in detail.
- [`sandro/docs/protocol.md`](../sandro/docs/protocol.md): protocol, manifests, system service.
- [`docs/adr/0038-agent-access.md`](adr/0038-agent-access.md): third-party agents.
- [`sandro/docs/keros-bench.md`](../sandro/docs/keros-bench.md): injection filter measurements.
