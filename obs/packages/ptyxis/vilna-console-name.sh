#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Names the Vilna terminal «Console» («Консоль» and so on) instead of
# upstream's generic «Terminal» (Denys, 2026-12-02).
#
#   vilna-console-name.sh po PO_DIR        in %prep, before meson
#   vilna-console-name.sh desktop FILE     in %install, the .desktop file
#   vilna-console-name.sh metainfo FILE    in %install, the metainfo file
#
# With -Dgeneric=terminal Ptyxis calls itself _("Terminal") (the .desktop
# Name, the metainfo name and the program name come from that one msgid),
# so "po" sets the msgstr of msgid "Terminal" in the main languages of
# ADR 0009 and adds an English catalogue for «Console». An entry that
# Ptyxis does not have yet is added, a fuzzy one is made exact. The other
# languages keep upstream's word for «Terminal».
#
# "desktop" renames the English Name and keeps the old word findable: a
# search for «термінал» or «terminal» still finds Console (Gloxi and the
# docs say «у терміналі»).
set -eu

# lang|name|search word for the old name (lower case)
NAMES='en|Console|terminal
uk|Консоль|термінал
es|Consola|terminal
pl|Konsola|terminal
de|Konsole|terminal
fr|Console|terminal
it|Console|terminale
ro|Consolă|terminal
cs|Konzole|terminál
lt|Konsolė|terminalas
ca|Consola|terminal
ca@valencia|Consola|terminal
gl|Consola|terminal
eu|Kontsola|terminala
pt|Consola|terminal'

po() {
    dir=$1
    echo "$NAMES" | while IFS='|' read -r lang name _; do
        file="$dir/$lang.po"
        if [ ! -f "$file" ]; then
            printf 'msgid ""\nmsgstr ""\n"Language: %s\\n"\n"MIME-Version: 1.0\\n"\n"Content-Type: text/plain; charset=UTF-8\\n"\n"Content-Transfer-Encoding: 8bit\\n"\n' \
                "$lang" > "$file"
        fi
        grep -qx "$lang" "$dir/LINGUAS" || echo "$lang" >> "$dir/LINGUAS"
        # Paragraph mode: one entry per record. In the entry whose msgid is
        # exactly "Terminal", the msgstr (and its continuation lines) becomes
        # the Vilna name and a fuzzy flag goes.
        awk -v name="$name" '
            BEGIN { RS = ""; ORS = "\n\n"; found = 0 }
            {
                n = split($0, line, "\n")
                if (!index($0, "\nmsgid \"Terminal\"\n") && line[1] != "msgid \"Terminal\"") { print; next }
                out = ""; skip = 0
                for (i = 1; i <= n; i++) {
                    l = line[i]
                    if (skip && l ~ /^"/) continue
                    skip = 0
                    if (l ~ /^#,/) {
                        sub(/ fuzzy,?/, "", l); sub(/,$/, "", l)
                        if (l == "#,") continue
                    }
                    if (l ~ /^msgstr /) { l = "msgstr \"" name "\""; skip = 1 }
                    out = out (out == "" ? "" : "\n") l
                }
                print out; found = 1
            }
            END { if (!found) printf "msgid \"Terminal\"\nmsgstr \"%s\"\n", name }
        ' "$file" > "$file.vilna"
        mv "$file.vilna" "$file"
    done
}

desktop() {
    file=$1
    # The English name; the translated ones come from the catalogues.
    sed -i '/^\[Desktop Entry\]/,/^\[/ s/^Name=Terminal$/Name=Console/' "$file"
    echo "$NAMES" | while IFS='|' read -r lang _ word; do
        if [ "$lang" = en ]; then key='Keywords'; else key="Keywords\\[$lang\\]"; fi
        # A language without its own Keywords used the English ones: it
        # gets those and the word, so it loses none.
        awk -v key="$key" -v plain="$(echo "$key" | tr -d '\\')" -v word="$word" '
            function add() {
                if (entry && !done) {
                    extra = index(tolower(base), word ";") ? "" : word ";"
                    print plain "=" base extra; done = 1
                }
            }
            BEGIN { entry = 0; done = 0; base = ""; blank = 0 }
            /^$/ { blank++; next }
            /^\[/ { add(); entry = ($0 == "[Desktop Entry]") }
            {
                for (; blank > 0; blank--) print ""
            }
            entry && /^Keywords=/ {
                base = substr($0, 10)
                if (base != "" && base !~ /;$/) base = base ";"
            }
            entry && $0 ~ "^" key "=" {
                done = 1
                if (index(tolower($0), word ";") == 0) {
                    if ($0 !~ /;$/) $0 = $0 ";"
                    $0 = $0 word ";"
                }
            }
            { print }
            END { add(); for (; blank > 0; blank--) print "" }
        ' "$file" > "$file.vilna"
        mv "$file.vilna" "$file"
    done
}

metainfo() {
    sed -i 's|<name>Terminal</name>|<name>Console</name>|' "$1"
}

case "${1:-}" in
    po) po "$2" ;;
    desktop) desktop "$2" ;;
    metainfo) metainfo "$2" ;;
    *) echo "usage: $0 po DIR | desktop FILE | metainfo FILE" >&2; exit 2 ;;
esac
