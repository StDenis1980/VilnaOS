/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Vilna: privacy marks in plain words from Flatpak permissions, see
 * vilna-privacy.h. A mark says what the app CAN do, not what it does: the
 * permissions are the limit of the sandbox, and the words say so. The words
 * of the 15 languages of ADR 0009 other than Ukrainian and English were made
 * with AI and have not been reviewed by native speakers.
 */

#include "vilna-privacy.h"

#include <string.h>

#define F(name) GS_APP_PERMISSIONS_FLAGS_##name

static const struct {
	VilnaPrivacyRule	rule;
	guint			flag;		/* the permission that shows the mark */
	guint			hidden_by;	/* a wider permission that makes it redundant */
} vilna_privacy_table[] = {
	{ { "escape-sandbox", VILNA_PRIVACY_WARNING,
	    {
		[VILNA_PRIVACY_UK] = "Може вийти за межі пісочниці й робити майже все, що ви",
		[VILNA_PRIVACY_EN] = "Can leave its sandbox and do almost anything you can",
		[VILNA_PRIVACY_ES] = "Puede salir del aislamiento y hacer casi todo lo que puedes hacer tú",
		[VILNA_PRIVACY_PL] = "Może wyjść z piaskownicy i robić prawie wszystko to, co ty",
		[VILNA_PRIVACY_DE] = "Kann ihre Sandbox verlassen und fast alles tun, was Sie können",
		[VILNA_PRIVACY_FR] = "Peut sortir de son bac à sable et faire presque tout ce que vous pouvez faire",
		[VILNA_PRIVACY_IT] = "Può uscire dalla sandbox e fare quasi tutto quello che puoi fare tu",
		[VILNA_PRIVACY_RO] = "Poate ieși din sandbox și poate face aproape orice puteți face dumneavoastră",
		[VILNA_PRIVACY_CS] = "Může opustit sandbox a dělat téměř všechno co vy",
		[VILNA_PRIVACY_LT] = "Gali išeiti iš smėliadėžės ir daryti beveik viską, ką galite jūs",
		[VILNA_PRIVACY_CA] = "Pot sortir de l'aïllament i fer quasi tot el que pots fer tu",
		[VILNA_PRIVACY_VA] = "Pot eixir de l'aïllament i fer quasi tot el que pots fer tu",
		[VILNA_PRIVACY_GL] = "Pode saír do illamento e facer case todo o que podes facer ti",
		[VILNA_PRIVACY_EU] = "Isolamendutik irten eta zuk egin dezakezun ia dena egin dezake",
		[VILNA_PRIVACY_PT] = "Pode sair do isolamento e fazer quase tudo o que o utilizador pode fazer",
	    } },
	  F (ESCAPE_SANDBOX), 0 },
	{ { "system-bus", VILNA_PRIVACY_WARNING,
	    {
		[VILNA_PRIVACY_UK] = "Має повний доступ до служб системи",
		[VILNA_PRIVACY_EN] = "Has full access to system services",
		[VILNA_PRIVACY_ES] = "Tiene acceso completo a los servicios del sistema",
		[VILNA_PRIVACY_PL] = "Ma pełny dostęp do usług systemowych",
		[VILNA_PRIVACY_DE] = "Hat vollen Zugriff auf Systemdienste",
		[VILNA_PRIVACY_FR] = "A un accès complet aux services du système",
		[VILNA_PRIVACY_IT] = "Ha pieno accesso ai servizi di sistema",
		[VILNA_PRIVACY_RO] = "Are acces complet la serviciile de sistem",
		[VILNA_PRIVACY_CS] = "Má plný přístup k systémovým službám",
		[VILNA_PRIVACY_LT] = "Turi visišką prieigą prie sistemos tarnybų",
		[VILNA_PRIVACY_CA] = "Té accés complet als serveis del sistema",
		[VILNA_PRIVACY_VA] = "Té accés complet als servicis del sistema",
		[VILNA_PRIVACY_GL] = "Ten acceso completo aos servizos do sistema",
		[VILNA_PRIVACY_EU] = "Sistemaren zerbitzuetara sarbide osoa du",
		[VILNA_PRIVACY_PT] = "Tem acesso total aos serviços do sistema",
	    } },
	  F (SYSTEM_BUS), 0 },
	{ { "session-bus", VILNA_PRIVACY_WARNING,
	    {
		[VILNA_PRIVACY_UK] = "Має повний доступ до служб вашого сеансу",
		[VILNA_PRIVACY_EN] = "Has full access to the services of your session",
		[VILNA_PRIVACY_ES] = "Tiene acceso completo a los servicios de tu sesión",
		[VILNA_PRIVACY_PL] = "Ma pełny dostęp do usług twojej sesji",
		[VILNA_PRIVACY_DE] = "Hat vollen Zugriff auf die Dienste Ihrer Sitzung",
		[VILNA_PRIVACY_FR] = "A un accès complet aux services de votre session",
		[VILNA_PRIVACY_IT] = "Ha pieno accesso ai servizi della tua sessione",
		[VILNA_PRIVACY_RO] = "Are acces complet la serviciile sesiunii dumneavoastră",
		[VILNA_PRIVACY_CS] = "Má plný přístup ke službám vaší relace",
		[VILNA_PRIVACY_LT] = "Turi visišką prieigą prie jūsų seanso tarnybų",
		[VILNA_PRIVACY_CA] = "Té accés complet als serveis de la teva sessió",
		[VILNA_PRIVACY_VA] = "Té accés complet als servicis de la teua sessió",
		[VILNA_PRIVACY_GL] = "Ten acceso completo aos servizos da túa sesión",
		[VILNA_PRIVACY_EU] = "Zure saioaren zerbitzuetara sarbide osoa du",
		[VILNA_PRIVACY_PT] = "Tem acesso total aos serviços da sua sessão",
	    } },
	  F (SESSION_BUS), 0 },
	{ { "filesystem-full", VILNA_PRIVACY_WARNING,
	    {
		[VILNA_PRIVACY_UK] = "Читає й змінює файли в усій системі",
		[VILNA_PRIVACY_EN] = "Can read and change files across the whole system",
		[VILNA_PRIVACY_ES] = "Puede leer y modificar archivos en todo el sistema",
		[VILNA_PRIVACY_PL] = "Może czytać i zmieniać pliki w całym systemie",
		[VILNA_PRIVACY_DE] = "Kann Dateien im gesamten System lesen und ändern",
		[VILNA_PRIVACY_FR] = "Peut lire et modifier des fichiers dans tout le système",
		[VILNA_PRIVACY_IT] = "Può leggere e modificare i file in tutto il sistema",
		[VILNA_PRIVACY_RO] = "Poate citi și modifica fișiere în tot sistemul",
		[VILNA_PRIVACY_CS] = "Může číst a měnit soubory v celém systému",
		[VILNA_PRIVACY_LT] = "Gali skaityti ir keisti failus visoje sistemoje",
		[VILNA_PRIVACY_CA] = "Pot llegir i modificar fitxers de tot el sistema",
		[VILNA_PRIVACY_VA] = "Pot llegir i modificar fitxers de tot el sistema",
		[VILNA_PRIVACY_GL] = "Pode ler e modificar ficheiros en todo o sistema",
		[VILNA_PRIVACY_EU] = "Sistema osoko fitxategiak irakurri eta alda ditzake",
		[VILNA_PRIVACY_PT] = "Pode ler e alterar ficheiros em todo o sistema",
	    } },
	  F (FILESYSTEM_FULL), 0 },
	{ { "home-full", VILNA_PRIVACY_WARNING,
	    {
		[VILNA_PRIVACY_UK] = "Читає й змінює всі файли у вашій домашній теці",
		[VILNA_PRIVACY_EN] = "Can read and change all files in your home folder",
		[VILNA_PRIVACY_ES] = "Puede leer y modificar todos los archivos de tu carpeta personal",
		[VILNA_PRIVACY_PL] = "Może czytać i zmieniać wszystkie pliki w twoim katalogu domowym",
		[VILNA_PRIVACY_DE] = "Kann alle Dateien in Ihrem persönlichen Ordner lesen und ändern",
		[VILNA_PRIVACY_FR] = "Peut lire et modifier tous les fichiers de votre dossier personnel",
		[VILNA_PRIVACY_IT] = "Può leggere e modificare tutti i file della tua cartella home",
		[VILNA_PRIVACY_RO] = "Poate citi și modifica toate fișierele din dosarul dumneavoastră personal",
		[VILNA_PRIVACY_CS] = "Může číst a měnit všechny soubory ve vaší domovské složce",
		[VILNA_PRIVACY_LT] = "Gali skaityti ir keisti visus jūsų namų aplanko failus",
		[VILNA_PRIVACY_CA] = "Pot llegir i modificar tots els fitxers de la teva carpeta personal",
		[VILNA_PRIVACY_VA] = "Pot llegir i modificar tots els fitxers de la teua carpeta personal",
		[VILNA_PRIVACY_GL] = "Pode ler e modificar todos os ficheiros do teu cartafol persoal",
		[VILNA_PRIVACY_EU] = "Zure karpeta nagusiko fitxategi guztiak irakurri eta alda ditzake",
		[VILNA_PRIVACY_PT] = "Pode ler e alterar todos os ficheiros da sua pasta pessoal",
	    } },
	  F (HOME_FULL), F (FILESYSTEM_FULL) },
	{ { "system-devices", VILNA_PRIVACY_WARNING,
	    {
		[VILNA_PRIVACY_UK] = "Користується пристроями системи, як-от диски",
		[VILNA_PRIVACY_EN] = "Uses system devices such as disks",
		[VILNA_PRIVACY_ES] = "Usa dispositivos del sistema, como los discos",
		[VILNA_PRIVACY_PL] = "Korzysta z urządzeń systemowych, na przykład dysków",
		[VILNA_PRIVACY_DE] = "Nutzt Systemgeräte wie Datenträger",
		[VILNA_PRIVACY_FR] = "Utilise des périphériques du système, comme les disques",
		[VILNA_PRIVACY_IT] = "Usa i dispositivi di sistema, come i dischi",
		[VILNA_PRIVACY_RO] = "Folosește dispozitive de sistem, cum ar fi discurile",
		[VILNA_PRIVACY_CS] = "Používá systémová zařízení, například disky",
		[VILNA_PRIVACY_LT] = "Naudojasi sistemos įrenginiais, pavyzdžiui, diskais",
		[VILNA_PRIVACY_CA] = "Fa servir dispositius del sistema, com ara els discos",
		[VILNA_PRIVACY_VA] = "Utilitza dispositius del sistema, com ara els discos",
		[VILNA_PRIVACY_GL] = "Usa dispositivos do sistema, como os discos",
		[VILNA_PRIVACY_EU] = "Sistemaren gailuak erabiltzen ditu, adibidez diskoak",
		[VILNA_PRIVACY_PT] = "Usa dispositivos do sistema, como discos",
	    } },
	  F (SYSTEM_DEVICES), 0 },
	{ { "filesystem-read", VILNA_PRIVACY_CAUTION,
	    {
		[VILNA_PRIVACY_UK] = "Читає файли в усій системі",
		[VILNA_PRIVACY_EN] = "Can read files across the whole system",
		[VILNA_PRIVACY_ES] = "Puede leer archivos en todo el sistema",
		[VILNA_PRIVACY_PL] = "Może czytać pliki w całym systemie",
		[VILNA_PRIVACY_DE] = "Kann Dateien im gesamten System lesen",
		[VILNA_PRIVACY_FR] = "Peut lire des fichiers dans tout le système",
		[VILNA_PRIVACY_IT] = "Può leggere i file in tutto il sistema",
		[VILNA_PRIVACY_RO] = "Poate citi fișiere în tot sistemul",
		[VILNA_PRIVACY_CS] = "Může číst soubory v celém systému",
		[VILNA_PRIVACY_LT] = "Gali skaityti failus visoje sistemoje",
		[VILNA_PRIVACY_CA] = "Pot llegir fitxers de tot el sistema",
		[VILNA_PRIVACY_VA] = "Pot llegir fitxers de tot el sistema",
		[VILNA_PRIVACY_GL] = "Pode ler ficheiros en todo o sistema",
		[VILNA_PRIVACY_EU] = "Sistema osoko fitxategiak irakur ditzake",
		[VILNA_PRIVACY_PT] = "Pode ler ficheiros em todo o sistema",
	    } },
	  F (FILESYSTEM_READ), F (FILESYSTEM_FULL) },
	{ { "home-read", VILNA_PRIVACY_CAUTION,
	    {
		[VILNA_PRIVACY_UK] = "Читає файли у вашій домашній теці",
		[VILNA_PRIVACY_EN] = "Can read files in your home folder",
		[VILNA_PRIVACY_ES] = "Puede leer los archivos de tu carpeta personal",
		[VILNA_PRIVACY_PL] = "Może czytać pliki w twoim katalogu domowym",
		[VILNA_PRIVACY_DE] = "Kann Dateien in Ihrem persönlichen Ordner lesen",
		[VILNA_PRIVACY_FR] = "Peut lire les fichiers de votre dossier personnel",
		[VILNA_PRIVACY_IT] = "Può leggere i file della tua cartella home",
		[VILNA_PRIVACY_RO] = "Poate citi fișierele din dosarul dumneavoastră personal",
		[VILNA_PRIVACY_CS] = "Může číst soubory ve vaší domovské složce",
		[VILNA_PRIVACY_LT] = "Gali skaityti jūsų namų aplanko failus",
		[VILNA_PRIVACY_CA] = "Pot llegir els fitxers de la teva carpeta personal",
		[VILNA_PRIVACY_VA] = "Pot llegir els fitxers de la teua carpeta personal",
		[VILNA_PRIVACY_GL] = "Pode ler os ficheiros do teu cartafol persoal",
		[VILNA_PRIVACY_EU] = "Zure karpeta nagusiko fitxategiak irakur ditzake",
		[VILNA_PRIVACY_PT] = "Pode ler os ficheiros da sua pasta pessoal",
	    } },
	  F (HOME_READ), F (HOME_FULL) | F (FILESYSTEM_FULL) | F (FILESYSTEM_READ) },
	{ { "downloads-full", VILNA_PRIVACY_CAUTION,
	    {
		[VILNA_PRIVACY_UK] = "Читає й змінює файли в Завантаженнях",
		[VILNA_PRIVACY_EN] = "Can read and change files in Downloads",
		[VILNA_PRIVACY_ES] = "Puede leer y modificar archivos en Descargas",
		[VILNA_PRIVACY_PL] = "Może czytać i zmieniać pliki w Pobranych",
		[VILNA_PRIVACY_DE] = "Kann Dateien in „Downloads“ lesen und ändern",
		[VILNA_PRIVACY_FR] = "Peut lire et modifier les fichiers de Téléchargements",
		[VILNA_PRIVACY_IT] = "Può leggere e modificare i file in Scaricati",
		[VILNA_PRIVACY_RO] = "Poate citi și modifica fișierele din Descărcări",
		[VILNA_PRIVACY_CS] = "Může číst a měnit soubory ve Stažených",
		[VILNA_PRIVACY_LT] = "Gali skaityti ir keisti failus Atsiuntimuose",
		[VILNA_PRIVACY_CA] = "Pot llegir i modificar fitxers de Baixades",
		[VILNA_PRIVACY_VA] = "Pot llegir i modificar fitxers de Baixades",
		[VILNA_PRIVACY_GL] = "Pode ler e modificar ficheiros en Descargas",
		[VILNA_PRIVACY_EU] = "Deskargak karpetako fitxategiak irakurri eta alda ditzake",
		[VILNA_PRIVACY_PT] = "Pode ler e alterar ficheiros nas Transferências",
	    } },
	  F (DOWNLOADS_FULL), F (HOME_FULL) | F (FILESYSTEM_FULL) },
	{ { "filesystem-other", VILNA_PRIVACY_CAUTION,
	    {
		[VILNA_PRIVACY_UK] = "Має доступ до окремих тек, які вказав автор",
		[VILNA_PRIVACY_EN] = "Can reach other folders chosen by its author",
		[VILNA_PRIVACY_ES] = "Puede acceder a otras carpetas elegidas por su autor",
		[VILNA_PRIVACY_PL] = "Ma dostęp do innych katalogów wybranych przez autora",
		[VILNA_PRIVACY_DE] = "Kann auf weitere, vom Autor festgelegte Ordner zugreifen",
		[VILNA_PRIVACY_FR] = "Peut accéder à d'autres dossiers choisis par son auteur",
		[VILNA_PRIVACY_IT] = "Può accedere ad altre cartelle scelte dall'autore",
		[VILNA_PRIVACY_RO] = "Poate accesa alte dosare alese de autor",
		[VILNA_PRIVACY_CS] = "Má přístup k dalším složkám, které určil autor",
		[VILNA_PRIVACY_LT] = "Turi prieigą prie kitų autoriaus nurodytų aplankų",
		[VILNA_PRIVACY_CA] = "Pot accedir a altres carpetes triades per l'autor",
		[VILNA_PRIVACY_VA] = "Pot accedir a altres carpetes triades per l'autor",
		[VILNA_PRIVACY_GL] = "Pode acceder a outros cartafoles escollidos polo autor",
		[VILNA_PRIVACY_EU] = "Egileak aukeratutako beste karpeta batzuk atzi ditzake",
		[VILNA_PRIVACY_PT] = "Pode aceder a outras pastas escolhidas pelo autor",
	    } },
	  F (FILESYSTEM_OTHER), 0 },
	{ { "screen", VILNA_PRIVACY_CAUTION,
	    {
		[VILNA_PRIVACY_UK] = "Бачить вміст екрана",
		[VILNA_PRIVACY_EN] = "Can see what is on your screen",
		[VILNA_PRIVACY_ES] = "Puede ver lo que hay en tu pantalla",
		[VILNA_PRIVACY_PL] = "Widzi zawartość twojego ekranu",
		[VILNA_PRIVACY_DE] = "Kann sehen, was auf Ihrem Bildschirm ist",
		[VILNA_PRIVACY_FR] = "Peut voir ce qui est affiché sur votre écran",
		[VILNA_PRIVACY_IT] = "Può vedere cosa c'è sul tuo schermo",
		[VILNA_PRIVACY_RO] = "Poate vedea ce este pe ecranul dumneavoastră",
		[VILNA_PRIVACY_CS] = "Vidí, co je na vaší obrazovce",
		[VILNA_PRIVACY_LT] = "Mato, kas rodoma jūsų ekrane",
		[VILNA_PRIVACY_CA] = "Pot veure què hi ha a la teva pantalla",
		[VILNA_PRIVACY_VA] = "Pot vore què hi ha en la teua pantalla",
		[VILNA_PRIVACY_GL] = "Pode ver o que hai na túa pantalla",
		[VILNA_PRIVACY_EU] = "Zure pantailan dagoena ikus dezake",
		[VILNA_PRIVACY_PT] = "Pode ver o que está no seu ecrã",
	    } },
	  F (SCREEN), 0 },
	{ { "input-devices", VILNA_PRIVACY_CAUTION,
	    {
		[VILNA_PRIVACY_UK] = "Читає введення з клавіатури й миші",
		[VILNA_PRIVACY_EN] = "Can read keyboard and mouse input",
		[VILNA_PRIVACY_ES] = "Puede leer lo que se introduce con el teclado y el ratón",
		[VILNA_PRIVACY_PL] = "Może odczytywać dane z klawiatury i myszy",
		[VILNA_PRIVACY_DE] = "Kann Eingaben von Tastatur und Maus lesen",
		[VILNA_PRIVACY_FR] = "Peut lire les saisies au clavier et à la souris",
		[VILNA_PRIVACY_IT] = "Può leggere ciò che si immette con tastiera e mouse",
		[VILNA_PRIVACY_RO] = "Poate citi ce introduceți de la tastatură și mouse",
		[VILNA_PRIVACY_CS] = "Může číst vstup z klávesnice a myši",
		[VILNA_PRIVACY_LT] = "Gali skaityti įvestį iš klaviatūros ir pelės",
		[VILNA_PRIVACY_CA] = "Pot llegir l'entrada del teclat i del ratolí",
		[VILNA_PRIVACY_VA] = "Pot llegir l'entrada del teclat i del ratolí",
		[VILNA_PRIVACY_GL] = "Pode ler a entrada do teclado e do rato",
		[VILNA_PRIVACY_EU] = "Teklatuaren eta saguaren sarrera irakur dezake",
		[VILNA_PRIVACY_PT] = "Pode ler o que se introduz com o teclado e o rato",
	    } },
	  F (INPUT_DEVICES), 0 },
	{ { "audio-devices", VILNA_PRIVACY_CAUTION,
	    {
		[VILNA_PRIVACY_UK] = "Напряму користується мікрофоном і динаміками",
		[VILNA_PRIVACY_EN] = "Uses the microphone and speakers directly",
		[VILNA_PRIVACY_ES] = "Usa directamente el micrófono y los altavoces",
		[VILNA_PRIVACY_PL] = "Korzysta bezpośrednio z mikrofonu i głośników",
		[VILNA_PRIVACY_DE] = "Nutzt Mikrofon und Lautsprecher direkt",
		[VILNA_PRIVACY_FR] = "Utilise directement le micro et les haut-parleurs",
		[VILNA_PRIVACY_IT] = "Usa direttamente il microfono e gli altoparlanti",
		[VILNA_PRIVACY_RO] = "Folosește direct microfonul și difuzoarele",
		[VILNA_PRIVACY_CS] = "Přímo používá mikrofon a reproduktory",
		[VILNA_PRIVACY_LT] = "Tiesiogiai naudojasi mikrofonu ir garsiakalbiais",
		[VILNA_PRIVACY_CA] = "Fa servir directament el micròfon i els altaveus",
		[VILNA_PRIVACY_VA] = "Utilitza directament el micròfon i els altaveus",
		[VILNA_PRIVACY_GL] = "Usa directamente o micrófono e os altofalantes",
		[VILNA_PRIVACY_EU] = "Mikrofonoa eta bozgorailuak zuzenean erabiltzen ditu",
		[VILNA_PRIVACY_PT] = "Usa diretamente o microfone e os altifalantes",
	    } },
	  F (AUDIO_DEVICES), 0 },
	{ { "devices", VILNA_PRIVACY_CAUTION,
	    {
		[VILNA_PRIVACY_UK] = "Користується пристроями, як-от камера й USB",
		[VILNA_PRIVACY_EN] = "Uses devices such as a camera or USB",
		[VILNA_PRIVACY_ES] = "Usa dispositivos, como la cámara y USB",
		[VILNA_PRIVACY_PL] = "Korzysta z urządzeń, na przykład kamery i USB",
		[VILNA_PRIVACY_DE] = "Nutzt Geräte wie Kamera oder USB",
		[VILNA_PRIVACY_FR] = "Utilise des périphériques, comme la caméra ou l'USB",
		[VILNA_PRIVACY_IT] = "Usa dispositivi come la fotocamera o l'USB",
		[VILNA_PRIVACY_RO] = "Folosește dispozitive, cum ar fi camera sau USB",
		[VILNA_PRIVACY_CS] = "Používá zařízení, například kameru a USB",
		[VILNA_PRIVACY_LT] = "Naudojasi įrenginiais, pavyzdžiui, kamera ar USB",
		[VILNA_PRIVACY_CA] = "Fa servir dispositius, com ara la càmera o l'USB",
		[VILNA_PRIVACY_VA] = "Utilitza dispositius, com ara la càmera o l'USB",
		[VILNA_PRIVACY_GL] = "Usa dispositivos, como a cámara ou o USB",
		[VILNA_PRIVACY_EU] = "Gailuak erabiltzen ditu, adibidez kamera edo USBa",
		[VILNA_PRIVACY_PT] = "Usa dispositivos, como a câmara ou USB",
	    } },
	  F (DEVICES), 0 },
	{ { "x11", VILNA_PRIVACY_CAUTION,
	    {
		[VILNA_PRIVACY_UK] = "Показує вікна старим способом (X11): може бачити й клавіші інших програм",
		[VILNA_PRIVACY_EN] = "Draws its windows the old way (X11): it can watch the keys typed in other apps",
		[VILNA_PRIVACY_ES] = "Muestra sus ventanas a la antigua (X11): puede ver lo que se teclea en otras aplicaciones",
		[VILNA_PRIVACY_PL] = "Wyświetla okna w starszy sposób (X11): może widzieć, co jest wpisywane w innych programach",
		[VILNA_PRIVACY_DE] = "Zeigt Fenster auf alte Art an (X11): kann Tastatureingaben in anderen Anwendungen mitlesen",
		[VILNA_PRIVACY_FR] = "Affiche ses fenêtres à l'ancienne (X11) : peut voir ce qui est tapé dans d'autres applications",
		[VILNA_PRIVACY_IT] = "Mostra le finestre alla vecchia maniera (X11): può vedere cosa viene digitato nelle altre app",
		[VILNA_PRIVACY_RO] = "Își afișează ferestrele în modul vechi (X11): poate vedea ce se tastează în alte aplicații",
		[VILNA_PRIVACY_CS] = "Zobrazuje okna starým způsobem (X11): může vidět, co se píše v jiných aplikacích",
		[VILNA_PRIVACY_LT] = "Langus rodo senuoju būdu (X11): gali matyti, kas renkama kitose programose",
		[VILNA_PRIVACY_CA] = "Mostra les finestres a l'antiga (X11): pot veure què s'escriu en altres aplicacions",
		[VILNA_PRIVACY_VA] = "Mostra les finestres a l'antiga (X11): pot vore què s'escriu en altres aplicacions",
		[VILNA_PRIVACY_GL] = "Amosa as xanelas á antiga (X11): pode ver o que se teclea noutras aplicacións",
		[VILNA_PRIVACY_EU] = "Leihoak modu zaharrean erakusten ditu (X11): beste aplikazioetan teklatzen dena ikus dezake",
		[VILNA_PRIVACY_PT] = "Mostra as janelas à moda antiga (X11): pode ver o que é escrito noutras aplicações",
	    } },
	  F (X11), 0 },
	{ { "downloads-read", VILNA_PRIVACY_INFO,
	    {
		[VILNA_PRIVACY_UK] = "Читає файли в Завантаженнях",
		[VILNA_PRIVACY_EN] = "Can read files in Downloads",
		[VILNA_PRIVACY_ES] = "Puede leer archivos en Descargas",
		[VILNA_PRIVACY_PL] = "Może czytać pliki w Pobranych",
		[VILNA_PRIVACY_DE] = "Kann Dateien in „Downloads“ lesen",
		[VILNA_PRIVACY_FR] = "Peut lire les fichiers de Téléchargements",
		[VILNA_PRIVACY_IT] = "Può leggere i file in Scaricati",
		[VILNA_PRIVACY_RO] = "Poate citi fișierele din Descărcări",
		[VILNA_PRIVACY_CS] = "Může číst soubory ve Stažených",
		[VILNA_PRIVACY_LT] = "Gali skaityti failus Atsiuntimuose",
		[VILNA_PRIVACY_CA] = "Pot llegir fitxers de Baixades",
		[VILNA_PRIVACY_VA] = "Pot llegir fitxers de Baixades",
		[VILNA_PRIVACY_GL] = "Pode ler ficheiros en Descargas",
		[VILNA_PRIVACY_EU] = "Deskargak karpetako fitxategiak irakur ditzake",
		[VILNA_PRIVACY_PT] = "Pode ler ficheiros nas Transferências",
	    } },
	  F (DOWNLOADS_READ),
	  F (DOWNLOADS_FULL) | F (HOME_FULL) | F (HOME_READ) | F (FILESYSTEM_FULL) | F (FILESYSTEM_READ) },
	{ { "settings", VILNA_PRIVACY_INFO,
	    {
		[VILNA_PRIVACY_UK] = "Читає налаштування системи",
		[VILNA_PRIVACY_EN] = "Can read system settings",
		[VILNA_PRIVACY_ES] = "Puede leer los ajustes del sistema",
		[VILNA_PRIVACY_PL] = "Może czytać ustawienia systemu",
		[VILNA_PRIVACY_DE] = "Kann Systemeinstellungen lesen",
		[VILNA_PRIVACY_FR] = "Peut lire les paramètres du système",
		[VILNA_PRIVACY_IT] = "Può leggere le impostazioni di sistema",
		[VILNA_PRIVACY_RO] = "Poate citi configurările sistemului",
		[VILNA_PRIVACY_CS] = "Může číst nastavení systému",
		[VILNA_PRIVACY_LT] = "Gali skaityti sistemos nuostatas",
		[VILNA_PRIVACY_CA] = "Pot llegir els paràmetres del sistema",
		[VILNA_PRIVACY_VA] = "Pot llegir els paràmetres del sistema",
		[VILNA_PRIVACY_GL] = "Pode ler os axustes do sistema",
		[VILNA_PRIVACY_EU] = "Sistemaren ezarpenak irakur ditzake",
		[VILNA_PRIVACY_PT] = "Pode ler as definições do sistema",
	    } },
	  F (SETTINGS), 0 },
	{ { "network", VILNA_PRIVACY_INFO,
	    {
		[VILNA_PRIVACY_UK] = "Має доступ до інтернету",
		[VILNA_PRIVACY_EN] = "Can use the internet",
		[VILNA_PRIVACY_ES] = "Puede usar internet",
		[VILNA_PRIVACY_PL] = "Ma dostęp do internetu",
		[VILNA_PRIVACY_DE] = "Kann das Internet nutzen",
		[VILNA_PRIVACY_FR] = "Peut utiliser Internet",
		[VILNA_PRIVACY_IT] = "Può usare internet",
		[VILNA_PRIVACY_RO] = "Poate folosi internetul",
		[VILNA_PRIVACY_CS] = "Má přístup k internetu",
		[VILNA_PRIVACY_LT] = "Gali naudotis internetu",
		[VILNA_PRIVACY_CA] = "Pot fer servir Internet",
		[VILNA_PRIVACY_VA] = "Pot utilitzar Internet",
		[VILNA_PRIVACY_GL] = "Pode usar Internet",
		[VILNA_PRIVACY_EU] = "Internet erabil dezake",
		[VILNA_PRIVACY_PT] = "Pode usar a Internet",
	    } },
	  F (NETWORK), 0 },
};

