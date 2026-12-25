<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Vilna: short answers to common questions

A short help for people who ask Gloxi about the system itself. It holds only what already works or is already decided, with no promises.

## Does Gloxi work without the internet, offline?

Yes. Gloxi thinks on your computer. The first start downloads the model (about 2.5 GB); after that it works without the internet: conversations, files in the allowed folders, settings. Only features that need live data from the network do not answer offline, and Gloxi says plainly that there is no data.

## What computer does Gloxi need, how much memory, is a graphics card required?

A 64-bit Intel or AMD processor and at least 8 GB of memory; 16 GB is more comfortable. The model needs about 3 GB of free disk space. A graphics card is not required. The command `gloxi check` tells you whether this computer is enough.

## How do I roll back the system if a Vilna update went wrong?

Vilna keeps system states before updates. To go back, ask Gloxi: it shows the saved states (number, date, which one is running) and offers a rollback to the one you choose. A rollback is a risky action: Sandro asks your permission every time and shows the state number, and Gloxi does not do it by itself. Only an administrator can roll back. It takes effect after a restart, and the rollback itself can be undone by returning to the previous state. Your personal files are not lost.

## How do I install a program from a .deb file?

Double-click the `.deb` file: the `vilna-deb` window opens. It shows the name, version, author, size and checksum, and warns that the program runs outside the sandbox and sees your home folder; the first time Vilna downloads about 300 MB for a separate Debian container. For known programs the window first offers the store version (Flatpak). Installing needs you to press the "Install" button. To remove the program, right-click it or use `vilna-deb remove`.

## Can Gloxi install a program from a .deb file by itself?

No. Gloxi does not install `.deb` files: installing from a file is forbidden for it. You do it yourself in the `vilna-deb` window. Gloxi also cannot add new software sources or install `.flatpak` files.

## How do I install a program through Gloxi, where does it come from, does it ask me?

Gloxi can find, install, update and remove a Flatpak program. It searches the "Recommended by Vilna" selection first, then Flathub. Gloxi installs nothing on its own: each time Sandro asks for your confirmation and shows the name, the developer, whether the program is verified on Flathub, the size, the licence and the permissions it asks for. For a program outside the selection the dialog says directly that Vilna has not checked it. Removing a program also needs confirmation; the program's data stays.

## What is action confirmation in Vilna, why does Gloxi ask for a "yes"?

The Sandro safety layer sits between Gloxi and the computer. It lets ordinary actions (reading a file) through. A risky action, such as changing the system, installing a program or rolling back an update, waits until you say "yes". You see exactly what will happen and can undo it.

## Which folders can Gloxi work with, does it see the whole disk?

No, not the whole disk. By default Gloxi works only with allowed folders (at first `~/Documents`). You can allow other folders in the Sandro settings. Gloxi cannot delete files. Sandro keeps every file change for 30 days, so it can be undone.

## What is Sandro? What does Sandro do?

Sandro is the Vilna safety layer between Gloxi and the computer. Sandro is not an assistant and not a program you talk to. Gloxi changes nothing on the computer by itself: it asks Sandro, and Sandro checks how risky the action is. Sandro runs a safe action at once, runs a risky one only after your "yes", and writes every action to a log. File changes made through Sandro can be undone for 30 days.

## How do I turn on dark mode, the dark theme?

Open "Appearance" in the system settings and choose the dark style (dark mode). You can also ask Gloxi, for example "Turn on the dark theme", and it changes the style at your request. The light theme comes back the same way.

## Does Gloxi send my words to the cloud by itself, do my conversations leave the computer?

No. By default Gloxi uses the model on your computer and your conversations do not leave it. You turn the cloud on yourself, with your own key to a service you choose, and personal data is masked on your device before sending. What the service does with the masked text is set by its own policy. Gloxi sends no usage statistics; feedback and crash reports leave the computer only with your consent.

## How do I turn on web search in Gloxi, where do I enter the tester password or the Brave key?

