// SPDX-License-Identifier: GPL-3.0-or-later
//
// Live wallpapers: which one, and when it may move. Pure logic.

export const SCENES = ['off', 'field', 'hole', 'pond', 'winter', 'silk', 'rain', 'pencil'];

export const sceneName = value => SCENES.includes(value) ? value : 'off';

/**
 * One digit a monitor for the renderer: «1» the picture moves, «0» it
 * stands still. Still everywhere on battery, on the lock screen and with
 * animations off or reduced motion; still on a monitor under a fullscreen
 * window.
 */
export function motionLine({onBattery, locked, calm, fullscreen}) {
    return fullscreen.map(full => onBattery || locked || calm || full ? '0' : '1').join('');
}

// A renderer that keeps ending is not started again and again.
export function mayRestart(ends, now, limit = 3, windowMs = 60000) {
    return ends.filter(at => now - at < windowMs).length < limit;
}

export function monitorIndex(title, monitors) {
    const match = /^vilna-live-wallpaper:(\d+)$/.exec(title ?? '');
    const index = match ? Number(match[1]) : -1;
    return index >= 0 && index < monitors ? index : -1;
}

// title, hint, off, then the names of SCENES after 'off'.
const TEXT = {
    en: ['Live wallpaper', 'Stands still on battery and under a fullscreen window', 'Off', 'Cornflower field', 'Black hole', 'Pond', 'Winter forest', 'Silk', 'Rain on glass', 'Pencil'],
    uk: ['Живі шпалери', 'Стоять нерухомо на батареї та під повноекранним вікном', 'Вимкнено', 'Волошкове поле', 'Чорна діра', 'Ставок', 'Зимовий ліс', 'Шовк', 'Дощ на склі', 'Олівець'],
    es: ['Fondo animado', 'Se detiene con batería y bajo una ventana a pantalla completa', 'Desactivado', 'Campo de acianos', 'Agujero negro', 'Estanque', 'Bosque de invierno', 'Seda', 'Lluvia en el cristal', 'Lápiz'],
    pl: ['Animowana tapeta', 'Nieruchoma na baterii i pod oknem na pełnym ekranie', 'Wyłączona', 'Pole chabrów', 'Czarna dziura', 'Staw', 'Zimowy las', 'Jedwab', 'Deszcz na szybie', 'Ołówek'],
    de: ['Bewegtes Hintergrundbild', 'Steht im Akkubetrieb und unter einem Vollbildfenster still', 'Aus', 'Kornblumenfeld', 'Schwarzes Loch', 'Teich', 'Winterwald', 'Seide', 'Regen auf Glas', 'Bleistift'],
    fr: ['Fond d’écran animé', 'Immobile sur batterie et sous une fenêtre en plein écran', 'Désactivé', 'Champ de bleuets', 'Trou noir', 'Étang', 'Forêt d’hiver', 'Soie', 'Pluie sur la vitre', 'Crayon'],
    it: ['Sfondo animato', 'Resta fermo a batteria e sotto una finestra a schermo intero', 'Disattivato', 'Campo di fiordalisi', 'Buco nero', 'Stagno', 'Bosco d’inverno', 'Seta', 'Pioggia sul vetro', 'Matita'],
    ro: ['Fundal animat', 'Stă pe loc pe baterie și sub o fereastră pe tot ecranul', 'Oprit', 'Câmp de albăstrele', 'Gaură neagră', 'Iaz', 'Pădure iarna', 'Mătase', 'Ploaie pe geam', 'Creion'],
    cs: ['Živá tapeta', 'Na baterii a pod oknem na celou obrazovku se nehýbe', 'Vypnuto', 'Pole chrp', 'Černá díra', 'Rybník', 'Zimní les', 'Hedvábí', 'Déšť na skle', 'Tužka'],
    lt: ['Judantis darbalaukio fonas', 'Naudojant akumuliatorių ir po viso ekrano langu nejuda', 'Išjungta', 'Rugiagėlių laukas', 'Juodoji skylė', 'Tvenkinys', 'Žiemos miškas', 'Šilkas', 'Lietus ant stiklo', 'Pieštukas'],
    ca: ['Fons animat', 'S’atura amb bateria i sota una finestra a pantalla completa', 'Desactivat', 'Camp de blauets', 'Forat negre', 'Estany', 'Bosc d’hivern', 'Seda', 'Pluja al vidre', 'Llapis'],
    'ca@valencia': ['Fons animat', 'S’atura amb bateria i davall d’una finestra a pantalla completa', 'Desactivat', 'Camp de blavets', 'Forat negre', 'Estany', 'Bosc d’hivern', 'Seda', 'Pluja en el vidre', 'Llapis'],
    gl: ['Fondo animado', 'Detense con batería e baixo unha xanela a pantalla completa', 'Desactivado', 'Campo de fiúncas azuis', 'Burato negro', 'Estanque', 'Bosque de inverno', 'Seda', 'Chuvia no cristal', 'Lapis'],
    eu: ['Horma-paper animatua', 'Bateriarekin eta pantaila osoko leiho baten azpian geldi dago', 'Desaktibatuta', 'Nabar-lore zelaia', 'Zulo beltza', 'Urmaela', 'Neguko basoa', 'Zeta', 'Euria beiran', 'Arkatza'],
    pt: ['Fundo animado', 'Fica parado com bateria e sob uma janela em ecrã inteiro', 'Desativado', 'Campo de centáureas', 'Buraco negro', 'Lago', 'Floresta de inverno', 'Seda', 'Chuva no vidro', 'Lápis'],
};

export const LANGUAGES = Object.keys(TEXT);

export function liveText(language) {
    const [title, hint, ...names] = TEXT[language] ?? TEXT.en;
    return {title, hint, names};
}
