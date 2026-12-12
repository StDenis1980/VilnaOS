# Безпека / Security

Про вразливості у Vilna OS, Gloxi чи Sandro повідомляйте **приватно**: [GitHub Security Advisories](https://github.com/StDenis1980/VilnaOS/security/advisories/new). Не відкривайте для цього публічний issue. Намагаємося відповісти протягом тижня; мови — українська, англійська, іспанська.

Please report vulnerabilities in Vilna OS, Gloxi or Sandro **privately** through [GitHub Security Advisories](https://github.com/StDenis1980/VilnaOS/security/advisories/new), not in a public issue. We try to reply within a week, in Ukrainian, English or Spanish.

Gloxi 0.1 is a preview: in a regular Linux session Sandro runs in the same sandbox as Gloxi and does not give the guarantees it will have in Vilna OS. Reports about that boundary are still welcome.

## SBOM

Кожен випуск має перелік складових (SBOM) у форматі CycloneDX 1.6 JSON поруч із файлами випуску на [GitHub Releases](https://github.com/StDenis1980/VilnaOS/releases): для Gloxi — `gloxi-<версія>.cdx.json`. Що в ньому і як його зробити самому: [`docs/sbom.md`](docs/sbom.md).

Every release carries a software bill of materials (SBOM) in CycloneDX 1.6 JSON next to the release files on [GitHub Releases](https://github.com/StDenis1980/VilnaOS/releases); for Gloxi it is `gloxi-<version>.cdx.json`. What it contains and how to build it yourself: [`docs/sbom.md`](docs/sbom.md).
