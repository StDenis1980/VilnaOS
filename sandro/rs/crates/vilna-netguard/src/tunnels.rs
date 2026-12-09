// SPDX-License-Identifier: GPL-3.0-or-later
//! The VPN profiles NetworkManager keeps, so Gloxi can bring one up or down.
//!
//! The list comes from `nmcli -t -f NAME,TYPE connection show`: only
//! `wireguard` and `vpn` connections are VPNs, and a request can name only a
//! profile that is in this list. The person's keys stay in NetworkManager;
//! nothing here reads or prints them.

use std::collections::BTreeSet;

/// Longer names are cut: NetworkManager allows more, a prompt does not need it.
pub const MAX_NAME: usize = 64;
/// More profiles than anybody keeps; a longer list is cut.
pub const MAX_PROFILES: usize = 64;
/// The name that means the Mullvad app's own service, not a NetworkManager profile.
pub const MULLVAD: &str = "mullvad";

/// `nmcli -t` separates fields with `:` and writes a literal `:` or `\` as `\:` or `\\`.
fn split_fields(line: &str) -> Vec<String> {
    let mut fields = vec![String::new()];
    let mut chars = line.chars();
    while let Some(c) = chars.next() {
        match c {
            '\\' => {
                if let (Some(next), Some(last)) = (chars.next(), fields.last_mut()) {
                    last.push(next);
                }
            }
            ':' => fields.push(String::new()),
            c => {
                if let Some(last) = fields.last_mut() {
                    last.push(c);
                }
            }
        }
    }
    fields
}

/// A name safe to pass to `nmcli` and to show: printable, not option-like, not too long.
pub fn is_profile_name(name: &str) -> bool {
    !name.is_empty()
        && name.chars().count() <= MAX_NAME
        && !name.starts_with('-')
        && name.trim() == name
        && name.chars().all(|c| !c.is_control())
}

/// The VPN profiles in `nmcli -t -f NAME,TYPE connection show`, in order, without copies.
pub fn parse_profiles(text: &str) -> Vec<String> {
    let mut seen = BTreeSet::new();
    let mut out = Vec::new();
    for line in text.lines() {
        let fields = split_fields(line);
        let [name, kind] = fields.as_slice() else {
            continue;
        };
        if !matches!(kind.as_str(), "wireguard" | "vpn") || !is_profile_name(name) {
            continue;
        }
        if name.eq_ignore_ascii_case(MULLVAD) {
            continue; // that word is reserved for the Mullvad app
        }
        if seen.insert(name.clone()) {
            out.push(name.clone());
            if out.len() >= MAX_PROFILES {
                break;
            }
        }
    }
    out
}

/// The names in `nmcli -t -f NAME connection show --active`.
pub fn parse_active(text: &str) -> BTreeSet<String> {
    text.lines()
        .filter_map(|l| split_fields(l).into_iter().next())
        .filter(|n| is_profile_name(n))
        .collect()
}

/// What `mullvad status` says first: `Connected`, `Connecting`, `Disconnected`, `Disconnecting`.
pub fn mullvad_state(text: &str) -> &'static str {
    let first = text
        .lines()
        .next()
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    if first.starts_with("connected") {
        "connected"
    } else if first.starts_with("connecting") {
        "connecting"
    } else if first.starts_with("disconnecting") {
        "disconnecting"
    } else if first.starts_with("disconnected") {
        "disconnected"
    } else {
        "unknown"
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_vpn_profiles_are_listed() {
        let text = "Wired:802-3-ethernet\nWork VPN:vpn\nhome\\:wg:wireguard\nCafe:802-11-wireless\nWork VPN:vpn\n";
        assert_eq!(parse_profiles(text), vec!["Work VPN", "home:wg"]);
    }

    #[test]
    fn odd_names_are_dropped() {
        let text = "-evil:wireguard\n pad :wireguard\nMullvad:wireguard\nok:wireguard\nnofields\na:b:wireguard\n";
        assert_eq!(parse_profiles(text), vec!["ok"]);
    }

    #[test]
    fn active_names_are_unescaped() {
        let active = parse_active("Work VPN\nhome\\:wg\n");
        assert!(active.contains("Work VPN") && active.contains("home:wg"));
    }

    #[test]
    fn mullvad_states() {
        assert_eq!(mullvad_state("Connected\n  Relay: x"), "connected");
        assert_eq!(mullvad_state("Disconnected"), "disconnected");
        assert_eq!(mullvad_state("Connecting..."), "connecting");
        assert_eq!(mullvad_state("garbage"), "unknown");
        assert_eq!(mullvad_state(""), "unknown");
    }
}