/* An app that can reach other services of the system or leave its sandbox
 * might get online through them, so its missing network permission proves
 * nothing and no "no internet" mark is shown. */
#define VILNA_PRIVACY_LEAKY (F (ESCAPE_SANDBOX) | F (SYSTEM_BUS) | F (SESSION_BUS))

static const VilnaPrivacyRule vilna_privacy_no_network = {
	"no-network", VILNA_PRIVACY_GOOD,
	{
		[VILNA_PRIVACY_UK] = "Не має доступу до інтернету",
		[VILNA_PRIVACY_EN] = "Cannot use the internet",
		[VILNA_PRIVACY_ES] = "No puede usar internet",
		[VILNA_PRIVACY_PL] = "Nie ma dostępu do internetu",
		[VILNA_PRIVACY_DE] = "Kann das Internet nicht nutzen",
		[VILNA_PRIVACY_FR] = "Ne peut pas utiliser Internet",
		[VILNA_PRIVACY_IT] = "Non può usare internet",
		[VILNA_PRIVACY_RO] = "Nu poate folosi internetul",
		[VILNA_PRIVACY_CS] = "Nemá přístup k internetu",
		[VILNA_PRIVACY_LT] = "Negali naudotis internetu",
		[VILNA_PRIVACY_CA] = "No pot fer servir Internet",
		[VILNA_PRIVACY_VA] = "No pot utilitzar Internet",
		[VILNA_PRIVACY_GL] = "Non pode usar Internet",
		[VILNA_PRIVACY_EU] = "Ezin du Internet erabili",
		[VILNA_PRIVACY_PT] = "Não pode usar a Internet",
	},
};

