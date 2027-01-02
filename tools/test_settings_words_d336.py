#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Everyday words of the Settings search in Polish, Catalan, German and French.

The words of obs/packages/vilna-branding/vilna-settings-words.toml are added
to the Keywords of the panel files by vilna-settings-words. These tests add
them to copies of the panel files of GNOME Settings shaped like the real
ones and search them the way GNOME Settings does: the query and every
keyword are normalized (NFKD), casefolded and stripped of combining marks,
the query is split on spaces, and every query word must be the start of a
keyword or occur in the panel name or description. Panel names, descriptions
and GNOME's own keywords in pl, ca, de and fr are those of GNOME Settings 51.

On a main without the new words of pl and ca and without de and fr, the
tests that need them are strict expected failures.

Run: python3 tools/test_settings_words_d336.py
"""

from __future__ import annotations

import configparser
import importlib.machinery
import importlib.util
import tomllib
import unicodedata
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "obs" / "packages" / "vilna-branding"
loader = importlib.machinery.SourceFileLoader(
    "settings_words_d336", str(PACKAGE / "vilna-settings-words")
)
module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(module)
WORDS = tomllib.loads((PACKAGE / "vilna-settings-words.toml").read_text(encoding="utf-8"))

NEW_LANGUAGES = ("pl", "ca", "de", "fr")
PANELS = (
    "wifi",
    "network",
    "bluetooth",
    "display",
    "power",
    "background",
    "universal-access",
    "mouse",
    "keyboard",
    "sound",
    "datetime",
    "region",
    "printers",
    "notifications",
    "privacy",
    "users",
    "applications",
)
# The [users] words belong to the panel file gnome-users-panel.desktop.

# Name, Comment and Keywords of the panel files of GNOME Settings 51, by language.
GNOME = {
    "wifi": {
        "pl": (
            "Wi-Fi",
            "Sterowanie sposobem łączenia z sieciami Wi-Fi",
            (
                "Sieć;Sieci;Bezprzewodowa;Wireless;Wi-Fi;Wifi;WLAN;IP;LAN;Kabel;DNS;Hotspot;"
                "Punkt;dostępowy;"
            ),
        ),
        "ca": (
            "Wi-Fi",
            "Controleu com us connecteu a les xarxes sense fil",
            "Xarxa;Sense fil;Wi-Fi;Wifi;IP;LAN;Banda ampla;DNS;punt d'accés Wi-Fi;",
        ),
        "de": (
            "WLAN",
            "Legt fest, wie mit Funknetzwerken verbunden wird",
            "Netzwerk;Drahtlos;WLAN;Wifi;IP;LAN;Breitband;Hotspot;DNS;",
        ),
        "fr": (
            "Wi-Fi",
            "Contrôler votre façon de vous connecter aux réseaux sans fil",
            "Réseau;Sans fil;Wi-Fi;Wifi;IP;LAN;Large bande;DNS;Hotspot;",
        ),
    },
    "network": {
        "pl": (
            "Sieć",
            "Sterowanie sposobem łączenia z Internetem",
            "Sieć;Sieci;IP;LAN;Kabel;Pośrednik;Proxy;WAN;Broadband;Modem;Bluetooth;vpn;DNS;",
        ),
        "ca": (
            "Xarxa",
            "Controleu com us connecteu a Internet",
            "Xarxa;IP;LAN;Servidor intermediari;WAN;Banda ampla;Mòdem;Bluetooth;vpn;DNS;",
        ),
        "de": (
            "Netzwerk",
            "Legt fest, wie mit dem Internet verbunden wird",
            "Netzwerk;LAN;IP;Proxy;WAN;Breitband;DSL;Modem;Bluetooth;VPN;Brücke;DNS;",
        ),
        "fr": (
            "Réseau",
            "Contrôler votre façon de vous connecter à Internet",
            "Réseau;IP;LAN;Mandataire;WAN;Large bande;Modem;Bluetooth;vpn;DNS;",
        ),
    },
    "bluetooth": {
        "pl": (
            "Bluetooth",
            "Włączanie Bluetooth i łączenie z urządzeniami",
            (
                "udostępnianie;udostępnij;udostępniaj;współdzielenie;wysyłanie;wyślij;odbieranie;"
                "odbierz;odbiór;przesyłanie;prześlij;pliki;bluetooth;obex;"
            ),
        ),
        "ca": (
            "Bluetooth",
            "Activeu i desactiveu el Bluetooth i connecteu els dispositius",
            "comparteix;compartició;bluetooth;obex;",
        ),
        "de": (
            "Bluetooth",
            "Schalten Sie Bluetooth an oder aus und verbinden Sie Ihre Geräte",
            "Freigabe;Bluetooth;obex;",
        ),
        "fr": (
            "Bluetooth",
            "Active/désactive le Bluetooth et connecte vos périphériques",
            "partage;partager;bluetooth;obex;",
        ),
    },
    "display": {
        "pl": (
            "Ekrany",
            "Nocne światło i wybór sposobu używania podłączonych monitorów i projektorów",
            (
                "Panel;Projektor;xrandr;Ekran;Wyświetlacz;Rozdzielczość;Odświeżanie;Monitor;"
                "Nocne;światło;Niebieski;Przesunięcie ku czerwieni;Poczerwienienie;Redshift;"
                "Kolory;Kolorów;Wschód;Zachód;słońca;Słońce;"
            ),
        ),
        "ca": (
            "Pantalles",
            "Utilitza la Llum nocturna i tria com utilitzar monitors i projectors connectats",
            (
                "Quadre;Projector;xrandr;Pantalla;Resolució;Refresca;Monitor;Nit;Llum;Blau;color;"
                "posta de sol;"
            ),
        ),
        "de": (
            "Bildschirme",
            (
                "Nachtmodus verwenden und festlegen, wie angeschlossene Monitore und Projektoren "
                "arbeiten"
            ),
            (
                "Panel;Projector;xrandr;Screen;Resolution;Refresh;Monitor;Night;Light;Blue;"
                "redshift;color;sunset;sunrise;Panel;Seitenfenster;Projektor;xrandr;Anzeige;"
                "Auflösung;Aktualisieren;Bildschirm;Monitor;Nacht;Licht;Tag;Blau;Rotverschiebung;"
                "Farbe;Sonnenuntergang;Sonnenaufgang;"
            ),
        ),
        "fr": (
            "Éc\u00adrans",
            (
                "Utiliser le mode nuit et choisir la façon dont seront utilisés les moniteurs et "
                "projecteurs"
            ),
            (
                "Panneau;Projecteur;xrandr;Écran;Définition;Résolution;Rafraîchissement;Moniteur;"
                "Nuit;Éclairage;Lumière;Bleue;Rouge;redshift;décalage;spectral;couleur;lever;"
                "coucher;soleil;"
            ),
        ),
    },
    "power": {
        "pl": (
            "Zasilanie",
            "Wyświetlanie stanu naładowania baterii i zmiana ustawień oszczędzania energii",
            (
                "Zasilanie;Energia;Prąd;Oszczędzanie;Uśpienie;Wstrzymanie;Hibernacja;Uśpij;"
                "Wyłącz;Wstrzymaj;Hibernuj;Akumulator;Bateria;Jasność;Przygaszenie;Wygaszenie;"
                "Monitor;DPMS;Bezczynność;Nieaktywność;Wi-Fi;Wifi;Bluetooth;Bezprzewodowe;"
                "Wireless;"
            ),
        ),
        "ca": (
            "Energia",
            "Visualitzeu l'estat de la bateria i canvieu els paràmetres d'estalvi d'energia",
            (
                "Energia;Baix consum;suspèn;Hibernació;Bateria;Brillantor;Atenuar;En blanc;"
                "Monitor;DPMS;Inactiu;Energia;"
            ),
        ),
        "de": (
            "Energie",
            "Den Status Ihres Akkus anzeigen und die Energiespareinstellungen ändern",
            (
                "Energie;Schlafmodus;Bereitschaft;Ruhezustand;Akku;Helligkeit;Abdunkeln;"
                "Abschalten;Bildschirm;DPMS;Energie;Einschaltknopf;"
            ),
        ),
        "fr": (
            "Énergie",
            (
                "S’informer sur l’état de la batterie et modifier les paramètres d’économie "
                "d’énergie"
            ),
            (
                "Énergie;Alimentation;Veille;Suspension;Hibernation;Batterie;Luminosité;"
                "Assombrir;Noir;Écran;DPMS;Inactif;"
            ),
        ),
    },
    "background": {
        "pl": (
            "Wygląd",
            "Zmiana obrazu tła i kolorów interfejsu",
            "Tło;Tapeta;Ekran;Wyświetlacz;Pulpit;Styl;Jasny;Ciemny;Tryb;Wygląd;",
        ),
        "ca": (
            "Aparença",
            "Canvieu la imatge de fons o els colors de la interfície",
            "Fons;Fons de pantalla;Pantalla;Escriptori;Estil;Clar;Fosc;Aparença;",
        ),
        "de": (
            "Erscheinungsbild",
            "Hintergrundbild oder die Farben der Anwendungsoberflächen ändern",
            (
                "Background;Wallpaper;Screen;Desktop;Style;Light;Dark;Appearance;Hintergrund;"
                "Hintergrundbild;Bildschirm;Schreibtisch;Stil;Hell;Dunkel;Erscheinungsbild;"
            ),
        ),
        "fr": (
            "Apparence",
            "Changer votre image d’arrière-plan ou les couleurs de l’interface utilisateur",
            "Arrière-plan;Papier peint;Écran;Bureau;Style;Clair;Sombre;Apparence;",
        ),
    },
    "universal-access": {
        "pl": (
            "Ułatwienia dostępu",
            "Ułatwienia widzenia, słyszenia, pisania oraz wskazywania i klikania",
            (
                "Klawiatura;Mysz;Myszka;a11y;Dostępność;Uniwersalny;dostęp;Kontrast;Kursor;"
                "Wskaźnik;Dźwięk;Przybliżanie;Powiększanie;Lupa;Zoom;Czytnik;ekranowy;ekranu;"
                "duży;wysoki;wielki;tekst;text;większy;zwiększ;powiększ;czcionka;font;rozmiar;"
                "wielkość;AccessX;Trwałe;Lepkie;Klawisze;Powolne;Odskakujące;Odbijające;Myszy;"
                "Podwójne;Dwukrotne;kliknięcie;Opóźnienie;Prędkość;Szybkość;Wspomaganie;Asysta;"
                "Powtarzanie;Miganie;znajdź;wyszukaj;pokaż;wzrok;wizualne;słuch;dźwięk;audio;"
                "pisanie;klikanie;animacje;wzmocnienie;powiększenie;lupa;"
            ),
        ),
        "ca": (
            "Accessibilitat",
            "Feu més fàcil veure, sentir, teclejar, apuntar i fer clic",
            (
                "Teclat;ratolí;a11y;accessibilitat;accés universal;contrast;cursor;so;zoom;"
                "pantalla;lector;gran;alt;ample;text;tipus de lletra;mida;AccessX;adhesiu;"
                "-tecles;lent;rebot;ratolí;doble;clic;retard;velocitat;assistència;repetició;"
                "parpelleig;punter;cercar;ubicar;visual;audició;àudio;escriptura;animacions;"
                "sobreamplificació;magnificació;magnificador;"
            ),
        ),
        "de": (
            "Barrierefreiheit",
            "Sehen, Hören, Tastatur benutzen, Zeigen und Klicken erleichtern",
            (
                "Keyboard;Tastatur;Maus;Cursor;Barrierefreiheit;Bedienungshilfe;Allgemein;"
                "Kontrast;Zeiger;Klang;Ton;Audio;Zoom;Vergrößern;Bildschirm;Bildschirmleser;groß;"
                "Text;Schrift;Größe;AccessX;Klebrige Tasten;Tasten;Langsam;Springende Tasten;"
                "Tastaturmaus;Doppelklick;Klick;Verzögerung;Geschwindigkeit;Assistent;"
                "Wiederholen;Blinken;Zeiger;finden;visuell;Hören;Audio;Tippen;Eingabe;"
                "Animationen;Übersteuerung;Vergrößerung;Lupe;Einrastfunktion;"
            ),
        ),
        "fr": (
            "Accessibilité",
            "Faciliter la vision, l’écoute, la saisie, la sélection et le clic",
            (
                "clavier;souris;lien;accessibilité;accès;universel;contraste;curseur;son;zoom;"
                "lecteur;écran;grand;haut;élevé;large;texte;police;taille;accessx;rémanentes;"
                "touches;lent;rebond;souris;double;clic;délai;vitesse;assistance;répétition;"
                "clignotement;pointeur;rechercher;trouver;visuel;écoute;audio;frappe;animations;"
                "suramplification;agrandir;loupe;agrandissement"
            ),
        ),
    },
    "mouse": {
        "pl": (
            "Mysz i panel dotykowy",
            (
                "Zmiana wrażliwości myszy i panelu dotykowego oraz wybór trybu praworęcznego lub "
                "leworęcznego"
            ),
            (
                "Trackpad;Gładzik;Kursor;Wskaźnik;Wskazywanie;Kliknięcie;Puknięcie;Stuknięcie;"
                "Pacnięcie;Podwójne;Przycisk;Trackball;Touchpad;Przewijanie;"
            ),
        ),
        "ca": (
            "Ratolí i ratolí tàctil",
            (
                "Canvieu la sensibilitat del ratolí i del ratolí tàctil i seleccioneu l'ús per "
                "dretans o esquerrans"
            ),
            "Ratolí tàctil;Punter;Clic;Toc;Doble;Botó;Ratolí de bola;Desplaça;",
        ),
        "de": (
            "Maus und Tastfeld",
            (
                "Die Empfindlichkeit Ihrer Maus oder Ihres Tastfelds ändern und für Rechts- oder "
                "Linkshänder einstellen"
            ),
            "Trackpad;Zeiger;Mauszeiger;Klick;Doppelklick;Maustaste;Trackball;Bildlauf;",
        ),
        "fr": (
            "Sou\u00adris et pavé tac\u00adtile",
            "Modifier la sensibilité du pavé tactile et choisir entre droitier ou gaucher",
            "Pavé;Tactile;Pointeur;Clic;Frappe;Double;Bouton;Boule;Défilement;",
        ),
    },
    "keyboard": {
        "pl": (
            "Klawiatura",
            (
                "Zmiana skrótów klawiszowych oraz ustawianie preferencji pisania, układów "
                "klawiatury i źródeł wprowadzania"
            ),
            (
                "Skrót;Skróty;Obszar;roboczy;Okno;Zmień;rozmiar;Zmiana;rozmiaru;Powiększanie;"
                "Przybliżanie;Zoom;Kontrast;Źródło;wprowadzania;Blokada;Zablokuj;Głośność;Hotkey;"
                "Compose;Znak;Znaki;Znaków;"
            ),
        ),
        "ca": (
            "Teclat",
            (
                "Canvieu les dreceres de teclat i establiu les vostres preferències "
                "d'escriptura, disposicions de teclat i fonts d'entrada"
            ),
            (
                "Drecera;Espai de treball;Finestra;Canvia la mida;Amplia;Contrast;Entrada;Font;"
                "Bloqueig;Volum;Tecla d'accés;Redacta;Caràcter;"
            ),
        ),
        "de": (
            "Tastatur",
            (
                "Tastenkürzel ändern sowie individuelle Tastaturbelegungen, Tastaturlayouts und "
                "Eingabequellen einstellen"
            ),
            (
                "Shortcut;Workspace;Window;Resize;Zoom;Contrast;Input;Source;Lock;Volume;Hotkey;"
                "Compose;Character;Kürzel;Arbeitsfläche;Fenster;Vergrößern;Verkleinern;Kontrast;"
                "Eingabe;Quelle;Sperren;Lautstärke;Tastenkürzel;Zeichen;"
            ),
        ),
        "fr": (
            "Clavier",
            (
                "Modifier les raccourcis clavier et définir vos préférences de saisie, "
                "dispositions de clavier et sources de saisie"
            ),
            (
                "Raccourci;Espace de travail;Fenêtre;Redimensionner;Zoom;Contraste;Saisie;Source;"
                "Verrouiller;Verrouillage;Volume;Raccourci clavier;Compose;Caractère;"
            ),
        ),
    },
    "sound": {
        "pl": (
            "Dźwięk",
            "Zmiana poziomu głośności, wejść i wyjść dźwięku oraz zdarzeń dźwiękowych",
            (
                "Karta;Mikrofon;Głośność;Oddalenie;Przenikanie;Zanikanie;Balans;Bluetooth;"
                "Headset;Słuchawki;Głośniki;Audio;Wyjście;Wejście;Efekty;Alarmy;Odtwarzanie;"
                "Nagrywanie;Mono;Stereo;Surround;Dookolny;PCM;S/PDIF;HDMI;DTS;Dolby;Digital;"
            ),
        ),
        "ca": (
            "So",
            "Canvieu els nivells de so, les entrades, les sortides i les alertes sonores",
            "Targeta;Micròfon;Volum;Esvair;Balanç;Bluetooth;Auriculars;Àudio;Sortida;Entrada;",
        ),
        "de": (
            "Audio",
            "Lautstärke, Ein- und Ausgabequellen und Alarmtöne einstellen",
            (
                "Karte;Mikrofon;Lautstärkeregler;Lautstärke;Ausblenden;Balance;Bluetooth;Headset;"
                "Audio;Eingang;Ausgang;"
            ),
        ),
        "fr": (
            "Son",
            "Modifier les volumes sonores, les saisies, les sorties et les alertes sonores",
            "Carte;Microphone;Volume;Fondu;Balance;Bluetooth;Casque;Audio;Entrée;Sortie;",
        ),
    },
    "datetime": {
        "pl": (
            "Data i czas",
            "Zmiana daty i czasu, w tym strefy czasowej",
            "Zegar;Strefa;Czasowa;Położenie;Miejsce;Lokacja;Miasto;Państwo;Kraj;NTP;Czas;",
        ),
        "ca": (
            "Data i hora",
            "Canvieu la data i l'hora, incloent-hi el fus horari",
            "Rellotge;Fus horari;Ubicació;",
        ),
        "de": (
            "Datum und Zeit",
            "Das Datum, die Zeit und die Zeitzone ändern",
            "Uhr;Zeitzone;Ort;",
        ),
        "fr": (
            "Date et heure",
            "Changer la date, l’heure et le fuseau horaire",
            "Horloge;Fuseau horaire;Emplacement;",
        ),
    },
    "region": {
        "pl": (
            "Region i język",
            "Wybierz język wyświetlania i formaty",
            "Język;Dialekt;Układ;Layout;Klawiatura;Wprowadzanie;Wejście;Pisanie;",
        ),
        "ca": (
            "Regió i idioma",
            "Seleccioneu l'idioma a mostrar i els formats",
            "Idioma;Disposició;Teclat;Entrada;",
        ),
        "de": (
            "Region und Sprache",
            "Wählen Sie Ihre Sprache und Formate",
            "Sprache;Belegung;Tastatur;Eingabe;",
        ),
        "fr": (
            "Pays et langue",
            "Sélectionner votre langue et vos formats d’affichage",
            "Langue;Disposition;Clavier;Saisie;",
        ),
    },
    "printers": {
        "pl": (
            "Drukarki",
            "Dodawanie drukarek, wyświetlanie zadań drukowania i ustalanie sposobu drukowania",
            "Drukarka;Kolejka;Drukowanie;Papier;Atrament;Tusz;Toner;CUPS;IPP;",
        ),
        "ca": (
            "Impressores",
            "Afegiu impressores, visualitzeu tasques d'impressió i decidiu com voleu imprimir",
            "Impressora;Cua;Imprimir;Paper;Tinta;Tòner;",
        ),
        "de": (
            "Drucker",
            (
                "Drucker hinzufügen, Druckeraufgaben anzeigen und entscheiden, wie Sie drucken "
                "möchten"
            ),
            "Drucker;Warteschlange;Drucken;Papier;Tinte;Toner;Tintenpatrone;",
        ),
        "fr": (
            "Imprimantes",
            ("Ajouter des imprimantes, afficher les tâches et décider quand vous voulez imprimer"),
            "Imprimante;File;Queue;Impression;Papier;Encre;Toner;",
        ),
    },
    "notifications": {
        "pl": (
            "Powiadomienia",
            "Sterowanie wyświetlaniem powiadomień i ich treści",
            (
                "Powiadomienia;Notyfikacje;Baner;Banner;Wiadomość;Komunikat;Obszar;Tacka;Tray;"
                "Zasobnik;Wyskakujące;Popup;Pop-up;"
            ),
        ),
        "ca": (
            "Notificacions",
            "Controleu quines notificacions es mostren i què mostren",
            "Notificacions;Bàner;Missatge;Safata;Emergent;",
        ),
        "de": (
            "Benachrichtigungen",
            "Legt fest, wie Nachrichten angezeigt werden und was diese anzeigen",
            "Benachrichtigungen;Banner;Nachricht;Popup;",
        ),
        "fr": (
            "Notifications",
            "Contrôler quelles notifications s’affichent et leur contenu",
            "Notifications;Messages surgissants;Bannières;Message;Tiroir;Popup;",
        ),
    },
    "privacy": {
        "pl": (
            "Prywatność i bezpieczeństwo",
            "Sterowanie dostępem do Twoich danych i sprzętu oraz zabezpieczeń urządzenia",
            (
                "Prywatność;Ekran;Blokada;Zablokuj;Prywatne;Użycie;Używane;Ostatnie;Ostatnio;"
                "Historia;Pliki;Plików;Tymczasowe;Tmp;Kosz;Śmietnik;Czyszczenie;Wyczyść;"
                "Przeczyść;Usuwanie;Usuń;Kasowanie;Skasuj;Kasuj;Zachowywanie;Zachowaj;"
                "Diagnostyka;Awaria;Awarie;Crash;Krasz;Kresz;Położenie;geograficzne;Miejsce;"
                "Lokalizacja;Lokacja;Geolokalizacja;GPS;GNSS;GLONASS;Galileo;IRNSS;BDS;BeiDou;"
                "GeoClue;geocode;Aparat;Kamera;Zdjęcia;Fotografie;Filmy;Wideo;Video;Nagrania;"
                "Kamerka;Webcam;Łebkam;Nagrywanie;Nagraj;Zabezpieczenia;Bezpieczeństwo;"
                "Oprogramowanie sprzętowe;Firmware;Firmłer;Thunderbolt;"
            ),
        ),
        "ca": (
            "Privacitat i seguretat",
            "Control de l'accés a les dades, maquinari i seguretat del dispositiu",
            (
                "Privadesa;Pantalla;Bloqueig;Privat;Ús;Recent;Història;Fitxers;Temporal;Tmp;"
                "Brossa;Purga;Mantenir;Diagnòstics;Errada;Ubicació;GPS;Càmera;Fotos;Vídeo;"
                "Càmera web;Enregistrament;Seguretat;Microprogramari;Thunderbolt;"
            ),
        ),
        "de": (
            "Datenschutz und Sicherheit",
            "Zugriff auf Ihre Daten und die Hardware, sowie die Gerätesicherheit regeln",
            (
                "Datenschutz;Bildschirm;sperren;privat;Verwendung;kürzlich;Verlauf;Dateien;"
                "temporär;Tmp;Papierkorb;bereinigen;behalten;Diagnosen;Absturz;Ort;GPS;Kamera;"
                "Fotos;Video;Webcam;Mikrofon;aufnehmen;Sicherheit;Firmware;Thunderbolt;"
            ),
        ),
        "fr": (
            "Vie privée et sécurité",
            "Contrôler l’accès aux données et au matériel, et la sécurité de l’appareil",
            (
                "vie privée;écran;verrouillage;utilisation;récent;historique;fichiers;"
                "temporaires;tmp;corbeille;purger;retenir;diagnostiques;crash;plantage;"
                "emplacement;gps;caméra;photos;vidéos;webcam;enregistrement;sécurité;"
                "micro-logiciel;micro-programme;thunderbolt;"
            ),
        ),
    },
    "system": {
        "pl": (
            "System",
            "Ustawienia języka i czasu, informacje o komputerze",
            (
                "urządzenie;system;informacje;szczegóły;nazwa;komputera;hosta;hostname;pamięć;"
                "procesor;grafika;karta;graficzna;wersja;oprogramowanie;software;system;"
                "operacyjny;os;model;język;region;kraj;państwo;formaty;liczby;jednostki;zegar;"
                "czas;godzina;strefa;czasowa;data;położenie;lokacja;lokalizacja;zdalny;pulpit;"
                "remote;desktop;rdp;vnc;ssh;"
            ),
        ),
        "ca": (
            "Sistema",
            "Paràmetres d'idioma i hora, informació del sistema",
            (
                "dispositiu;sistema;informació;detalls;amfitrió;memòria;processador;versió;"
                "programari;operatiu;so;model;idioma;regió;país;formats;nombres;unitats;rellotge;"
                "fus horari;data;ubicació;remot;escriptori;rdp;vnc;"
            ),
        ),
        "de": (
            "System",
            "Sprachen- und Zeiteinstellungen, Systeminformationen",
            (
                "device;system;information;details;hostname;memory;processor;version;software;"
                "operating;os;model;language;region;country;formats;numbers;units;clock;timezone;"
                "date;location;remote;desktop;rdp;vnc;ssh;Gerät;Rechnername;Speicher;Prozessor;"
                "Anwendung;Betriebssystem;Modell;Sprache;Region;Land;Formate;Zahlen;Einheiten;"
                "Uhr;Zeitzone;Datum;Ort;entfernt;"
            ),
        ),
        "fr": (
            "Système",
            "Paramètres de langue et d’heure, informations système",
            (
                "appareil;périphérique;système;informations;détails;nom d’hôte;mémoire;"
                "processeur;version;logiciel;exploitation;modèle;langue;région;pays;formats;"
                "nombres;unités;horloge;fuseau horaire;date;emplacement;distant;bureau;rdp;vnc;"
            ),
        ),
    },
    "applications": {
        "pl": (
            "Aplikacje",
            "Sterowanie różnymi uprawnieniami i ustawieniami aplikacji",
            (
                "programy;aplikacje;apki;flatpak;uprawnienia;domyślne;preferowane;nośniki;"
                "automatyczne;uruchamianie;autorun;cd;dvd;usb;dźwięk;audio;wideo;video;płyta;"
                "dysk;wymienny;urządzenia;systemowe;"
            ),
        ),
        "ca": (
            "Aplicacions",
            "Controla diversos permisos i paràmetres d'aplicació",
            (
                "aplicació;flatpak;permisos;paràmetre;predeterminat;preferit;mitjans;"
                "execució automàtica;cd;dvd;usb;àudio;vídeo;disc;extraïble;dispositiu;sistema;"
            ),
        ),
        "de": (
            "Anwendungen",
            "Legt verschiedene Anwendungs-Berechtigungen und Einstellungen fest",
            (
                "application;flatpak;permission;setting;default;preferred;media;autorun;cd;dvd;"
                "usb;audio;video;disc;removable;device;system;Anwendung;Flatpak;Berechtigung;"
                "Einstellung;Vorgabe;Standard;bevorzugt;Medien;Autostart;CD;DVD;USB;Audio;Video;"
                "Disc;Entfernbar;Gerät;System;"
            ),
        ),
        "fr": (
            "Applications",
            "Contrôle diverses permissions et réglages d’application",
            (
                "application;flatpak;permission;paramètre;par défaut;préférée;média;"
                "exécution automatique;cd;dvd;usb;audio;vidéo;disque;amovible;périphérique;"
                "système;"
            ),
        ),
    },
    "about": {
        "pl": (
            "Informacje",
            "Wyświetlanie informacji o systemie",
            (
                "urządzenie;system;informacje;nazwa;komputera;hosta;hostname;pamięć;procesor;"
                "grafika;karta;graficzna;wersja;domyślne;programy;aplikacje;preferowane;cd;dvd;"
                "usb;dźwięk;audio;wideo;video;płyta;dysk;wymienny;nośnik;automatyczne;"
                "uruchamianie;szczegóły;winver;ośrodek informacji;"
            ),
        ),
        "ca": (
            "Quant a",
            "Visualitzeu informació sobre el sistema",
            (
                "dispositiu;sistema;informació;amfitrió;memòria;processador;versió;per defecte;"
                "aplicació;preferit;cd;dvd;usb;àudio;vídeo;disc;extraïble;medis;autorun;winver;"
            ),
        ),
        "de": (
            "Info",
            "Informationen über Ihr System anzeigen",
            (
                "Gerät;System;Information;Rechnername;Speicher;Arbeitsspeicher;Prozessor;Version;"
                "Vorgabe;Anwendung;Ersatz;bevorzugt;CD;DVD;USB;Audio;Video;Medien;Wechsel;Medien;"
                "Autostart;winver;"
            ),
        ),
        "fr": (
            "À propos",
            "Afficher les informations à propos de votre système",
            (
                "appareil;système;informations;nom de l’hôte;mémoire;processeur;version;"
                "par défaut;application;préférée;cd;dvd;usb;audio;vidéo;disque;amovible;"
                "périphérique;exécution automatique;winver"
            ),
        ),
    },
    "wwan": {
        "pl": (
            "Sieć komórkowa",
            "Konfiguracja połączeń telefonicznych i komórkowych",
            "komórkowa;komórka;wwan;telefon;telefonia;sim;pin;puk;mobilna;",
        ),
        "ca": (
            "Xarxa mòbil",
            "Configura les connexions de dades de telefonia i mòbils",
            "cel·lular;wwan;telefonia;sim;mòbil;",
        ),
        "de": (
            "Mobiles Netzwerk",
            "Telefonie und mobile Datenverbindungen einrichten",
            (
                "cellular;wwan;telephony;sim;mobile;Funknetzwerk;Mobilfunk;Weitverkehrsfunk;"
                "Telefonie;"
            ),
        ),
        "fr": (
            "Réseau mobile",
            "Configurer la téléphonie et les connexions de données mobiles",
            "cellulaire;wwan;téléphonie;sim;mobile;",
        ),
    },
    "multitasking": {
        "pl": (
            "Wielozadaniowość",
            "Zarządzanie preferencjami efektywności i wielozadaniowości",
            (
                "Wielozadaniowość;Multitasking;Efektywność;Produktywność;Dostosuj;Dostosowanie;"
                "Pulpit;Desktop;Aktywny;róg;Gorący;róg;Obszary robocze;"
            ),
        ),
        "ca": (
            "Multitasca",
            "Gestiona les preferències de productivitat i multitasca",
            (
                "Multitasca;Productivitat;Personalitza;Escriptori;Cantonada activa;"
                "Espais de treball;"
            ),
        ),
        "de": (
            "Multitasking",
            "Einstellungen für Produktivität und Multitasking verwalten",
            (
                "Multitasking;Multitask;Productivity;Customize;Desktop;Hot;Corner;Workspaces;"
                "Produktivität;Bearbeiten;Schreibtisch;Funktionale;Ecke;Arbeitsumgebungen;"
            ),
        ),
        "fr": (
            "Multi-tâches",
            "Gérer les préférences de productivité et du multi-tâches",
            "Multi-tâches;Productivité;Personnalisation;Bureau;Coin;Actif;Espaces de travail;",
        ),
    },
    "search": {
        "pl": (
            "Wyszukaj",
            "Kontroluj, które aplikacje wyświetlają wyniki wyszukiwania na ekranie podglądu",
            (
                "Wyszukiwanie;Znajdź;Szukaj;Wyszukaj;Wyszukanie;Poszukaj;Indeksowanie;Index;"
                "Ukryj;Ukrywanie;Prywatność;Wyniki;"
            ),
        ),
        "ca": (
            "Cerca",
            (
                "Controleu quines aplicacions mostren resultats de cerca a la vista general "
                "d'activitats"
            ),
            "Cerca;Troba;Índex;Oculta;Privacitat;Resultats;",
        ),
        "de": (
            "Suchen",
            ("Legt fest, welche Anwendungen Suchergebnisse in der Aktivitätenübersicht anzeigen"),
            "Suchen;Finden;Index;Verbergen;Privatsphäre;Ergebnisse;Datenschutz;",
        ),
        "fr": (
            "Recherche",
            (
                "Contrôler quelles applications affichent les résultats d’une recherche dans la "
                "vue d’ensemble des activités"
            ),
            "Rechercher;Recherche;Index;Masquer;Confidentialité;Privé;Résultats;",
        ),
    },
    "sharing": {
        "pl": (
            "Udostępnianie",
            "Steruj z czym się dzielisz z innymi",
            (
                "udostępnianie;współdzielenie;uwspólnianie;uwspólniaj;share;sharing;komputer;"
                "host;nazwa;multimedia;media;dźwięk;audio;wideo;obraz;video;zdjęcia;filmy;serwer;"
                "renderer;"
            ),
        ),
        "ca": (
            "Compartició",
            "Controleu què voleu compartir amb els altres",
            (
                "comparteix;compartició;ssh;amfitrió;nom;remot;escriptori;multimèdia;àudio;vídeo;"
                "imatges;fotografies;pel·lícules;servidor;renderitzar;"
            ),
        ),
        "de": (
            "Freigabe",
            "Legt fest, was Sie für Andere freigeben möchten",
            (
                "share;sharing;host;name;media;audio;video;pictures;photos;movies;server;"
                "renderer;Freigabe;freigeben;Rechner;Name;Arbeitsumgebung;Umgebung;Medien;Audio;"
                "Video;Bilder;Fotos;Filme;Server;"
            ),
        ),
        "fr": (
            "Partage",
            "Contrôler ce que vous souhaitez partager avec les autres",
            (
                "partage;partager;hôte;nom;média;audio;vidéo;images;photos;film;serveur;"
                "moteur de rendu;"
            ),
        ),
    },
    "wellbeing": {
        "pl": (
            "Zdrowie",
            "Sprawdzanie i ograniczanie czasu spędzanego przy ekranie komputera",
            (
                "Zdrowie;Dobrostan;Dobre samopoczucie;Wellbeing;Cyfrowa;Równowaga;"
                "Czas przy ekranie;Screen Time;Przerwy;Breaks;Przypomnienia o przerwach;"
                "Break Reminders;Przerwy dla zdrowia;Health Breaks;Dzienne użycie;Daily Usage;"
                "Ograniczenia czasu korzystania z ekranu;Ograniczenie czasu korzystania z ekranu;"
                "Screen Limits;Usage Limit;"
            ),
        ),
        "ca": (
            "Benestar",
            "Reviseu i limiteu la quantitat de temps que passeu a la pantalla de l'ordinador",
            (
                "Benestar;Temps de pantalla;Descans;Recordatoris de descans;Descans per la salut;"
                "Ús diari;Limita el temps de pantalla;Límits d'ús;"
            ),
        ),
        "de": (
            "Gesundheit",
            "Prüfen und beschränken Sie die Zeit, die Sie vor dem Bildschirm verbringen",
            "Gesundheit;Wohlbefinden;Bildschirmzeit;Pause;Pausen;Einschränkung;",
        ),
        "fr": (
            "Bien-être",
            "Passer en revue et limiter la durée passée devant l’écran",
            (
                "bien-être;temps d’écran;pause;rappel de pause;pause santé;santé;"
                "utilisation quotidienne;utilisation journalière;limitation de l’écran;"
                "limitation d’utilisation;"
            ),
        ),
    },
    "wacom": {
        "pl": (
            "Tablety graficzne",
            (
                "Ustawienie mapowania przycisków i dostosowanie wrażliwości rysika dla tabletów "
                "graficznych"
            ),
            "Tablet;Graficzny;Rysunkowy;Wacom;Rysik;Stylus;Gumka;Mysz;Myszka;",
        ),
        "ca": (
            "Tauletes gràfiques",
            (
                "Establiu el mapa de botons i ajusteu la sensibilitat de l'estilogràfica per a "
                "tauletes gràfiques"
            ),
            "Tauleta gràfica;Wacom;Estilogràfica;Esborrador;Ratolí;",
        ),
        "de": (
            "Grafiktabletts",
            (
                "Knopfzuordnung einstellen und die Empfindlichkeit des Stiftes für "
                "Grafiktabletts einstellen"
            ),
            "Tablett;Grafiktablett;Wacom;Stylus;Radiergummi;Maus;",
        ),
        "fr": (
            "Tablettes graphiques",
            ("Associer les boutons et ajuster la sensibilité du stylet des tablettes graphiques"),
            "Tablette;Wacom;Stylet;Gomme;Souris;",
        ),
    },
}

# Everyday queries and the panel each one should find (possibly among others).
QUERIES: dict[str, list[tuple[str, str]]] = {
    "pl": [
        ("lapac wifi", "wifi"),
        ("haslo", "users"),
        ("gladzik", "mouse"),
        ("glosnosc", "sound"),
        ("jasnosc", "power"),
        ("drugi ekran", "display"),
        ("zmienic tapete", "background"),
        ("klawiatura", "keyboard"),
        ("drukarka", "printers"),
        ("powiadomienia", "notifications"),
        ("prywatnosc", "privacy"),
        ("skaner", "printers"),
        ("lupa", "universal-access"),
        ("strefa czasowa", "datetime"),
        ("jezyk", "region"),
        ("bluetooth glosnik", "bluetooth"),
        ("kabel sieciowy", "network"),
        ("domyslne aplikacje", "applications"),
    ],
    "ca": [
        ("clau de la wifi", "wifi"),
        ("rúter", "wifi"),
        ("cascos bluetooth", "bluetooth"),
        ("segona pantalla", "display"),
        ("la bateria dura poc", "power"),
        ("fons d'escriptori", "background"),
        ("lupa", "universal-access"),
        ("esquerrans", "mouse"),
        ("teclat", "keyboard"),
        ("volum", "sound"),
        ("data i hora", "datetime"),
        ("idioma", "region"),
        ("escàner", "printers"),
        ("notificacions", "notifications"),
        ("privadesa", "privacy"),
        ("usuaris", "users"),
        ("aplicacions predeterminades", "applications"),
        ("cable de xarxa", "network"),
    ],
    "de": [
        ("wlan geht nicht", "wifi"),
        ("wlan-passwort", "wifi"),
        ("netzwerkkabel", "network"),
        ("bluetooth kopfhörer", "bluetooth"),
        ("zweiter bildschirm", "display"),
        ("akku leer", "power"),
        ("hintergrundbild", "background"),
        ("schrift zu klein", "universal-access"),
        ("maus zu schnell", "mouse"),
        ("tastaturlayout", "keyboard"),
        ("kein ton", "sound"),
        ("falsche uhrzeit", "datetime"),
        ("sprache ändern", "region"),
        ("drucker druckt nicht", "printers"),
        ("nicht stören", "notifications"),
        ("bildschirmsperre", "privacy"),
        ("passwort ändern", "users"),
        ("standardbrowser", "applications"),
    ],
    "fr": [
        ("pas de wifi", "wifi"),
        ("box internet", "wifi"),
        ("câble réseau", "network"),
        ("casque bluetooth", "bluetooth"),
        ("deuxième écran", "display"),
        ("luminosité", "power"),
        ("fond d'écran", "background"),
        ("loupe", "universal-access"),
        ("pavé tactile", "mouse"),
        ("clavier", "keyboard"),
        ("pas de son", "sound"),
        ("mauvaise heure", "datetime"),
        ("changer la langue", "region"),
        ("imprimante", "printers"),
        ("ne pas déranger", "notifications"),
        ("vie privée", "privacy"),
        ("mot de passe", "users"),
        ("navigateur par défaut", "applications"),
    ],
}


def fold(text: str) -> str:
    """Like cc_util_normalize_casefold_and_unaccent of GNOME Settings."""
    decomposed = unicodedata.normalize("NFKD", text)
    folded = decomposed.casefold()
    return "".join(ch for ch in folded if not unicodedata.combining(ch) and ch != "\u00ad")


def desktop(panel: str, lang: str) -> str:
    name, comment, keywords = GNOME.get(panel, {}).get(lang, (panel, "", ""))
    return (
        "[Desktop Entry]\n"
        f"Name={panel}\n"
        f"Name[{lang}]={name}\n"
        f"Comment[{lang}]={comment}\n"
        f"Keywords[{lang}]={keywords}\n"
        "Keywords=;\n"
    )


def localized(text: str, key: str, lang: str) -> str:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    parser.read_string(text)
    entry = parser["Desktop Entry"]
    return entry.get(f"{key}[{lang}]", entry.get(key, ""))


class Search:
    """The panels as Settings sees them in one language."""

    def __init__(self, lang: str) -> None:
        self.lang = lang
        self.panels = {}
        for panel in GNOME:
            # The words of [users] would go to gnome-users-panel.desktop.
            text = module.add_words(desktop(panel, lang), WORDS.get(panel, {}))
            self._add(panel, text)
        if "users" not in GNOME:
            # GNOME Settings 51 has no gnome-users-panel.desktop; the words of
            # [users] are checked on a panel file of their own.
            text = module.add_words(desktop("users", lang), WORDS.get("users", {}))
            self._add("users", text)

    def _add(self, panel: str, text: str) -> None:
        keywords = localized(text, "Keywords", self.lang)
        self.panels[panel] = (
            [fold(word) for word in keywords.split(";") if word.strip()],
            fold(localized(text, "Name", self.lang)),
            fold(localized(text, "Comment", self.lang)),
        )

    def find(self, query: str) -> list[str]:
        words = [word for word in fold(query).strip().split(" ") if word]
        found = []
        for panel, (keywords, name, comment) in self.panels.items():
            if all(
                any(keyword.startswith(word) for keyword in keywords)
                or word in name
                or word in comment
                for word in words
            ):
                found.append(panel)
        return found


def missing_languages() -> list[str]:
    """Languages of NEW_LANGUAGES that no panel has yet."""
    have = {lang for words in WORDS.values() for lang in words}
    return [lang for lang in NEW_LANGUAGES if lang not in have]


NEEDS_WORDS = bool(missing_languages()) or not all(
    "de" in words and "fr" in words for words in WORDS.values()
)


def needs_new_words(test):
    return unittest.expectedFailure(test) if NEEDS_WORDS else test


class SettingsWordsNewLanguages(unittest.TestCase):
    def test_every_panel_is_listed(self) -> None:
        self.assertEqual(set(WORDS), set(PANELS))

    @needs_new_words
    def test_every_panel_has_words_in_each_language(self) -> None:
        for panel in PANELS:
            for lang in NEW_LANGUAGES:
                with self.subTest(panel=panel, lang=lang):
                    self.assertTrue(WORDS[panel].get(lang), f"{panel}: no {lang} words")

    def test_no_empty_words_and_no_duplicates(self) -> None:
        for panel in PANELS:
            for lang in NEW_LANGUAGES:
                phrases = WORDS[panel].get(lang, [])
                with self.subTest(panel=panel, lang=lang):
                    folded = [fold(phrase) for phrase in phrases]
                    self.assertEqual(len(folded), len(set(folded)), phrases)
                    for phrase in phrases:
                        self.assertTrue(phrase.strip(), "empty phrase")
                        self.assertEqual(phrase, phrase.strip())
                        self.assertEqual(phrase, " ".join(phrase.split()))
                        self.assertFalse(set(phrase) & set(";\\\n"), phrase)

    def test_a_phrase_belongs_to_one_panel(self) -> None:
        # "internet" names both wifi and network in uk, es and en too.
        allowed = {"internet"}
        for lang in NEW_LANGUAGES:
            owners: dict[str, set[str]] = {}
            for panel in PANELS:
                for phrase in WORDS[panel].get(lang, []):
                    owners.setdefault(fold(phrase), set()).add(panel)
            shared = {
                phrase: sorted(panels)
                for phrase, panels in owners.items()
                if len(panels) > 1 and phrase not in allowed
            }
            with self.subTest(lang=lang):
                self.assertEqual(shared, {})

    def test_words_reach_the_keywords_of_their_language(self) -> None:
        for lang in NEW_LANGUAGES:
            search = Search(lang)
            for panel in PANELS:
                keywords = search.panels[panel][0]
                for word in module.split(WORDS[panel].get(lang, [])):
                    with self.subTest(panel=panel, lang=lang, word=word):
                        self.assertIn(fold(word), keywords)

    @needs_new_words
    def test_everyday_queries_find_their_panel(self) -> None:
        for lang in NEW_LANGUAGES:
            self.assertGreaterEqual(len(QUERIES[lang]), 10)
            search = Search(lang)
            for query, panel in QUERIES[lang]:
                with self.subTest(lang=lang, query=query):
                    self.assertIn(panel, search.find(query))

    @needs_new_words
    def test_queries_without_diacritics_find_their_panel(self) -> None:
        # Settings strips accents, so "ecran" finds "écran". Letters that do
        # not decompose, such as Polish "ł", need their own spelling.
        for lang in NEW_LANGUAGES:
            search = Search(lang)
            for query, panel in QUERIES[lang]:
                plain = fold(query)
                with self.subTest(lang=lang, query=plain):
                    self.assertIn(panel, search.find(plain))

    def test_folding_keeps_letters_that_do_not_decompose(self) -> None:
        self.assertEqual(fold("Écran"), "ecran")
        self.assertEqual(fold("Hasło"), "hasło")
        self.assertEqual(fold("Straße"), "strasse")


if __name__ == "__main__":
    unittest.main()
