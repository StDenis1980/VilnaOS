<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Vilna: short answers to common questions

A short help for people who ask Gloxi about the system itself. It holds only what already works or is already decided, with no promises.

## Does Gloxi work without the internet, offline?

Yes. Gloxi thinks on your computer. The first start downloads the model (about 2.5 GB); after that it works without the internet: conversations, files in the allowed folders, settings. Only features that need live data from the network do not answer offline, and Gloxi says plainly that there is no data.

## What computer does Gloxi need, how much memory, is a graphics card required?

A 64-bit Intel or AMD processor and at least 8 GB of memory; 16 GB is more comfortable. The model needs about 3 GB of free disk space. A graphics card is not required. The command `gloxi check` tells you whether this computer is enough.

## How do I roll back the system if a Vilna update went wrong?

Vilna keeps system states before updates. To go back, ask Gloxi: it shows the saved states (number, date, which one is running) and offers a rollback to the one you choose. A rollback is a risky action: Sandro asks your permission every time and shows the state number, and Gloxi does not do it by itself. Only an administrator can roll back. It takes effect after a restart, and the rollback itself can be undone by returning to the previous state. Your personal files are not lost.

## How do I erase everything before I sell or give away the computer?

Open "Erase everything" in the list of programs. The window shows what will be erased: every account, file, program, setting and password on this computer, and lists the accounts that will be erased. It also names the disks and partitions that stay as they are, for example Windows or other disks, and they may hold your files. Backups and files in clouds stay, and you have to remove this computer from your online accounts yourself.

To confirm, type the name of this computer: the "Erase everything" button becomes available only when the name matches. Then the system asks for the administrator password; if you close that password window, nothing is erased. You can do the same in a terminal: `vilna-erase status` shows what will be erased and what stays, and `vilna-erase now` erases after you type the name of the computer and the administrator password.

After erasing, the computer switches off, and the data can no longer be opened, neither with the password nor with the recovery key. This cannot be undone, so copy what you need first. Vilna will then have to be installed again. If erasing did not finish, the computer does not switch off and says not to give it away yet. A disk that is not encrypted cannot be erased this way. Gloxi cannot do it for you.

## How do I remove a person from this computer, and what happens to their data?

An administrator removes a person in Settings, under Users, and chooses whether to delete their files. Copy what is needed first, for example to a USB drive: deleted files cannot be brought back. Fingerprints, what Gloxi and Sandro kept about the person, their journal and temporary files are removed with the account either way; kept files can then be opened only by an administrator. Copies can remain: earlier system states still list the account, and rolling back to one can bring the account back. Backups, other disks, USB drives and clouds are not touched.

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

## Do I need an antivirus on Vilna, are there viruses on Linux, is my computer protected?

Viruses and other malicious programs do exist on Linux. Vilna has no antivirus that checks every file, as Windows does, and no shield icon. Several things protect you together: the system updates itself (changes take effect after a restart); the base of the system cannot simply be changed, and after a bad update you can go back; SELinux limits what services may do; most programs from the Store run in the Flatpak sandbox. The sandbox is not absolute: some programs have permission to see all your files, so look at what a program asks for. Sandro checks only what Gloxi does, not the programs you run yourself.

The most common danger is deception: a fake letter or website, a request to paste a command into the terminal, "help" through remote access, a malicious browser extension. Do not run commands or programs from unknown sites, tell no one your passwords or codes, restart the computer after updates, and keep copies of your own files on a separate disk or in the cloud: rolling the system back does not protect your documents. The ClamAV antivirus can be useful to check files before you pass them on to people who use Windows. Vilna does not come with it, and we have not tested it here.

## Does Vilna have a firewall, are the ports closed?

Yes, the firewalld firewall is on. It does not let connections in from outside, with a few exceptions: finding printers and scanners on your network (mDNS), getting an address from the router (DHCPv6) and SSH. The SSH service is off by default, so nothing answers through that exception; if you turn it on, the computer can be reached from the network. The firewall does not ask for permission for each program and does not limit the connections programs open outwards themselves. If another device has to connect to your computer (remote desktop, file transfer, a network game), the firewall may block it. Vilna has no window to configure it, only the firewall-cmd command with administrator rights. Do not turn the firewall off on the advice of a random website.

