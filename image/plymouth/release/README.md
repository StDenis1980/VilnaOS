# Шар випуску на екрані завантаження

Підпис поточного випуску Vilna (знак і назва), дрібно внизу кожного екрана Plymouth: завантаження, пароль диска, вимкнення, перезапуск. Зараз це **Blavet** (рибалочка в колі й слово «Blavet»).

Шар лежить окремо, щоб наступний випуск змінив лише його:

| Що | Де |
| --- | --- |
| Підпис, одна картинка 268×68 (удвічі більша за місце на кадрі 134×34) | [`docs/design/plymouth/blavet/label.png`](../../../docs/design/plymouth/blavet/label.png), Дмитро Сізьмін, CC-BY-SA-4.0. У тарбол пакета потрапляє в `blavet/` (`obs/tools/obs_sync.py`) |
| Кути з волошками випуску | `corner-bl.png`, `corner-tr.png` у тій самій теці; місця на кадрі — `CORNER_*` у [`../vilna.script`](../vilna.script) |
| Назва випуску | рядок `RELEASE_NAME` на початку `../vilna.script`; має збігатися з `VERSION_CODENAME` у [`os-release`](../../../obs/packages/Vilna-release/os-release). Скрипт малює її текстом лише без `label.png` |
| Знак випуску для інших місць | [`docs/design/blavet/svg/blavet-mark-dark-bg.svg`](../../../docs/design/blavet/svg/blavet-mark-dark-bg.svg) |
