# SPDX-License-Identifier: Apache-2.0
"""Common given names, so a name typed in lower case is still noticed.

A written-out list of our own: frequent given names in Vilna's 15 languages,
in Ukrainian and in Latin letters. Ukrainian case endings are built from the
nominative. The guard only asks the person when it finds a name, so an odd
extra form costs one question at most, and a missing name is not noticed.
"""

from __future__ import annotations

_UK = """
александр алла альона анастасія анатолій андрій анна антон арина артем артур
богдан богдана борис вадим валентин валентина валерій валерія василь вероніка
віктор вікторія віталій віталіна владислав владислава володимир всеволод
в'ячеслав галина ганна георгій григорій давид даниїл данило дарина дар'я денис
діана дмитро евеліна едуард елеонора єва євген євгенія єгор єлизавета жанна
захар зіновій зоряна іван іванна ігор ілля інна ірина карина катерина катя
кирило кіра костянтин ксенія лариса леся лілія любомир людмила максим
маргарита марина марія марко марта матвій мар'яна микита микола мирослав
мирослава михайло мілана назар наталія наталя настя нестор ніна оксана олег
олександр олександра олексій олена олеся ольга орест остап павло петро поліна
раїса ростислав руслан руслана саша світлана святослав семен сергій сніжана
соломія софія станіслав степан таміла тамара тарас таня тетяна тимофій тимур
уляна федір христина юлія юля юрій ярема ярина ярослав ярослава
"""

_LATIN = """
aaron adrian adriana agata agnieszka aitor alba alberto aleksander aleksandra
alejandro alessandro alessia alex alexander alexandra alexandre alice alicia
amelia ana anastasia andrea andreas andreea andrei andrew andrzej anna anne
anthony antoni antonio arnau asier barbora bartosz beatriz brais camille carla
carlos carmen carolina catalina charlotte chiara chloe christian christine
christoph claire claudia cristian cristina daniel daniela danielius dario david
davide denis denys diana diego dmitry dominik dorota dovile edoardo egle elena
elisa elizabeth emil emilia emilie emily emma enrique eric eva eve ewa fabio
federica felix fernando filip florian francesca francesco francisco francois
gabriel gabriele gabriella gintaras giorgia giovanni giulia giuseppe gonzalo
gorka grzegorz guillaume hannah hans heinz helena helmut henrique hugo ibai
igor iker ines ioana ion ionut irene irina isabel isabella ivan ivana iwona
izaskun jacek jakob jakub james jan jana janusz javier jean jennifer jessica
jiri jiří joan joanna joão john jonas jordi jorge jose joseph josé juan julia
julian julie julien jurgen justyna jürgen karl karolina katarina katarzyna
katharina kevin krzysztof kuba kristina kryštof laia lars laura lea lena leon
leonardo leonor lisa lluís lorenzo lucas lucia lucie lucía luis luisa lukas
lukasz luke maciej magda magdalena maite manon manuel marc marcel marcin marco
marek maren margarida maria marian marie marija marina marius marko marta martin
martina maría mateusz mathieu matteo matthias maxim mercè michael michal michele
miguel mihai mihaela mikel monica monika monique montserrat natalia nerea
nicola nicolas nicole nikola nikolai nils noemi nuria núria oksana olena olga
oliver olivia ondrej ondřej oriol oscar pablo paola patricia patrick patryk
paul paula paulina paulo pau pavel pawel paweł pedro peter petr petra petro
philippe pierre piotr rafael rafal rafał raluca ramona raphael raul richard
rimas robert roberto rodrigo roman rosa ruben rubén rui ruta rūta sabine sandra
sara sarah saulius sebastian sergei sergio serhii silvia simon simona sofia
sophie stefan stefano stephanie stephen susana susanne svetlana sylvie szymon
tatiana tereza teresa thomas tiago tobias tomas tomasz tomáš uxía valentina
valeria vanessa veronica verónica victor victoria viktor vincent violeta
vitalii vladimir vojtech vojtěch volodymyr wojciech wolfgang xabier xavier
xoán yannick yulia yuliia yuri yves zbigniew zofia zsofia
andriy anatolii bohdan dmytro halyna hanna ihor illia iryna kateryna kyrylo
liudmyla maksym mykola mykhailo nataliia nazar oleh oleksandr oleksandra
oleksii ostap pavlo ruslan sergiy serhiy solomiia svitlana taras tetiana
ulyana vadym viacheslav viktoriia vitaliy vladyslav yaroslav yevhen yurii
"""

# Also ordinary words: a name only when the word beside it looks like a surname.
_AMBIGUOUS = """
віра надія любов роман лев злата мила богдана лілія зоряна
will may mark grace rose hope bill pat max art ray
"""
AMBIGUOUS = frozenset(_AMBIGUOUS.split())

_SURNAME_ENDINGS = (
    "енко",
    "єнко",
    "енка",
    "єнка",
    "енку",
    "єнку",
    "чук",
    "щук",
    "чука",
    "ський",
    "цький",
    "ська",
    "цька",
    "ського",
    "цького",
    "enko",
    "chuk",
    "wicz",
    "ński",
    "nski",
    "escu",
    "ovič",
    "ová",
)

_PATRONYMIC_ENDINGS = (
    "йович",
    "ійович",
    "ович",
    "йовича",
    "овича",
    "івна",
    "ївна",
    "івни",
    "ївни",
    "івну",
    "ївну",
    "ovych",
    "ivna",
    "yivna",
)


def _uk_forms(name: str) -> set[str]:
    """The nominative and the usual case forms of a Ukrainian given name."""
    if name.endswith("ія"):
        stem = name[:-1]
        endings = ("я", "ї", "ю", "єю", "є")
    elif name.endswith("я"):
        stem = name[:-1]
        endings = ("я", "і", "ї", "ю", "ею", "єю")
    elif name.endswith("а"):
        stem = name[:-1]
        endings = ("а", "и", "і", "у", "ою", "о")
    elif name.endswith("о"):
        stem = name[:-1]
        endings = ("о", "а", "у", "ові", "ом")
    elif name.endswith(("й", "ь")):
        stem = name[:-1]
        endings = (name[-1], "я", "ю", "єві", "єм", "ем", "еві")
    else:
        stem = name
        endings = ("", "а", "у", "ові", "ом", "е", "я", "ю", "ем", "еві")
    forms = {stem + ending for ending in endings} | {name}
    # Ольга — Ользі.
    softer = {"г": "з", "к": "ц", "х": "с"}.get(stem[-1:])
    if softer and name.endswith("а"):
        forms.add(stem[:-1] + softer + "і")
    return forms


GIVEN_NAMES: frozenset[str] = frozenset(
    {form for name in _UK.split() for form in _uk_forms(name)} | set(_LATIN.split())
)


def looks_like_surname(word: str) -> bool:
    """True for a word with a distinctive family-name ending."""
    return len(word) >= 5 and word.endswith(_SURNAME_ENDINGS)


def looks_like_patronymic(word: str) -> bool:
    """True for a Ukrainian patronymic."""
    return len(word) >= 7 and word.endswith(_PATRONYMIC_ENDINGS)