## What is Sandro? What does Sandro do?

Sandro is the Vilna safety layer between Gloxi and the computer. Sandro is not an assistant and not a program you talk to. Gloxi changes nothing on the computer by itself: it asks Sandro, and Sandro checks how risky the action is. Sandro runs a safe action at once, runs a risky one only after your "yes", and writes every action to a log. File changes made through Sandro can be undone for 30 days.

## How do I turn on dark mode, the dark theme?

Open "Appearance" in the system settings and choose the dark style (dark mode). You can also ask Gloxi, for example "Turn on the dark theme", and it changes the style at your request. The light theme comes back the same way.

## Does Gloxi send my words to the cloud by itself, do my conversations leave the computer?

No. By default Gloxi uses the model on your computer and your conversations do not leave it. You turn the cloud on yourself, with your own key to a service you choose, and personal data is masked on your device before sending. What the service does with the masked text is set by its own policy. Gloxi sends no usage statistics; feedback and crash reports leave the computer only with your consent.

## Can Gloxi show the news, and where does it get the headlines?

Yes, when this ability is turned on in the Gloxi settings (it is off by default). Gloxi reads only the sources from the catalogue that you chose yourself, and shows the headlines with the source name, the time and a link. It does not return the article texts and does not invent anything: if there is no network or the source did not answer, it says plainly that there is no news. News is live data, so it needs network access, and Gloxi asks for permission for it.

## Can Gloxi tell me what computer I have, the disk, memory, battery, Wi-Fi?

Yes, when the hardware tool is turned on (it is off by default). Gloxi only reads: the processor model, the memory, the graphics card, the free space on the disks, the wear and charge of the battery, the speed and signal of Wi-Fi or the cable, and which system services have failed. It does not show serial numbers, MAC and IP addresses, network names, the computer name or the user name. This tool does not measure internet speed. Drivers in Vilna come with the kernel and the system update, so the answer to "do the drivers need updating" is a system update.

## How do I set a reminder or an alarm through Gloxi?

Say, for example, "remind me at 18:00 to buy bread" or "in 20 minutes turn off the stove". Gloxi sets the reminder, and a separate service shows it at its time. A one-time reminder is not repeated after it is shown. You can list and cancel reminders in words, and a cancellation can be undone. This ability is turned on in the Gloxi settings (it is off by default) and does not need the network.

A repeating reminder, including an alarm, can be asked for every day, on weekdays, on weekends, every week, every two weeks, every month or every year. It rings at the same time by the local clock, so the change to summer or winter time does not shift it. Weekly and longer repeats are counted from the first time: "every month on the 31st" rings on the last day of a shorter month, and on the 31st again when the month has that day. Every year on 29 February it rings on 28 February in a year that is not a leap year, and on 29 February again in a leap year. Gloxi sets a weekly, monthly or yearly repeat only when it is clear which day to start from; otherwise it asks instead of inventing a date. Gloxi does not set a repeat with an end, such as "until March" or "5 times", and says so.

If the computer was off, a missed reminder is shown once after it is turned on, marked as late when more than 5 minutes have passed. A repeating one then moves on to the next future time and does not show each missed time separately.

Cancelling a repeating reminder cancels the whole series. You can also skip just one time of a repeating reminder: it does not ring then, and the series goes on.

## How do I bring memory from another assistant into Gloxi?

Open the Gloxi window and press the "What Gloxi remembers about you" button at the top, then "Bring memory from another assistant". Ask your old assistant to write out what it remembers about you and the instructions you gave it (the "Copy the request" button copies such a request), and paste the answer. Or press "Choose a file…" and choose a .md or .txt file, or a ZIP archive with such files. Gloxi does not bring over a whole chat history. Everything stays on this computer. The same works on the command line with `gloxi memory import`: a file, or `-` for pasted text.

Press "Show entries": Gloxi shows the entries it found, and none of them is ticked in advance. Only the ones you tick yourself and save with "Save ticked" are stored. On the command line, `gloxi memory import` without `--keep` only shows the numbered entries and saves nothing; to save, run it again with `--keep` and the numbers, for example `--keep 1,3-5`.