static const VilnaPrivacyRule vilna_privacy_isolated = {
	"isolated", VILNA_PRIVACY_GOOD,
	{
		[VILNA_PRIVACY_UK] = "Працює в ізоляції: без інтернету, ваших файлів і пристроїв",
		[VILNA_PRIVACY_EN] = "Runs in isolation: no internet, none of your files, no devices",
		[VILNA_PRIVACY_ES] = "Funciona aislada: sin internet, sin tus archivos y sin dispositivos",
		[VILNA_PRIVACY_PL] = "Działa w izolacji: bez internetu, twoich plików i urządzeń",
		[VILNA_PRIVACY_DE] = "Läuft isoliert: kein Internet, keine Ihrer Dateien, keine Geräte",
		[VILNA_PRIVACY_FR] = "Fonctionne de façon isolée : ni Internet, ni vos fichiers, ni périphériques",
		[VILNA_PRIVACY_IT] = "Funziona in isolamento: niente internet, nessuno dei tuoi file, nessun dispositivo",
		[VILNA_PRIVACY_RO] = "Rulează izolat: fără internet, fără fișierele dumneavoastră, fără dispozitive",
		[VILNA_PRIVACY_CS] = "Běží izolovaně: bez internetu, bez vašich souborů a zařízení",
		[VILNA_PRIVACY_LT] = "Veikia izoliuotai: be interneto, jūsų failų ir įrenginių",
		[VILNA_PRIVACY_CA] = "S'executa aïllada: sense Internet, sense els teus fitxers ni dispositius",
		[VILNA_PRIVACY_VA] = "S'executa aïllada: sense Internet, sense els teus fitxers ni dispositius",
		[VILNA_PRIVACY_GL] = "Funciona illada: sen Internet, sen os teus ficheiros e sen dispositivos",
		[VILNA_PRIVACY_EU] = "Isolatuta dabil: ez Internetik, ez zure fitxategirik, ez gailurik",
		[VILNA_PRIVACY_PT] = "Funciona isolada: sem Internet, sem os seus ficheiros, sem dispositivos",
	},
};

