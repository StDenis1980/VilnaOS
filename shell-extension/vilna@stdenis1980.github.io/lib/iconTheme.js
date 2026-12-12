// SPDX-License-Identifier: GPL-3.0-or-later
//
// Which Vilna icon theme to use (pure logic; request of Denys, 2.12.2026).
//
// GNOME has one icon theme (org.gnome.desktop.interface icon-theme) for
// both styles: it recolours only the symbolic icons, never the coloured
// program icons in the dock and the app grid. So each Vilna icon style
// comes as a pair, one theme for the light style and one for the dark
// (package vilna-icon-theme), and the extension sets the theme of the pair
// that matches the system's style.

export const ICON_STYLES = ['classic', 'contrast', 'flat'];

// style -> [theme for the light style, theme for the dark style].
// The flat Vilna theme has no coloured program icons, so one theme serves both.
export const ICON_THEME_PAIRS = {
    classic: ['Vilna-Classic', 'Vilna-Classic-Dark'],
    contrast: ['Vilna-Contrast', 'Vilna-Contrast-Dark'],
    flat: ['Vilna', 'Vilna'],
};

// The themes the extension may replace; any other is the person's own choice.
export const VILNA_ICON_THEMES = [...new Set(Object.values(ICON_THEME_PAIRS).flat())];

// The theme for the setting and the system's state. GNOME's High Contrast
// (Accessibility) asks for the contrast icons when followHighContrast is on.
export function iconThemeFor({style, colorScheme, highContrast = false, followHighContrast = true}) {
    if (!ICON_STYLES.includes(style))
        style = 'classic';
    if (highContrast && followHighContrast)
        style = 'contrast';
    const [light, dark] = ICON_THEME_PAIRS[style];
    return colorScheme === 'prefer-dark' ? dark : light;
}

// The theme to set now, or null to leave it. A theme that is not Vilna's
// is the person's choice and stays, unless they have just picked a Vilna
// style in the Vilna settings (claim).
export function nextIconTheme(current, state, claim = false) {
    if (!claim && !VILNA_ICON_THEMES.includes(current))
        return null;
    const wanted = iconThemeFor(state);
    return wanted === current ? null : wanted;
}

// The words of the Icons page, in the languages of Vilna (ADR 0009; the
// extension has no gettext catalogue of its own).
const UI_KEYS = ['page', 'group', 'groupHint', 'style', 'follow', 'followHint', 'foreign'];

// "uk_UA.UTF-8" → "uk"; Valencian, "ca_ES.UTF-8@valencia" → "ca@valencia".
function languageCode(name) {
    const s = String(name);
    const code = s.split(/[_.@-]/)[0].toLowerCase();
    return code === 'ca' && /@valencia/i.test(s) ? 'ca@valencia' : code;
}