An entry that Gloxi already remembers is marked "Already remembered" and is not saved a second time. Passwords and secrets, payment card numbers and IBANs that Gloxi recognises are not shown and are never saved. An entry that reads like an order to the assistant gets the note "Reads like an order to the assistant: check it"; it is saved only if you tick it yourself. Gloxi remembers at most 50 facts.

## How do I turn on web search in Gloxi, where do I enter the tester password or the Brave key?

Open the Gloxi window and press the "Web search" button at the top (the globe icon). Turn on "Let Gloxi search the web" (off by default; it takes effect the next time Gloxi starts). Testers choose "A SearXNG server", keep the address https://search.vilnaos.com and enter the name and password they were given; your own SearXNG server is entered the same way. The other choice is Brave Search with your own key, which you get from Brave under its terms. Press "Save". The password and the key are kept in the GNOME keyring. The service you choose gets what you search for. "Remove" erases what was saved.

## Does Gloxi know the weather, and where does it get it?

Gloxi gets the weather and a forecast for 1–7 days from Open-Meteo, when the weather tool is turned on and you allowed the network. The request carries only coordinates rounded to 0.1°, without the name of the place. If the tool is missing or the network is off, Gloxi says plainly that there is no data, instead of inventing a temperature or a forecast.

## Does Gloxi tell whether a letter or a message is a scam?

Yes, when this ability is turned on (it is off by default). Paste the text of a letter, an SMS or a chat message into the conversation and ask, for example, "is this a scam?" or "check this message for fraud". The answer comes from the program by fixed rules, not from the model: it looks for the usual signs of a scam. These are a request for a code, a password or card details; a request to install a remote access program; someone claiming to be a relative with a new number; a request to send money, pay, buy gift cards or cryptocurrency; threats to block, fine or sue; promises of a prize, a payout or an inheritance; a request to tell nobody; haste. The program only reads the web addresses in the text and does not open them: it notices an address that only looks like a known one, numbers instead of a site name, a disguised address and a short link that hides where it leads. Gloxi never says that a message is safe: if there is no clear sign, it says so and still advises you not to open the links, to tell nobody your codes or passwords, to send no money, and to call your family, bank or post office yourself on a number you already know, not one from the message. If you only asked and pasted no text, Gloxi asks you to paste it. The text itself is not kept in the conversation: a short note stands in its place. The answer is in Ukrainian, English, Spanish or Polish, depending on the language of your question. It checks pasted text, not a file.

## Can Gloxi explain an official letter?

Yes, when this ability is turned on (it is off by default). Paste the text of the letter and ask, for example, "explain this letter" or "what is this letter?". If there is no letter yet, Gloxi asks you to paste it, and then your next message can be the letter itself. The program reads the letter. It names the office if it finds it among those it knows (tax and social security offices of Spain, Ukraine and Poland), and the kind of document if it recognises its name in the letter. Then always comes the part "Could this be a scam?" with the signs of a scam and addresses that only look official, and advice to check the letter on the office's official site, typing the address yourself. The program quotes the amounts from the letter as they are written, and gives the deadline as the letter writes it: it does not work out the end date. It checks an IBAN by its checksum and never corrects it; if the checksum does not match, it advises you not to pay to that account. If the checksum matches, this only means there is no typo in the number, not that the account belongs to that office. A date that does not exist, for example 31.02, is named separately. In English the local model may add up to three sentences "in plain words", which can be wrong; it is not asked about a letter with signs of a scam or an address that is not official. Later you can ask how much to pay, by when, or what to do: Gloxi will not retell the letter but will show its own lines about money and the deadline again. This explains what the letter says; it is not legal advice. The text of the letter is not kept in the conversation, and the answer is not passed on to a cloud model. It explains pasted text: a file or a scan of a letter is not read this way.

## How does Gloxi explain a bill?

The empty panel has a button "Explain this bill": it puts the request "Explain this bill in simple words: what it is for, how much to pay and by when. Here is its text:" into the input field, and you paste the text of the bill under it. You can also ask Gloxi to read a bill file (PDF, DOCX, ODT, a photo or a scan) from an allowed folder, or drop the file on the Gloxi window. On the side panel, choose the file with the paperclip button. Who sent the bill, what it is for, how much to pay and by when, the program takes from the lines that say so and shows as written in the document, in a separate block "The program found in the document" with advice to check the original. Nothing is guessed: if there are no such lines, or two lines give different amounts, the value says "not found". If some scanned pages were not read, the block says how many. For text pasted under the button, the block is shown only when both the amount and the due date are found, and only when the model on this computer answers. If the text pasted under the button has sentences about a late fee, they are quoted as written. Gloxi does not pay the bill.

