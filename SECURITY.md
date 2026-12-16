# Безпека / Security

Про вразливості у Vilna OS, Gloxi чи Sandro повідомляйте **приватно**: [GitHub Security Advisories](https://github.com/StDenis1980/VilnaOS/security/advisories/new). Не відкривайте для цього публічний issue. Якщо облікового запису GitHub немає — напишіть на [security@vilnaos.com](mailto:security@vilnaos.com). Намагаємося відповісти протягом тижня; мови — українська, англійська, іспанська.

Please report vulnerabilities in Vilna OS, Gloxi or Sandro **privately** through [GitHub Security Advisories](https://github.com/StDenis1980/VilnaOS/security/advisories/new), not in a public issue. If you have no GitHub account, write to [security@vilnaos.com](mailto:security@vilnaos.com). We try to reply within a week, in Ukrainian, English or Spanish.

Gloxi 0.1 is a preview: in a regular Linux session Sandro runs in the same sandbox as Gloxi and does not give the guarantees it will have in Vilna OS. Reports about that boundary are still welcome.

## Політика скоординованого розкриття (CVD)

1. **Звіт.** Приватно, через форму GitHub або на security@vilnaos.com. Опишіть, що зачеплено (ОС, Gloxi, Sandro, шлюз приватності, установник, сайт), версію, кроки відтворення й можливий наслідок. Не надсилайте чужих особистих даних. Подробиці експлойту краще слати через форму GitHub, а не відкритою поштою: шифрування пошти (OpenPGP) ми поки не пропонуємо.
2. **Підтвердження.** Протягом 7 днів.
3. **Оцінка.** Перевіряємо, чи це вразливість і наскільки серйозна, і повідомляємо вам рішення.
4. **Виправлення.** Робимо в приватній гілці й погоджуємо з вами дату розкриття. За замовчуванням розкриваємо не пізніше ніж через 90 днів після звіту, раніше — коли виправлення вже вийшло.
5. **Бюлетень.** Після виходу виправлення публікуємо бюлетень (GitHub Security Advisory; за потреби просимо CVE через GitHub): що зачеплено, наскільки серйозно, як оновитися. Якщо вразливість уже використовують зловмисники, діємо швидше й попереджаємо користувачів, щойно є спосіб захиститися.
6. **Подяка.** З вашої згоди називаємо вас у бюлетені. Грошових винагород немає.

Вразливості в пакетах openSUSE, на яких стоїть Vilna, передаємо команді безпеки openSUSE/SUSE; ви можете повідомити їх і напряму. Для дослідників, які діють добросовісно, дотримуються цієї політики й не шкодять користувачам, ми не вважаємо дослідження порушенням і не звертаємося до правоохоронців.

## Як ми виправляємо вразливості

Виправлення робимо в приватній гілці, перевіряємо в CI й випускаємо оновленням: пакети Vilna оновлюються разом з образом (незмінна основа, знімки btrfs дозволяють відкотитися), Gloxi — новим випуском. Безпекові виправлення не змішуємо з функціональними, де це технічно можливо. Оновлення безпеки **безкоштовні**. Оновлення надходять із підписаних сховищ (сховище Flatpak Vilna підписане ключем проєкту, пакети з openSUSE Build Service — ключем сервісу), а випуски Gloxi мають суми SHA-256 і SBOM. Кожне безпекове оновлення лишається доступним протягом усього періоду підтримки, не менше десяти років або стільки, скільки триває підтримка, якщо вона довша.

## Підтримувані версії й строк підтримки

Безпекові виправлення отримують поточний стабільний випуск і попередній. Попередні випуски (preview, alpha, beta) не підтримуються: це перевірка, а не продукт для щоденного користування. Строк підтримки кожного випуску буде названо з місяцем і роком у примітках до випуску; він не буде коротшим за п'ять років від першого стабільного випуску. Дату першого стабільного випуску ще не визначено, тому кінця підтримки поки немає.

## Вразливості, що їх використовують, і серйозні інциденти

Для Vilna обов'язок повідомляти за статтею 14 Cyber Resilience Act залежить від того, чи ми «виробник» у сенсі CRA, а це проєкт з'ясовує з юристом. Поки це не вирішено, ми готуємося як для виробника: про вразливість, що її активно використовують, і про серйозний інцидент у безпеці продукту ми повідомляємо CSIRT-координатору (для Іспанії це INCIBE-CERT) і ENISA через єдину платформу звітування: раннє попередження до 24 годин, повідомлення до 72 годин, підсумковий звіт до 14 днів після появи виправлення (для інциденту — до місяця). Внутрішній порядок: [`docs/cra-vulnerabilities.md`](docs/cra-vulnerabilities.md). Користувачів попереджаємо бюлетенем, а коли готовий, ще й машиночитним VEX-документом (OpenVEX, генерує [`tools/vex.py`](tools/vex.py)).

## Coordinated vulnerability disclosure (CVD) policy

1. **Report.** Privately, through the GitHub form or at security@vilnaos.com. Describe what is affected (OS, Gloxi, Sandro, privacy gateway, installer, website), the version, steps to reproduce and the possible impact. Please do not send other people's personal data. Send exploit details through the GitHub form rather than plain email: we do not offer encrypted email (OpenPGP) yet.
2. **Acknowledgement.** Within 7 days.
3. **Assessment.** We check whether it is a vulnerability and how severe, and tell you our decision.
4. **Fix.** We fix it in a private branch and agree a disclosure date with you. By default we disclose no later than 90 days after your report, sooner when the fix is already out.
5. **Advisory.** Once the fix is released we publish an advisory (a GitHub Security Advisory; where appropriate we request a CVE through GitHub): what is affected, how severe, how to update. If attackers are already exploiting the issue, we move faster and warn users as soon as there is a way to protect themselves.
6. **Credit.** With your consent we name you in the advisory. There are no monetary rewards.

Vulnerabilities in the openSUSE packages Vilna is built on are passed to the openSUSE/SUSE security team; you may also report them there directly. For researchers who act in good faith, follow this policy and do not harm users, we do not treat the research as a violation and do not refer it to law enforcement.

## How we fix vulnerabilities

Fixes are made in a private branch, checked in CI and released as an update: Vilna packages update together with the image (an immutable base; btrfs snapshots allow a rollback), Gloxi with a new release. We keep security fixes apart from feature changes where that is technically possible. Security updates are **free of charge**. Updates come from signed repositories (the Vilna Flatpak repository is signed with the project key, packages from the openSUSE Build Service with the service key), and Gloxi releases carry SHA-256 sums and an SBOM. Every security update stays available for the whole support period, and for at least ten years or as long as support lasts if that is longer.

## Supported versions and support period

Security fixes go to the current stable release and the one before it. Earlier releases (preview, alpha, beta) are not supported: they are for testing, not for daily use. The support period of each release will be named with month and year in its release notes; it will not be shorter than five years from the first stable release. The date of the first stable release is not set yet, so there is no end of support yet.

## Actively exploited vulnerabilities and severe incidents

Whether the reporting duty in Article 14 of the Cyber Resilience Act applies to Vilna depends on whether we are a "manufacturer" under the CRA, which the project is clarifying with a lawyer. Until that is settled we prepare as if we were: for an actively exploited vulnerability or a severe incident affecting product security we report to the coordinating CSIRT (INCIBE-CERT for Spain) and to ENISA through the single reporting platform: an early warning within 24 hours, a notification within 72 hours and a final report within 14 days after a fix is available (for an incident, within a month). The internal procedure is in [`docs/cra-vulnerabilities.md`](docs/cra-vulnerabilities.md). We warn users with an advisory and, when ready, a machine-readable VEX document (OpenVEX, built by [`tools/vex.py`](tools/vex.py)).

## SBOM

Кожен випуск має перелік складових (SBOM) у форматі CycloneDX 1.6 JSON поруч із файлами випуску на [GitHub Releases](https://github.com/StDenis1980/VilnaOS/releases): для Gloxi — `gloxi-<версія>.cdx.json`. Що в ньому і як його зробити самому: [`docs/sbom.md`](docs/sbom.md).

Every release carries a software bill of materials (SBOM) in CycloneDX 1.6 JSON next to the release files on [GitHub Releases](https://github.com/StDenis1980/VilnaOS/releases); for Gloxi it is `gloxi-<version>.cdx.json`. What it contains and how to build it yourself: [`docs/sbom.md`](docs/sbom.md).