GPtrArray *
vilna_privacy_rules_for (GsAppPermissionsFlags flags)
{
	GPtrArray *rules = g_ptr_array_new ();

	if (flags == GS_APP_PERMISSIONS_FLAGS_NONE) {
		g_ptr_array_add (rules, (gpointer) &vilna_privacy_isolated);
		return rules;
	}
	/* The table is in the order of the levels, most serious first. */
	for (guint i = 0; i < G_N_ELEMENTS (vilna_privacy_table); i++) {
		if ((flags & vilna_privacy_table[i].flag) == 0 ||
		    (flags & vilna_privacy_table[i].hidden_by) != 0)
			continue;
		g_ptr_array_add (rules, (gpointer) &vilna_privacy_table[i].rule);
	}
	if ((flags & (F (NETWORK) | VILNA_PRIVACY_LEAKY)) == 0)
		g_ptr_array_add (rules, (gpointer) &vilna_privacy_no_network);
	if (rules->len == 0)
		g_ptr_array_add (rules, (gpointer) &vilna_privacy_no_network);
	return rules;
}

static const gchar * const vilna_privacy_headings[VILNA_PRIVACY_N_LANGS] = {
	[VILNA_PRIVACY_UK] = "Що програма може",
	[VILNA_PRIVACY_EN] = "What the app can do",
	[VILNA_PRIVACY_ES] = "Lo que puede hacer la aplicación",
	[VILNA_PRIVACY_PL] = "Co może ten program",
	[VILNA_PRIVACY_DE] = "Was die Anwendung kann",
	[VILNA_PRIVACY_FR] = "Ce que l'application peut faire",
	[VILNA_PRIVACY_IT] = "Cosa può fare l'app",
	[VILNA_PRIVACY_RO] = "Ce poate face aplicația",
	[VILNA_PRIVACY_CS] = "Co aplikace může",
	[VILNA_PRIVACY_LT] = "Ką gali programa",
	[VILNA_PRIVACY_CA] = "Què pot fer l'aplicació",
	[VILNA_PRIVACY_VA] = "Què pot fer l'aplicació",
	[VILNA_PRIVACY_GL] = "Que pode facer a aplicación",
	[VILNA_PRIVACY_EU] = "Zer egin dezake aplikazioak",
	[VILNA_PRIVACY_PT] = "O que a aplicação pode fazer",
};