## Can Gloxi read a PDF?

Yes. Gloxi can read a PDF from an allowed folder (at first `~/Documents`) or a file you dropped on its window: then it can read only that file and only until the conversation ends, and a request appears in the input field, which you send or change. Up to three files can be dropped at once. Dropping works on the Gloxi window only: the side panel does not take dropped files. On the panel, press the paperclip button and choose the file, or copy it in Files (Ctrl+C) and paste it into the input field (Ctrl+V). A request with the path of the file appears in the field, which you send or change. This way Gloxi reads a file only from an allowed folder. The reading happens on this computer. If the PDF has text, the program takes it; pages that are only a picture (a scan) are recognised, and then Gloxi gets a note that recognised text can contain mistakes and that amounts, dates and account numbers should be checked against the original. The limits are: a file up to 25 MB, the first 20 pages, of which up to 5 scanned pages are recognised; if the PDF is longer, only the first 20 pages are read. Gloxi sees the beginning of the text, up to 5500 characters. A PDF with a password or a damaged file cannot be read. Search by document content does not search PDFs.

## Can I play games on Vilna, are Steam and Epic Games supported?

Yes, with limits. Steam is in the Store (section "Games") as a Flatpak, marked as non-free software because it is a closed program from Valve; most Windows games run in it through Proton. Epic Games has no client for Linux, so Vilna offers Heroic Games Launcher, a free program that opens your Epic, GOG and Amazon libraries. Lutris is also in the Store. Games with kernel-level anti-cheat (for example Fortnite and Valorant) do not run on Linux at all, and a few others refuse to start. Gloxi can find and install these programs, and Sandro asks for your confirmation first.

## Do Netflix, Spotify and other film and music services work on Vilna?

Many of them should work in the Firefox browser, but we have not tested them on Vilna yet. For services with content protection (DRM), turn on "Play DRM-controlled content" in the Firefox settings, and under "Add-ons and themes", "Plugins", leave Widevine on "Always Activate". Netflix does not work in a Firefox private window. You usually do not need to install codecs yourself: keep Firefox and the programs from the Store up to date.

The quality depends on the service. Netflix states up to 1080p for Linux, but does not guarantee that it works, and its support does not help with Linux. Prime Video gives only standard definition outside Windows and macOS. The Spotify web player plays at 128 kbit/s for free and 256 kbit/s with Premium. Do not count on 4K in a browser on Linux, and downloading a film to watch without internet is usually possible only in the app on a phone or tablet. For other services, check on their website whether Linux is named. Do not install "DRM bypass" tools: they break the terms of the services.

## How do I use online banking and confirmation codes from my phone on Vilna?

If your bank has a web version, open it in Firefox: sign in, and confirm the sign-in or a transfer as before, that is in the bank's app on your phone or with an SMS code. Phone banking apps do not install on Vilna. Some banks serve private customers only on the phone (monobank, for example): then use the phone. If your bank accepts a hardware security key (in Poland these include PKO BP, ING and Pekao), plug the key in before the browser asks for it: Firefox may not see a key plugged in later. Transfers may still need the phone. Type the bank's address yourself, do not follow links in emails and SMS, and tell no one the codes from your phone, Gloxi included.

## Which file system should a USB stick use between Windows, Mac and Vilna? Will a Mac disk open?

For a USB stick or external disk that moves between Windows, Mac and Vilna, use exFAT: all three systems read and write it, and it takes large files. FAT32 is only needed for old devices, because it does not accept a file of 4 GB or more. NTFS suits Windows, but a Mac usually only reads it. Formatting erases everything on the stick, so copy your files elsewhere first. In the "Disks" program exFAT may be under "Other".

Vilna does not open Mac disks in the APFS format (including Time Machine backups). The disk is not broken: on the Mac, copy the files to an exFAT stick or send them over the network or cloud. A BitLocker disk encrypted on Windows should open with its password or recovery key, but we have not tested this on Vilna yet. LUKS encryption in "Disks" suits only disks you will open on Linux.

