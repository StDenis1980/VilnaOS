<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Juegos en Vilna

[English](games.md) · [Українська](games.uk.md) · **Español**

Estado: 15 de diciembre de 2026. Cada afirmación enlaza adonde se puede comprobar; los enlaces se leyeron ese día. Donde algo aún no se ha probado en la propia Vilna, el texto dice **no probado en Vilna**. Esta guía no promete nada sobre la velocidad: cómo funciona un juego depende del juego, la tarjeta gráfica, el controlador y la versión de Proton.

## 1. Steam, Heroic y Lutris desde Flatpak

Vilna instala los programas como Flatpak desde Flathub ([ADR 0012](adr/0012-recommended-apps-and-install-via-gloxi.md)). Tres lanzadores cubren la mayoría de los juegos:

| Programa | Id de Flatpak | Licencia en Flathub | En la tienda de Vilna |
| --- | --- | --- | --- |
| [Steam](https://flathub.org/apps/com.valvesoftware.Steam) | `com.valvesoftware.Steam` | `LicenseRef-proprietary`, sin verificar ([datos de Flathub](https://flathub.org/api/v2/appstream/com.valvesoftware.Steam)) | «Juegos», elección de la redacción con la marca «Non-free software» (software no libre; [ADR 0037](adr/0037-store-showcase.md), punto 5) |
| [Heroic](https://flathub.org/apps/com.heroicgameslauncher.hgl) | `com.heroicgameslauncher.hgl` | `GPL-3.0`, autor verificado ([datos de Flathub](https://flathub.org/api/v2/appstream/com.heroicgameslauncher.hgl)) | «Recomendado por Vilna», «Juegos» |
| [Lutris](https://flathub.org/apps/net.lutris.Lutris) | `net.lutris.Lutris` | `GPL-3.0-or-later`, autor verificado ([datos de Flathub](https://flathub.org/api/v2/appstream/net.lutris.Lutris)) | «Recomendado por Vilna», «Juegos» |

- El Flatpak de Steam es un envoltorio fino de Steam hecho por la comunidad de Flathub, no por Valve ([repositorio](https://github.com/flathub/com.valvesoftware.Steam)).
- Heroic lanza juegos de Epic Games Store, GOG y Amazon Games, y los juegos de Windows mediante Wine o Proton ([descripción en Flathub](https://flathub.org/api/v2/appstream/com.heroicgameslauncher.hgl)).
- Lutris instala y lanza juegos de GOG, Steam, Battle.net y otras fuentes ([lutris.net](https://lutris.net/)).

Se instalan desde la tienda («Juegos») o en un terminal:

```sh
flatpak install flathub com.valvesoftware.Steam
flatpak install flathub com.heroicgameslauncher.hgl
flatpak install flathub net.lutris.Lutris
```

Estos tres en una imagen de Vilna: **no probado en Vilna**.

## 2. Proton: juegos de Windows

Proton es la herramienta de compatibilidad de Valve con la que Steam ejecuta juegos de Windows. Steam trae varias versiones de Proton; un juego usa una por defecto y se puede elegir otra en la página Steam Play de los ajustes de Steam ([Proton](https://github.com/ValveSoftware/Proton)). Heroic elige por sí mismo Wine o Proton para los juegos de Windows ([descripción en Flathub](https://flathub.org/api/v2/appstream/com.heroicgameslauncher.hgl)).

Si un juego concreto funciona se puede ver en los informes de otros jugadores en [ProtonDB](https://www.protondb.com/): son informes, no una garantía. Cualquier juego concreto en Vilna: **no probado en Vilna**.

## 3. Controladores gráficos (Vulkan)

Por defecto Proton dibuja los juegos con DXVK, que funciona sobre Vulkan ([Proton](https://github.com/ValveSoftware/Proton)), así que importa el controlador Vulkan. Lo que contiene la imagen de Vilna sale de [patterns-vilna.spec](../obs/packages/patterns-vilna/patterns-vilna.spec) y de la [tabla de hardware](hardware.md):

| Gráficos | Controlador Vulkan | En la imagen | Probado en Vilna |
| --- | --- | --- | --- |
| Intel | Mesa [ANV](https://docs.mesa3d.org/drivers/anv.html) (`libvulkan_intel`) | sí | Portátil A, Iris Xe: GNOME y Vulkan, sin juegos ([hardware.md](hardware.md)) |
| AMD | Mesa [RADV](https://docs.mesa3d.org/drivers/radv.html) (`libvulkan_radeon`) | sí | **no probado en Vilna** |
| NVIDIA, abierto | Mesa [NVK](https://docs.mesa3d.org/drivers/nvk.html) (`libvulkan_nouveau`) | sí | **no probado en Vilna** |
| NVIDIA, controlador cerrado | NVIDIA | no | **no probado en Vilna** |

- RADV es el controlador Vulkan para tarjetas AMD GCN y RDNA y también el controlador Vulkan de Steam Deck ([Mesa: RADV](https://docs.mesa3d.org/drivers/radv.html)).
- NVK admite tarjetas NVIDIA desde Kepler (GeForce 600 y 700) hasta Ada (RTX 4000) y las Blackwell de consumo (RTX 5000), es una implementación conforme de Vulkan 1.4 y necesita Linux 6.6 o posterior ([Mesa: NVK](https://docs.mesa3d.org/drivers/nvk.html)).
- El controlador cerrado de NVIDIA no está en la imagen, y la comprobación de la imagen no deja entrar paquetes de controladores cerrados ([check_thirdparty_repos.py](../tools/check_thirdparty_repos.py)). openSUSE describe cómo instalarlo en Aeon, sobre el que se construye Vilna ([openSUSE: NVIDIA drivers](https://en.opensuse.org/SDB:NVIDIA_drivers)); en Vilna: **no probado en Vilna**. Los programas Flatpak necesitan entonces la extensión `org.freedesktop.Platform.GL.nvidia` correspondiente, que Flathub construye a partir de los controladores de NVIDIA ([repositorio](https://github.com/flathub/org.freedesktop.Platform.GL.nvidia)).

Qué extensiones gráficas ha instalado Flatpak:

```sh
flatpak list --runtime --columns=application,branch | grep -i GL
```

## 4. Mandos y reglas udev

La mayoría de los mandos necesitan reglas udev en el propio sistema; el Flatpak de Steam no puede instalarlas, y Flathub sugiere el paquete `steam-devices` de la distribución ([wiki del Flatpak de Steam](https://github.com/flathub/com.valvesoftware.Steam/wiki)). Vilna no instala `steam-devices` por defecto: sus reglas cambian quién puede usar dispositivos de entrada, algo que la imagen deja solo a root ([composición, sección 5](../image/docs/composition.md)). Si juegas con un mando, instala el conjunto de juegos: `transactional-update pkg install patterns-vilna-games` y reinicia. Para ver si las reglas están:

```sh
ls /usr/lib/udev/rules.d/ | grep -i steam
```

La reasignación de mandos de Steam puede ocultar el mando real tras uno virtual, que solo funciona mientras la ventana del juego tiene el foco ([wiki del Flatpak de Steam](https://github.com/flathub/com.valvesoftware.Steam/wiki)). Mandos reales en Vilna: **no probado en Vilna**.

## 5. GameMode y MangoHud

[GameMode](https://github.com/FeralInteractive/gamemode) permite que un juego pida al sistema aplicar un conjunto de ajustes mientras se ejecuta. Un juego sin soporte integrado lo pide con `gamemoderun`, por ejemplo como opción de lanzamiento de Steam:

```text
gamemoderun %command%
```

Desde un Flatpak la petición pasa por el portal GameMode, que la reenvía a GameMode en el sistema ([portal](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.GameMode.html)). La imagen de Vilna no contiene GameMode ([patterns-vilna.spec](../obs/packages/patterns-vilna/patterns-vilna.spec)), así que esa petición no tiene a quién llegar en el sistema: **no probado en Vilna**.

[MangoHud](https://github.com/flightlessmango/MangoHud) es una capa superpuesta que muestra la tasa de fotogramas, las temperaturas y la carga. Para programas Flatpak es una capa Vulkan de Flathub ([datos de Flathub](https://flathub.org/api/v2/appstream/org.freedesktop.Platform.VulkanLayer.MangoHud)); su README la activa para todos los juegos de Steam así:

```sh
flatpak install flathub org.freedesktop.Platform.VulkanLayer.MangoHud
flatpak override --user --env=MANGOHUD=1 com.valvesoftware.Steam
```

Para un solo juego hace lo mismo la opción de lanzamiento de Steam `mangohud %command%` ([MangoHud](https://github.com/flightlessmango/MangoHud)). En Vilna: **no probado en Vilna**.

## 6. Programas de 32 bits solo dentro de Flatpak

La imagen de Vilna no tiene bibliotecas de sistema de 32 bits para juegos ([patterns-vilna.spec](../obs/packages/patterns-vilna/patterns-vilna.spec)). Steam, Heroic y Lutris traen sus partes de 32 bits como extensiones de Flatpak: `org.freedesktop.Platform.Compat.i386` y los controladores gráficos de 32 bits `org.freedesktop.Platform.GL32` (manifiestos de [Steam](https://github.com/flathub/com.valvesoftware.Steam/blob/master/com.valvesoftware.Steam.yml), [Heroic](https://github.com/flathub/com.heroicgameslauncher.hgl/blob/master/com.heroicgameslauncher.hgl.yml) y [Lutris](https://github.com/flathub/net.lutris.Lutris/blob/master/net.lutris.Lutris.yml)). Un juego de 32 bits fuera de estos Flatpak no tiene sobre qué ejecutarse: **no probado en Vilna**.

## 7. Lo que no funciona

- **Antitrampas a nivel de núcleo.** Proton admite Easy Anti-Cheat y BattlEye, pero el desarrollador de cada juego tiene que activar ese soporte ([Steamworks: Proton](https://partner.steamgames.com/doc/steamdeck/proton)). La lista colaborativa [Are We Anti-Cheat Yet?](https://areweanticheatyet.com/) marca juegos como Valorant, Apex Legends, Battlefield 2042 y Rainbow Six Siege como «Denied» (denegado); los estados cambian, así que consulta la lista para tu juego.
- **DRM con límites.** Denuvo Anti-Piracy, por ejemplo, permite un número limitado de activaciones por juego al día y pide conectarse de vez en cuando ([PCGamingWiki: Denuvo](https://www.pcgamingwiki.com/wiki/Denuvo)). Cómo reaccionan esos juegos a Proton en Vilna: **no probado en Vilna**.

## 8. Cómo trata Sandro los programas no libres

- Vilna no prohíbe los programas no libres; los marca. En la tienda un programa no libre solo ocupa un puesto de elección de la redacción y lleva la marca «Non-free software», como Steam en «Juegos»; nunca entra en «Recomendado por Vilna», que solo acepta programas libres ([ADR 0037](adr/0037-store-showcase.md), punto 5; [ADR 0012](adr/0012-recommended-apps-and-install-via-gloxi.md), punto 2).
- Si pides a Gloxi que instale un programa, Sandro te pide confirmarlo y muestra la licencia, si el autor está verificado en Flathub y si el programa está en «Recomendado por Vilna»; para un programa fuera de la selección la ventana dice que Vilna no lo ha revisado. Gloxi no puede añadir nuevas fuentes de programas ([ADR 0012](adr/0012-recommended-apps-and-install-via-gloxi.md), puntos 4 y 5). Para Steam: **no probado en Vilna**.
- Si descargas Steam como `.deb`, la ventana de Vilna ofrece primero el Flatpak de la tienda ([ADR 0034](adr/0034-deb-apps.md), punto 2).