static const gchar * const vilna_privacy_warnings[VILNA_PRIVACY_N_LANGS] = {
	[VILNA_PRIVACY_UK] = "Увага:",
	[VILNA_PRIVACY_EN] = "Warning:",
	[VILNA_PRIVACY_ES] = "Atención:",
	[VILNA_PRIVACY_PL] = "Uwaga:",
	[VILNA_PRIVACY_DE] = "Achtung:",
	[VILNA_PRIVACY_FR] = "Attention :",
	[VILNA_PRIVACY_IT] = "Attenzione:",
	[VILNA_PRIVACY_RO] = "Atenție:",
	[VILNA_PRIVACY_CS] = "Pozor:",
	[VILNA_PRIVACY_LT] = "Dėmesio:",
	[VILNA_PRIVACY_CA] = "Atenció:",
	[VILNA_PRIVACY_VA] = "Atenció:",
	[VILNA_PRIVACY_GL] = "Atención:",
	[VILNA_PRIVACY_EU] = "Kontuz:",
	[VILNA_PRIVACY_PT] = "Atenção:",
};

/* The codes of gettext, in the order of VilnaPrivacyLang. */
static const gchar * const vilna_privacy_codes[VILNA_PRIVACY_N_LANGS] = {
	"uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt",
	"ca", "ca@valencia", "gl", "eu", "pt",
};