## How do I safely remove a USB stick, and why does a Windows disk open read-only?

Before you unplug a USB stick or external disk, press the eject icon next to its name in "Files" and wait until it is allowed. Data may still be being written after the copy window has gone, and if you unplug earlier, files can be damaged. If that happens, do not format first: open "Disks" and check the file system; an NTFS disk is most reliably checked on Windows.

Vilna deliberately opens Windows partitions on the internal disk read-only, so as not to damage anything there: copy the file to your own folder and work on the copy. OneDrive files that are not actually on the disk will not open: download them in Windows first. If an external NTFS disk opened read-only, take it back to Windows, shut Windows down completely (with "Fast Startup" off) or eject the disk safely there.

## How do I dictate text by voice?

You can dictate in the Gloxi window, or for any other program. Speech is recognised on this computer, without the internet. The sound of your voice does not leave the computer and is not saved.

In the Gloxi window, press the microphone button next to the input field, or Ctrl+M, and say one phrase. Gloxi stops listening when you stop speaking, when you press the button again, or after one minute. The text appears in the input field, and you send it yourself. If you turn on "Send dictated text at once" in the "Panel size and look" menu, the text is sent straight away; this is off by default. Esc, while Gloxi is listening, drops the phrase.

To dictate text for another program, open "Dictate text", which is in the menu of the Gloxi icon in the list of programs. If you agreed to the key that GNOME suggested, you can press Super+Shift+D. The command `gloxi-gtk --dictate` does the same. A "Dictation" window opens and starts listening. When you have finished speaking, press "Finish" or the same key again. If this window is active, the text goes to the clipboard by itself: close the window and press Ctrl+V where you need the text, or Ctrl+Shift+V in a terminal. If you have already moved to another window, press "Copy". "Cancel" or Esc closes the window, and the phrase is not recognised. "Dictate again" starts a new phrase.

When the recognition models are not there yet, Gloxi first asks whether to download them, and downloads nothing without your consent. If the system language is Catalan, Galician or Basque, the window warns that speech recognition does not know your language yet.

## What can Gloxi do? What can you help me with?

Gloxi is the assistant of the Vilna system and runs on your computer. Among other things it can:

- answer questions about the system itself: how to turn something on, what Sandro is, how to roll back a bad update, how to install a program;
- work with files in the allowed folders (at first `~/Documents`): find, read, create or change a file; it cannot delete a file;
- change settings when you ask: dark theme, night light, volume, do not disturb, text size;
- find, install, update and remove Flatpak programs, each time only after your confirmation through Sandro;
- show the state of backups and start a backup, and show the saved system states for rolling back an update.

Gloxi does anything risky only after your "yes" through Sandro. Some abilities are turned on separately in the Gloxi settings: reminders, hardware information, weather and news. Live data from the network (weather, news) is available only when it is turned on and the network is allowed; otherwise Gloxi says plainly that there is no data.

## Why does the clock show the wrong time, especially after Windows?

Vilna takes the time from the internet by itself: from the time servers of Netnod (Sweden), PTB (Germany) and TimeNL (the Netherlands). First check the time zone: Settings, "System", "Date & Time".

If the computer also has Windows, the time may be off by one or more hours after you switch from one system to the other. Vilna keeps the computer's clock in universal time (UTC), while Windows usually keeps it in local time. It is better to tell Windows that the clock is in UTC: in Windows open a command prompt as administrator and run

```bat
reg add "HKLM\SYSTEM\CurrentControlSet\Control\TimeZoneInformation" /v RealTimeIsUniversal /d 1 /t REG_DWORD /f
```

then restart the computer. Microsoft has called this setting undocumented and unsupported, and we have not tested it with Vilna yet. To undo it, run the same command with 0 instead of 1. We do not advise switching Vilna to local time instead: that can go wrong when the clocks change for summer time.

## What is the disk recovery key, and when does the installer show it?

If disk encryption is chosen during installation ("Encrypted, with a recovery key", "Encrypted, with a PIN at every start" or "Encrypted with a passphrase"), the Sandro screen "Confirm the installation" shows the recovery key before the installation starts: eight groups of eight letters, separated by dashes. If "Not encrypted" is chosen, there is no key.