const ICON_TEXT = {
    en: {
        ui: ['Icons', 'Icon style',
            'Each style has a light and a dark set; Vilna switches between them with the light or dark style of the system.',
            'Style', 'High contrast with Accessibility',
            'When High Contrast is on in the Accessibility settings, use the high-contrast icons',
            'Another icon theme is in use. Click here to go back to the Vilna icons.'],
        styles: ['Classic', 'High contrast', 'Flat'],
    },
    uk: {
        ui: ['Значки', 'Стиль значків',
            'У кожного стилю є світлий і темний набір; Вільна перемикає їх разом зі світлим чи темним режимом системи.',
            'Стиль', 'Контрастні разом із «Високим контрастом»',
            'Коли в налаштуваннях доступності ввімкнено «Високий контраст», показувати контрастні значки',
            'Зараз вибрано іншу тему значків. Натисніть тут, щоб повернути значки Вільна.'],
        styles: ['Класичні', 'Контрастні', 'Плоскі'],
    },
    es: {
        ui: ['Iconos', 'Estilo de los iconos',
            'Cada estilo tiene un juego claro y otro oscuro; Vilna cambia entre ellos con el estilo claro u oscuro del sistema.',
            'Estilo', 'Alto contraste con Accesibilidad',
            'Cuando el alto contraste está activado en Accesibilidad, usar los iconos de alto contraste',
            'Se está usando otro tema de iconos. Pulse aquí para volver a los iconos de Vilna.'],
        styles: ['Clásicos', 'Alto contraste', 'Planos'],
    },
    pl: {
        ui: ['Ikony', 'Styl ikon',
            'Każdy styl ma zestaw jasny i ciemny; Vilna przełącza je razem z jasnym lub ciemnym stylem systemu.',
            'Styl', 'Wysoki kontrast razem z Dostępnością',
            'Gdy w ustawieniach dostępności włączony jest wysoki kontrast, używaj ikon o wysokim kontraście',
            'Używany jest inny motyw ikon. Kliknij tutaj, aby wrócić do ikon Vilna.'],
        styles: ['Klasyczne', 'Wysoki kontrast', 'Płaskie'],
    },
    de: {
        ui: ['Symbole', 'Symbolstil',
            'Jeder Stil hat einen hellen und einen dunklen Satz; Vilna wechselt sie mit dem hellen oder dunklen Stil des Systems.',
            'Stil', 'Hoher Kontrast mit Barrierefreiheit',
            'Wenn in der Barrierefreiheit „Hoher Kontrast“ an ist, kontrastreiche Symbole verwenden',
            'Ein anderes Symbolthema ist aktiv. Klicken Sie hier, um zu den Vilna-Symbolen zurückzukehren.'],
        styles: ['Klassisch', 'Hoher Kontrast', 'Flach'],
    },
    fr: {
        ui: ['Icônes', 'Style des icônes',
            'Chaque style a un jeu clair et un jeu sombre ; Vilna passe de l’un à l’autre avec le style clair ou sombre du système.',
            'Style', 'Contraste élevé avec l’Accessibilité',
            'Quand le contraste élevé est activé dans l’Accessibilité, utiliser les icônes à contraste élevé',
            'Un autre thème d’icônes est utilisé. Cliquez ici pour revenir aux icônes de Vilna.'],
        styles: ['Classiques', 'Contraste élevé', 'Plates'],
    },
    it: {
        ui: ['Icone', 'Stile delle icone',
            'Ogni stile ha un set chiaro e uno scuro; Vilna li cambia insieme allo stile chiaro o scuro del sistema.',
            'Stile', 'Contrasto elevato con Accessibilità',
            'Quando il contrasto elevato è attivo in Accessibilità, usare le icone ad alto contrasto',
            'È in uso un altro tema di icone. Fai clic qui per tornare alle icone di Vilna.'],
        styles: ['Classiche', 'Contrasto elevato', 'Piatte'],
    },
    ro: {
        ui: ['Pictograme', 'Stilul pictogramelor',
            'Fiecare stil are un set luminos și unul întunecat; Vilna le schimbă odată cu stilul luminos sau întunecat al sistemului.',
            'Stil', 'Contrast ridicat odată cu Accesibilitatea',
            'Când contrastul ridicat este pornit în Accesibilitate, folosește pictogramele cu contrast ridicat',
            'Este folosită altă temă de pictograme. Faceți clic aici pentru a reveni la pictogramele Vilna.'],
        styles: ['Clasice', 'Contrast ridicat', 'Plate'],
    },
    cs: {
        ui: ['Ikony', 'Styl ikon',
            'Každý styl má světlou a tmavou sadu; Vilna je přepíná spolu se světlým nebo tmavým stylem systému.',
            'Styl', 'Vysoký kontrast spolu s Přístupností',
            'Když je v Přístupnosti zapnutý vysoký kontrast, použít kontrastní ikony',
            'Používá se jiný motiv ikon. Klepnutím sem se vrátíte k ikonám Vilna.'],
        styles: ['Klasické', 'Vysoký kontrast', 'Ploché'],
    },
    lt: {
        ui: ['Piktogramai', 'Piktogramų stilius',
            'Kiekvienas stilius turi šviesų ir tamsų rinkinį; „Vilna“ juos keičia kartu su šviesiu ar tamsiu sistemos stiliumi.',
            'Stilius', 'Didelis kontrastas kartu su Prieinamumu',
            'Kai prieinamumo nustatymuose įjungtas didelis kontrastas, naudoti didelio kontrasto piktogramas',
            'Naudojama kita piktogramų tema. Spustelėkite čia, kad grįžtumėte prie „Vilna“ piktogramų.'],
        styles: ['Klasikiniai', 'Didelis kontrastas', 'Plokšti'],
    },
    ca: {
        ui: ['Icones', 'Estil de les icones',
            'Cada estil té un joc clar i un de fosc; Vilna canvia entre ells amb l’estil clar o fosc del sistema.',
            'Estil', 'Contrast alt amb Accessibilitat',
            'Quan el contrast alt està activat a Accessibilitat, fer servir les icones de contrast alt',
            'S’està fent servir un altre tema d’icones. Feu clic aquí per tornar a les icones de Vilna.'],
        styles: ['Clàssiques', 'Contrast alt', 'Planes'],
    },
    'ca@valencia': {
        ui: ['Icones', 'Estil de les icones',
            'Cada estil té un joc clar i un de fosc; Vilna canvia entre ells amb l’estil clar o fosc del sistema.',
            'Estil', 'Contrast alt amb Accessibilitat',
            'Quan el contrast alt està activat en Accessibilitat, utilitzar les icones de contrast alt',
            'S’està utilitzant un altre tema d’icones. Feu clic ací per a tornar a les icones de Vilna.'],
        styles: ['Clàssiques', 'Contrast alt', 'Planes'],
    },
    gl: {
        ui: ['Iconas', 'Estilo das iconas',
            'Cada estilo ten un xogo claro e outro escuro; Vilna cambia entre eles co estilo claro ou escuro do sistema.',
            'Estilo', 'Contraste alto con Accesibilidade',
            'Cando o contraste alto está activado en Accesibilidade, usar as iconas de contraste alto',
            'Estase a usar outro tema de iconas. Prema aquí para volver ás iconas de Vilna.'],
        styles: ['Clásicas', 'Contraste alto', 'Planas'],
    },
    eu: {
        ui: ['Ikonoak', 'Ikonoen estiloa',
            'Estilo bakoitzak joko argi bat eta ilun bat ditu; Vilnak sistemaren estilo argi edo ilunarekin batera aldatzen ditu.',
            'Estiloa', 'Kontraste handia Irisgarritasunarekin',
            'Irisgarritasunean kontraste handia aktibatuta dagoenean, erabili kontraste handiko ikonoak',
            'Beste ikono-gai bat erabiltzen ari da. Egin klik hemen Vilnaren ikonoetara itzultzeko.'],
        styles: ['Klasikoak', 'Kontraste handia', 'Lauak'],
    },
    pt: {
        ui: ['Ícones', 'Estilo dos ícones',
            'Cada estilo tem um conjunto claro e outro escuro; o Vilna alterna-os com o estilo claro ou escuro do sistema.',
            'Estilo', 'Alto contraste com a Acessibilidade',
            'Quando o alto contraste está ativado na Acessibilidade, usar os ícones de alto contraste',
            'Está a ser usado outro tema de ícones. Clique aqui para voltar aos ícones do Vilna.'],
        styles: ['Clássicos', 'Alto contraste', 'Planos'],
    },
};

export const ICON_LANGUAGES = Object.keys(ICON_TEXT);

// languageNames: GLib.get_language_names(), most wanted first.
export function iconText(languageNames) {
    let code = 'en';
    for (const name of languageNames ?? []) {
        const c = languageCode(name);
        if (ICON_TEXT[c]) {
            code = c;
            break;
        }
    }
    const t = ICON_TEXT[code];
    return {
        ...Object.fromEntries(UI_KEYS.map((key, i) => [key, t.ui[i]])),
        styles: Object.fromEntries(ICON_STYLES.map((style, i) => [style, t.styles[i]])),
    };
}

// Languages whose tables are not the right length (a test keeps this empty).
export function checkIconTables() {
    return ICON_LANGUAGES.filter(code => {
        const t = ICON_TEXT[code];
        return t.ui.length !== UI_KEYS.length || t.styles.length !== ICON_STYLES.length;
    });
}