VilnaPrivacyLang
vilna_privacy_language (const gchar * const *names)
{
	for (guint i = 0; names[i] != NULL; i++) {
		/* "ca_ES.UTF-8@valencia": the language, then maybe a variant. */
		gsize length = strcspn (names[i], "_.@");

		if (length == 2 && strncmp (names[i], "ca", 2) == 0 &&
		    g_str_has_suffix (names[i], "@valencia"))
			return VILNA_PRIVACY_VA;
		for (guint lang = 0; lang < VILNA_PRIVACY_N_LANGS; lang++) {
			if (strlen (vilna_privacy_codes[lang]) == length &&
			    strncmp (vilna_privacy_codes[lang], names[i], length) == 0)
				return lang;
		}
	}
	return VILNA_PRIVACY_EN;
}

const gchar *
vilna_privacy_rule_text (const VilnaPrivacyRule *rule, VilnaPrivacyLang lang)
{
	return rule->text[lang];
}

const gchar *
vilna_privacy_heading (VilnaPrivacyLang lang)
{
	return vilna_privacy_headings[lang];
}

const gchar *
vilna_privacy_warning (VilnaPrivacyLang lang)
{
	return vilna_privacy_warnings[lang];
}

/* The three levels over the marks: what the app reaches, not what it does.
 * Reading or changing all of your files, seeing the screen or the keys, the
 * old X11 windows and every way out of the sandbox are "broad". */
#define VILNA_PRIVACY_BROAD (F (ESCAPE_SANDBOX) | F (SYSTEM_BUS) | F (SESSION_BUS) | \
			     F (FILESYSTEM_FULL) | F (FILESYSTEM_READ) | F (HOME_FULL) | \
			     F (HOME_READ) | F (SCREEN) | F (INPUT_DEVICES) | F (X11))
