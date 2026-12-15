<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Games on Vilna

**English** · [Українська](games.uk.md) · [Español](games.es.md)

State: 15 December 2026. Every statement links to where it can be checked; the links were read on that day. Where something has not been tried on Vilna itself, the text says **not tested on Vilna**. This guide makes no promise about speed: how a game runs depends on the game, the graphics card, the driver and the version of Proton.

## 1. Steam, Heroic and Lutris from Flatpak

Vilna installs programs as Flatpak from Flathub ([ADR 0012](adr/0012-recommended-apps-and-install-via-gloxi.md)). Three launchers cover most games:

| Program | Flatpak id | Licence on Flathub | In the Vilna store |
| --- | --- | --- | --- |
| [Steam](https://flathub.org/apps/com.valvesoftware.Steam) | `com.valvesoftware.Steam` | `LicenseRef-proprietary`, not verified ([Flathub data](https://flathub.org/api/v2/appstream/com.valvesoftware.Steam)) | «Games», editor's choice with the «Non-free software» mark ([ADR 0037](adr/0037-store-showcase.md), point 5) |
| [Heroic](https://flathub.org/apps/com.heroicgameslauncher.hgl) | `com.heroicgameslauncher.hgl` | `GPL-3.0`, verified author ([Flathub data](https://flathub.org/api/v2/appstream/com.heroicgameslauncher.hgl)) | «Recommended by Vilna», «Games» |
| [Lutris](https://flathub.org/apps/net.lutris.Lutris) | `net.lutris.Lutris` | `GPL-3.0-or-later`, verified author ([Flathub data](https://flathub.org/api/v2/appstream/net.lutris.Lutris)) | «Recommended by Vilna», «Games» |

- The Steam Flatpak is a thin wrapper around Steam made by the Flathub community, not by Valve ([repository](https://github.com/flathub/com.valvesoftware.Steam)).
- Heroic launches games from the Epic Games Store, GOG and Amazon Games, Windows games through Wine or Proton ([Flathub description](https://flathub.org/api/v2/appstream/com.heroicgameslauncher.hgl)).
- Lutris installs and launches games from GOG, Steam, Battle.net and other sources ([lutris.net](https://lutris.net/)).

Install from the store («Games») or in a terminal:

```sh
flatpak install flathub com.valvesoftware.Steam
flatpak install flathub com.heroicgameslauncher.hgl
flatpak install flathub net.lutris.Lutris
```

Running these three on a Vilna image: **not tested on Vilna**.

## 2. Proton: Windows games

Proton is Valve's compatibility tool for running Windows games through Steam. Steam ships several versions of Proton; a game uses one by default, and another can be chosen on the Steam Play page of the Steam settings ([Proton](https://github.com/ValveSoftware/Proton)). Heroic picks Wine or Proton for Windows games itself ([Flathub description](https://flathub.org/api/v2/appstream/com.heroicgameslauncher.hgl)).

Whether a given game works can be checked in the reports of other players on [ProtonDB](https://www.protondb.com/): they are reports, not a guarantee. Any particular game on Vilna: **not tested on Vilna**.

## 3. Graphics drivers (Vulkan)

By default Proton draws games through DXVK, which runs on Vulkan ([Proton](https://github.com/ValveSoftware/Proton)), so the Vulkan driver matters. What the Vilna image contains comes from [patterns-vilna.spec](../obs/packages/patterns-vilna/patterns-vilna.spec) and the [hardware table](hardware.md):

| Graphics | Vulkan driver | In the image | Tried on Vilna |
| --- | --- | --- | --- |
| Intel | Mesa [ANV](https://docs.mesa3d.org/drivers/anv.html) (`libvulkan_intel`) | yes | Laptop A, Iris Xe: GNOME and Vulkan, no games ([hardware.md](hardware.md)) |
| AMD | Mesa [RADV](https://docs.mesa3d.org/drivers/radv.html) (`libvulkan_radeon`) | yes | **not tested on Vilna** |
| NVIDIA, open | Mesa [NVK](https://docs.mesa3d.org/drivers/nvk.html) (`libvulkan_nouveau`) | yes | **not tested on Vilna** |
| NVIDIA, closed driver | NVIDIA | no | **not tested on Vilna** |

- RADV is the Vulkan driver for AMD GCN and RDNA cards and is also the Vulkan driver of the Steam Deck ([Mesa: RADV](https://docs.mesa3d.org/drivers/radv.html)).
- NVK supports NVIDIA cards from Kepler (GeForce 600 and 700) up to Ada (RTX 4000) and consumer Blackwell (RTX 5000), is a conformant Vulkan 1.4 implementation and needs Linux 6.6 or newer ([Mesa: NVK](https://docs.mesa3d.org/drivers/nvk.html)).
- The closed NVIDIA driver is not in the image, and the image check does not let closed driver packages in ([check_thirdparty_repos.py](../tools/check_thirdparty_repos.py)). openSUSE describes how to install it on Aeon, which Vilna is built on ([openSUSE: NVIDIA drivers](https://en.opensuse.org/SDB:NVIDIA_drivers)); on Vilna: **not tested on Vilna**. Flatpak programs then need the matching `org.freedesktop.Platform.GL.nvidia` extension, which Flathub builds from NVIDIA's drivers ([repository](https://github.com/flathub/org.freedesktop.Platform.GL.nvidia)).

Which graphics extensions Flatpak has installed:

```sh
flatpak list --runtime --columns=application,branch | grep -i GL
```

## 4. Controllers and udev rules

Most controllers need udev rules installed on the system itself; the Steam Flatpak cannot install them, and Flathub suggests the `steam-devices` package of the distribution ([Steam Flatpak wiki](https://github.com/flathub/com.valvesoftware.Steam/wiki)). Vilna does not install `steam-devices` by default: its rules change who may use input devices, which the image keeps for root ([composition, section 5](../image/docs/composition.md)). If you play with a controller, install the games set: `transactional-update pkg install patterns-vilna-games`, then reboot. See whether the rules are there:

```sh
ls /usr/lib/udev/rules.d/ | grep -i steam
```

Steam's own controller remapping can hide the real controller behind a virtual one, which works only while the game window has the focus ([Steam Flatpak wiki](https://github.com/flathub/com.valvesoftware.Steam/wiki)). Real controllers on Vilna: **not tested on Vilna**.

## 5. GameMode and MangoHud

[GameMode](https://github.com/FeralInteractive/gamemode) lets a game ask the system to apply a set of settings while it runs. A game without built-in support asks through `gamemoderun`, for example as a Steam launch option:

```text
gamemoderun %command%
```

From a Flatpak the request goes through the GameMode portal, which passes it on to GameMode on the system ([portal](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.GameMode.html)). The Vilna image does not contain GameMode ([patterns-vilna.spec](../obs/packages/patterns-vilna/patterns-vilna.spec)), so such a request has nothing on the system to reach: **not tested on Vilna**.

[MangoHud](https://github.com/flightlessmango/MangoHud) is an overlay that shows the frame rate, temperatures and load. For Flatpak programs it is a Vulkan layer from Flathub ([Flathub data](https://flathub.org/api/v2/appstream/org.freedesktop.Platform.VulkanLayer.MangoHud)); its README turns it on for all Steam games like this:

```sh
flatpak install flathub org.freedesktop.Platform.VulkanLayer.MangoHud
flatpak override --user --env=MANGOHUD=1 com.valvesoftware.Steam
```

For one game, the Steam launch option `mangohud %command%` does the same ([MangoHud](https://github.com/flightlessmango/MangoHud)). On Vilna: **not tested on Vilna**.

## 6. 32-bit programs only inside Flatpak

The Vilna image has no 32-bit system libraries for games ([patterns-vilna.spec](../obs/packages/patterns-vilna/patterns-vilna.spec)). Steam, Heroic and Lutris bring their 32-bit parts as Flatpak extensions: `org.freedesktop.Platform.Compat.i386` and the 32-bit graphics drivers `org.freedesktop.Platform.GL32` ([Steam](https://github.com/flathub/com.valvesoftware.Steam/blob/master/com.valvesoftware.Steam.yml), [Heroic](https://github.com/flathub/com.heroicgameslauncher.hgl/blob/master/com.heroicgameslauncher.hgl.yml), [Lutris](https://github.com/flathub/net.lutris.Lutris/blob/master/net.lutris.Lutris.yml) manifests). A 32-bit game outside these Flatpaks has nothing to run on: **not tested on Vilna**.

## 7. What does not work

- **Kernel-level anti-cheat.** Proton supports Easy Anti-Cheat and BattlEye, but the developer of each game has to turn that support on ([Steamworks: Proton](https://partner.steamgames.com/doc/steamdeck/proton)). The crowd-sourced list [Are We Anti-Cheat Yet?](https://areweanticheatyet.com/) marks games such as Valorant, Apex Legends, Battlefield 2042 and Rainbow Six Siege as «Denied»; statuses change, so check the list for the game you want.
- **DRM with limits.** Denuvo Anti-Piracy, for example, allows a limited number of activations per game a day and asks to go online from time to time ([PCGamingWiki: Denuvo](https://www.pcgamingwiki.com/wiki/Denuvo)). How such games react to Proton on Vilna: **not tested on Vilna**.

## 8. How Sandro treats non-free programs

- Vilna does not forbid non-free programs; it marks them. In the store a non-free program stands only on an editor's choice slot and carries the «Non-free software» mark, like Steam in «Games»; it never appears in «Recommended by Vilna», which takes only free programs ([ADR 0037](adr/0037-store-showcase.md), point 5; [ADR 0012](adr/0012-recommended-apps-and-install-via-gloxi.md), point 2).
- If you ask Gloxi to install a program, Sandro asks you to confirm it and shows the licence, whether the author is verified on Flathub and whether the program is in «Recommended by Vilna»; for a program outside it the dialog says Vilna has not checked it. Gloxi cannot add new program sources ([ADR 0012](adr/0012-recommended-apps-and-install-via-gloxi.md), points 4 and 5). For Steam: **not tested on Vilna**.
- If you download Steam as a `.deb`, the Vilna window offers the Flatpak from the store first ([ADR 0034](adr/0034-deb-apps.md), point 2).