The key opens the encrypted disk if it does not open any other way. When the TPM chip opens the disk, the key is needed after a change of the hardware or of Secure Boot; with a PIN at start, also when the PIN is forgotten; with a passphrase, when it is forgotten. Without this key, if the disk does not open any other way, nobody can get your files back: not you and not Vilna. Nobody else has the key, not even Vilna.

You can write the key down or take a photo of it, save it as a file on a USB stick with "Save to a USB stick", or show it as a QR code for a phone camera with "Show as a QR code for a phone". For a screen reader there is the button "Read the key aloud". The key is not sent to the network, a printer or a cloud. The stick can only be a removable or USB disk, not the one the live system runs from and not the one Vilna is installed to; if there is more than one stick, leave only one. The file on the stick has a name with the words recovery key and the extension .txt. Saving again does not replace the older file: the new one gets a number in its name. If the stick was plugged in after the plan was made, it has to be taken out before the installation.

This step cannot be skipped while the disk is encrypted: the install button becomes available only after you type two random groups of the key and tick "I saved the key, and not only on this computer". "Back to the plan" installs nothing; if you come back to this screen later, the key is the same. The temporary copy of the key that the installation itself uses is overwritten and removed by the installer afterwards.

## How do I sign a document in Ukraine with an electronic signature: Diia.Signature, a qualified signature, a key file?

You sign on a website in the browser, for example czo.gov.ua/sign or ca.diia.gov.ua/sign. Diia.Signature is the simplest: on the site choose "Дія.Підпис", scan the QR code with the Diia app on your phone and confirm there. It is available to holders of a Ukrainian ID card or a biometric passport. A cloud signature from a bank or service is similar: choose "Хмарний" on the site, pick your provider and confirm in its app. For a key file (Key-6.dat, .pfx, .jks) the signing sites ask you to select the file and enter its password. We have not yet tried these methods on Vilna. Hardware keys (tokens, smart cards) need extra software and are not tested on Vilna, so do not rely on them. Enter the key file and password only on the official site; do not give them to Gloxi, which does not sign documents.

## How do I log in to government sites and sign in Spain: Cl@ve, an FNMT certificate, AutoFirma, DNIe?

For logging in the simplest is Cl@ve: Cl@ve Móvil (a QR code and the Cl@ve app on your phone) or Cl@ve Permanente, where the site accepts them. It works in the browser with no certificate on the computer. An FNMT certificate can be a .p12 or .pfx file, for example a copy from the FNMT mobile app, added to Firefox: Settings, "Privacy & Security", "View Certificates", "Your Certificates", "Import". That is enough for logging in, according to the Agencia Tributaria instructions for Firefox on Linux. Signing with AutoFirma and a DNIe card in a reader are not tested on Vilna: we do not promise that they work. AutoFirma for Linux has a known error with a certificate from the Firefox store; choosing the .p12 file itself sometimes helps. If you have to sign urgently, have a fallback. Never send anyone your certificate file or its password, Gloxi included.

## What is the European Digital Identity Wallet (EUDI Wallet), and can I use it from a computer?

It is an app with which a person in the EU will be able to prove who they are and show documents. Using it is voluntary. Every EU country was due to offer a wallet by the end of 2026, but not all made it: in Spain it had not been launched for everyone as of December 2026. Large companies such as banks have to accept the wallet from about the end of 2027. From a computer it is meant to be used through the phone: the site shows a QR code, you scan it with the wallet and confirm on the phone. Vilna has no wallet program of its own, and logging in with a wallet has not been tested on Vilna yet.

## How do I see the welcome cards from the first login again?

Open "Welcome" in the list of programs. These are four short cards: where programs and files are, how the system can be taken back and where to ask for help. Skipped cards do not open by themselves again.

## How do I make the text and the pointer bigger: the "Big and simple" switch?

Open "Big and simple" in the list of programs and turn the switch on. Text and pointer get bigger, a double click gets more time, a held key repeats later and more slowly, scrollbars are always visible and the icons in Files get bigger. Turning it off puts your earlier settings back. What you changed yourself after turning it on stays. High contrast, screen magnifier and screen reader are turned on separately in the accessibility settings.
