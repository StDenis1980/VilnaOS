// SPDX-License-Identifier: GPL-3.0-or-later
//! Sandro decisions without I/O: what Gloxi may ask for and how it is judged.
//!
//! The contracts live in `sandro/docs/` (protocol, action request, manifests);
//! Sandro-lite in Python is their reference implementation and the
//! conformance tests in `sandro/conformance/` check both.

pub mod keros;
pub mod manifest;
pub mod policy;
pub mod request;
pub mod risk;

/// Version of the Gloxi <-> Sandro protocol (sandro/docs/protocol.md).
pub const PROTOCOL_VERSION: &str = "0.1";