Open the Gloxi window and press the "Web search" button at the top (the globe icon). Turn on "Let Gloxi search the web" (off by default; it takes effect the next time Gloxi starts). Testers choose "A SearXNG server", keep the address https://search.vilnaos.com and enter the name and password they were given; your own SearXNG server is entered the same way. The other choice is Brave Search with your own key, which you get from Brave under its terms. Press "Save". The password and the key are kept in the GNOME keyring. The service you choose gets what you search for. "Remove" erases what was saved.

## Can I play games on Vilna, are Steam and Epic Games supported?

Yes, with limits. Steam is in the Store (section "Games") as a Flatpak, marked as non-free software because it is a closed program from Valve; most Windows games run in it through Proton. Epic Games has no client for Linux, so Vilna offers Heroic Games Launcher, a free program that opens your Epic, GOG and Amazon libraries. Lutris is also in the Store. Games with kernel-level anti-cheat (for example Fortnite and Valorant) do not run on Linux at all, and a few others refuse to start. Gloxi can find and install these programs, and Sandro asks for your confirmation first.

## What can Gloxi do? What can you help me with?

Gloxi is the assistant of the Vilna system and runs on your computer. Among other things it can:

- answer questions about the system itself: how to turn something on, what Sandro is, how to roll back a bad update, how to install a program;
- work with files in the allowed folders (at first `~/Documents`): find, read, create or change a file; it cannot delete a file;
- change settings when you ask: dark theme, night light, volume, do not disturb, text size;
- find, install, update and remove Flatpak programs, each time only after your confirmation through Sandro;
- show the state of backups and start a backup, and show the saved system states for rolling back an update.

Gloxi does anything risky only after your "yes" through Sandro. Some abilities are turned on separately in the Gloxi settings: reminders, hardware information, weather and news. Live data from the network (weather, news) is available only when it is turned on and the network is allowed; otherwise Gloxi says plainly that there is no data.

## How do I sign a document in Ukraine with an electronic signature: Diia.Signature, a qualified signature, a key file?

You sign on a website in the browser, for example czo.gov.ua/sign or ca.diia.gov.ua/sign. Diia.Signature is the simplest: on the site choose "Дія.Підпис", scan the QR code with the Diia app on your phone and confirm there. It is available to holders of a Ukrainian ID card or a biometric passport. A cloud signature from a bank or service is similar: choose "Хмарний" on the site, pick your provider and confirm in its app. For a key file (Key-6.dat, .pfx, .jks) the signing sites ask you to select the file and enter its password. We have not yet tried these methods on Vilna. Hardware keys (tokens, smart cards) need extra software and are not tested on Vilna, so do not rely on them. Enter the key file and password only on the official site; do not give them to Gloxi, which does not sign documents.

## How do I log in to government sites and sign in Spain: Cl@ve, an FNMT certificate, AutoFirma, DNIe?

For logging in the simplest is Cl@ve: Cl@ve Móvil (a QR code and the Cl@ve app on your phone) or Cl@ve Permanente, where the site accepts them. It works in the browser with no certificate on the computer. An FNMT certificate can be a .p12 or .pfx file, for example a copy from the FNMT mobile app, added to Firefox: Settings, "Privacy & Security", "View Certificates", "Your Certificates", "Import". That is enough for logging in, according to the Agencia Tributaria instructions for Firefox on Linux. Signing with AutoFirma and a DNIe card in a reader are not tested on Vilna: we do not promise that they work. AutoFirma for Linux has a known error with a certificate from the Firefox store; choosing the .p12 file itself sometimes helps. If you have to sign urgently, have a fallback. Never send anyone your certificate file or its password, Gloxi included.

## What is the European Digital Identity Wallet (EUDI Wallet), and can I use it from a computer?

It is an app with which a person in the EU will be able to prove who they are and show documents. Using it is voluntary. Every EU country was due to offer a wallet by the end of 2026, but not all made it: in Spain it had not been launched for everyone as of December 2026. Large companies such as banks have to accept the wallet from about the end of 2027. From a computer it is meant to be used through the phone: the site shows a QR code, you scan it with the wallet and confirm on the phone. Vilna has no wallet program of its own, and logging in with a wallet has not been tested on Vilna yet.