/* The internet alone leaves an app "isolated": it has nothing of yours to
 * send. Everything else is "extended", also a permission added upstream that
 * these rules do not know yet. */
#define VILNA_PRIVACY_HARMLESS F (NETWORK)

/* What runs, or decides what runs, outside any sandbox. */
static const gchar * const vilna_privacy_places[] = {
	"~/.config/autostart", "~/.config/systemd", "~/.config/environment.d",
	"~/.local/share/applications", "~/.local/share/dbus-1",
	"~/.local/share/flatpak", "~/.local/share/gnome-shell",
	"~/.local/share/systemd", "~/.local/bin", "~/bin", "~/.ssh",
	"~/.bashrc", "~/.bash_profile", "~/.bash_login", "~/.profile",
	"~/.zshrc", "~/.zshenv", "~/.zprofile",
};

/* Whether @path is @folder or lies in it. */
static gboolean
vilna_privacy_within (const gchar *path, const gchar *folder)
{
	gsize length = strlen (folder);

	return strncmp (path, folder, length) == 0 &&
	       (path[length] == '\0' || path[length] == '/');
}

static gboolean
vilna_privacy_path_is_sensitive (const gchar *path)
{
	/* The homes of all people, whatever their names. */
	if (vilna_privacy_within (path, "/home") || vilna_privacy_within (path, "/var/home"))
		return TRUE;
	for (guint i = 0; i < G_N_ELEMENTS (vilna_privacy_places); i++) {
		if (vilna_privacy_within (path, vilna_privacy_places[i]) ||
		    vilna_privacy_within (vilna_privacy_places[i], path))
			return TRUE;
	}
	return FALSE;
}

gboolean
vilna_privacy_folder_is_sensitive (const gchar *title,
				   const VilnaPrivacyFolder *folders,
				   guint n_folders)
{
	for (guint i = 0; i < n_folders; i++) {
		const gchar *hole = strstr (folders[i].title, "%s");
		g_autofree gchar *path = NULL;
		gsize length = strlen (title);

		if (hole == NULL) {
			if (strcmp (title, folders[i].title) != 0)
				continue;
			path = g_strdup (folders[i].base);
		} else {
			/* A translation may put words on both sides of "%s". */
			gsize before = hole - folders[i].title;
			gsize after = strlen (hole + 2);
			g_autofree gchar *rest = NULL;

			if (length <= before + after ||
			    strncmp (title, folders[i].title, before) != 0 ||
			    strcmp (title + length - after, hole + 2) != 0)
				continue;
			rest = g_strndup (title + before, length - before - after);
			path = folders[i].base[0] == '\0' ? g_steal_pointer (&rest) :
				g_strconcat (folders[i].base, "/", rest, NULL);
		}
		while (strlen (path) > 1 && g_str_has_suffix (path, "/"))
			path[strlen (path) - 1] = '\0';
		if (vilna_privacy_path_is_sensitive (path))
			return TRUE;
	}
	return FALSE;
}

VilnaPrivacyTier
vilna_privacy_tier (GsAppPermissionsFlags flags, gboolean writes_settings)
{
	if ((flags & VILNA_PRIVACY_BROAD) != 0 || writes_settings)
		return VILNA_PRIVACY_TIER_BROAD;
	if ((flags & ~VILNA_PRIVACY_HARMLESS) != 0)
		return VILNA_PRIVACY_TIER_EXTENDED;
	return VILNA_PRIVACY_TIER_ISOLATED;
}

static const gchar * const vilna_privacy_tier_names[VILNA_PRIVACY_N_TIERS][VILNA_PRIVACY_N_LANGS] = {
	[VILNA_PRIVACY_TIER_ISOLATED] = {
		[VILNA_PRIVACY_UK] = "Ізольована",
		[VILNA_PRIVACY_EN] = "Isolated",
		[VILNA_PRIVACY_ES] = "Aislada",
		[VILNA_PRIVACY_PL] = "Odizolowany",
		[VILNA_PRIVACY_DE] = "Isoliert",
		[VILNA_PRIVACY_FR] = "Isolée",
		[VILNA_PRIVACY_IT] = "Isolata",
		[VILNA_PRIVACY_RO] = "Izolată",
		[VILNA_PRIVACY_CS] = "Izolovaná",
		[VILNA_PRIVACY_LT] = "Izoliuota",
		[VILNA_PRIVACY_CA] = "Aïllada",
		[VILNA_PRIVACY_VA] = "Aïllada",
		[VILNA_PRIVACY_GL] = "Illada",
		[VILNA_PRIVACY_EU] = "Isolatua",
		[VILNA_PRIVACY_PT] = "Isolada",
	},
	[VILNA_PRIVACY_TIER_EXTENDED] = {
		[VILNA_PRIVACY_UK] = "Розширений доступ",
		[VILNA_PRIVACY_EN] = "Extended access",
		[VILNA_PRIVACY_ES] = "Acceso ampliado",
		[VILNA_PRIVACY_PL] = "Rozszerzony dostęp",
		[VILNA_PRIVACY_DE] = "Erweiterter Zugriff",
		[VILNA_PRIVACY_FR] = "Accès étendu",
		[VILNA_PRIVACY_IT] = "Accesso esteso",
		[VILNA_PRIVACY_RO] = "Acces extins",
		[VILNA_PRIVACY_CS] = "Rozšířený přístup",
		[VILNA_PRIVACY_LT] = "Išplėsta prieiga",
		[VILNA_PRIVACY_CA] = "Accés ampliat",
		[VILNA_PRIVACY_VA] = "Accés ampliat",
		[VILNA_PRIVACY_GL] = "Acceso ampliado",
		[VILNA_PRIVACY_EU] = "Sarbide hedatua",
		[VILNA_PRIVACY_PT] = "Acesso alargado",
	},
	[VILNA_PRIVACY_TIER_BROAD] = {
		[VILNA_PRIVACY_UK] = "Широкий доступ",
		[VILNA_PRIVACY_EN] = "Broad access",
		[VILNA_PRIVACY_ES] = "Acceso amplio",
		[VILNA_PRIVACY_PL] = "Szeroki dostęp",
		[VILNA_PRIVACY_DE] = "Weitreichender Zugriff",
		[VILNA_PRIVACY_FR] = "Accès large",
		[VILNA_PRIVACY_IT] = "Accesso ampio",
		[VILNA_PRIVACY_RO] = "Acces larg",
		[VILNA_PRIVACY_CS] = "Široký přístup",
		[VILNA_PRIVACY_LT] = "Plati prieiga",
		[VILNA_PRIVACY_CA] = "Accés ampli",
		[VILNA_PRIVACY_VA] = "Accés ampli",
		[VILNA_PRIVACY_GL] = "Acceso amplo",
		[VILNA_PRIVACY_EU] = "Sarbide zabala",
		[VILNA_PRIVACY_PT] = "Acesso amplo",
	},
};

static const gchar * const vilna_privacy_tier_sentences[VILNA_PRIVACY_N_TIERS][VILNA_PRIVACY_N_LANGS] = {
	[VILNA_PRIVACY_TIER_ISOLATED] = {
		[VILNA_PRIVACY_UK] = "Не має постійного доступу до ваших файлів і пристроїв.",
		[VILNA_PRIVACY_EN] = "Has no standing access to your files or devices.",
		[VILNA_PRIVACY_ES] = "No tiene acceso permanente a tus archivos ni dispositivos.",
		[VILNA_PRIVACY_PL] = "Nie ma stałego dostępu do twoich plików ani urządzeń.",
		[VILNA_PRIVACY_DE] = "Hat keinen dauerhaften Zugriff auf Ihre Dateien oder Geräte.",
		[VILNA_PRIVACY_FR] = "N'a pas d'accès permanent à vos fichiers ni à vos périphériques.",
		[VILNA_PRIVACY_IT] = "Non ha accesso permanente ai tuoi file né ai dispositivi.",
		[VILNA_PRIVACY_RO] = "Nu are acces permanent la fișierele sau dispozitivele dumneavoastră.",
		[VILNA_PRIVACY_CS] = "Nemá trvalý přístup k vašim souborům ani zařízením.",
		[VILNA_PRIVACY_LT] = "Neturi nuolatinės prieigos prie jūsų failų ar įrenginių.",
		[VILNA_PRIVACY_CA] = "No té accés permanent als teus fitxers ni dispositius.",
		[VILNA_PRIVACY_VA] = "No té accés permanent als teus fitxers ni dispositius.",
		[VILNA_PRIVACY_GL] = "Non ten acceso permanente aos teus ficheiros nin dispositivos.",
		[VILNA_PRIVACY_EU] = "Ez du sarbide iraunkorrik zure fitxategi eta gailuetara.",
		[VILNA_PRIVACY_PT] = "Não tem acesso permanente aos seus ficheiros nem dispositivos.",
	},
	[VILNA_PRIVACY_TIER_EXTENDED] = {
		[VILNA_PRIVACY_UK] = "Має постійний доступ до частини ваших даних, пристроїв або служб.",
		[VILNA_PRIVACY_EN] = "Has standing access to some of your data, devices or services.",
		[VILNA_PRIVACY_ES] = "Tiene acceso permanente a parte de tus datos, dispositivos o servicios.",
		[VILNA_PRIVACY_PL] = "Ma stały dostęp do części twoich danych, urządzeń lub usług.",
		[VILNA_PRIVACY_DE] = "Hat dauerhaften Zugriff auf einen Teil Ihrer Daten, Geräte oder Dienste.",
		[VILNA_PRIVACY_FR] = "A un accès permanent à une partie de vos données, périphériques ou services.",
		[VILNA_PRIVACY_IT] = "Ha accesso permanente a parte dei tuoi dati, dispositivi o servizi.",
		[VILNA_PRIVACY_RO] = "Are acces permanent la o parte din datele, dispozitivele sau serviciile dumneavoastră.",
		[VILNA_PRIVACY_CS] = "Má trvalý přístup k části vašich dat, zařízení nebo služeb.",
		[VILNA_PRIVACY_LT] = "Turi nuolatinę prieigą prie dalies jūsų duomenų, įrenginių ar paslaugų.",
		[VILNA_PRIVACY_CA] = "Té accés permanent a una part de les teves dades, dispositius o serveis.",
		[VILNA_PRIVACY_VA] = "Té accés permanent a una part de les teues dades, dispositius o servicis.",
		[VILNA_PRIVACY_GL] = "Ten acceso permanente a parte dos teus datos, dispositivos ou servizos.",
		[VILNA_PRIVACY_EU] = "Zure datu, gailu edo zerbitzu batzuetarako sarbide iraunkorra du.",
		[VILNA_PRIVACY_PT] = "Tem acesso permanente a parte dos seus dados, dispositivos ou serviços.",
	},
	[VILNA_PRIVACY_TIER_BROAD] = {
		[VILNA_PRIVACY_UK] = "Дістається далеко за власні межі. Встановлюйте, лише якщо довіряєте видавцю.",
		[VILNA_PRIVACY_EN] = "Reaches far beyond itself. Install it only if you trust its publisher.",
		[VILNA_PRIVACY_ES] = "Llega mucho más allá de sí misma. Instálala solo si confías en quien la publica.",
		[VILNA_PRIVACY_PL] = "Sięga daleko poza siebie. Instaluj tylko, jeśli ufasz wydawcy.",
		[VILNA_PRIVACY_DE] = "Reicht weit über sich selbst hinaus. Installieren Sie sie nur, wenn Sie dem Herausgeber vertrauen.",
		[VILNA_PRIVACY_FR] = "Va bien au-delà d'elle-même. Ne l'installez que si vous faites confiance à son éditeur.",
		[VILNA_PRIVACY_IT] = "Arriva ben oltre se stessa. Installala solo se ti fidi di chi la pubblica.",
		[VILNA_PRIVACY_RO] = "Ajunge mult dincolo de propriile limite. Instalați-o doar dacă aveți încredere în cel care o publică.",
		[VILNA_PRIVACY_CS] = "Dosáhne daleko za sebe. Instalujte jen, pokud vydavateli důvěřujete.",
		[VILNA_PRIVACY_LT] = "Pasiekia daug daugiau nei pati. Diekite tik jei pasitikite leidėju.",
		[VILNA_PRIVACY_CA] = "Arriba molt més enllà d'ella mateixa. Instal·la-la només si confies en qui la publica.",
		[VILNA_PRIVACY_VA] = "Arriba molt més enllà d'ella mateixa. Instal·la-la només si confies en qui la publica.",
		[VILNA_PRIVACY_GL] = "Chega moito máis alá de si mesma. Instálaa só se confías en quen a publica.",
		[VILNA_PRIVACY_EU] = "Bere mugetatik harago iristen da. Instalatu argitaratzailearengan konfiantza baduzu soilik.",
		[VILNA_PRIVACY_PT] = "Vai muito além de si própria. Instale-a apenas se confiar em quem a publica.",
	},
};

const gchar *
vilna_privacy_tier_name (VilnaPrivacyTier tier, VilnaPrivacyLang lang)
{
	return vilna_privacy_tier_names[tier][lang];
}

const gchar *
vilna_privacy_tier_sentence (VilnaPrivacyTier tier, VilnaPrivacyLang lang)
{
	return vilna_privacy_tier_sentences[tier][lang];
}
