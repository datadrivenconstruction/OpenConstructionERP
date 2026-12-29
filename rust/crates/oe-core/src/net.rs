//! Who is calling, when a proxy may stand in between.

use std::net::IpAddr;

use http::{HeaderMap, HeaderValue};

const DEFAULT: &str = "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7";
const FOR: &str = "x-forwarded-for";
const REAL_IP: &str = "x-real-ip";

/// The networks whose forwarding headers are believed (`TRUSTED_PROXIES`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TrustedProxies(Vec<(IpAddr, u32)>);

impl TrustedProxies {
    /// Parse a comma-separated list of addresses and ranges, skipping entries that are neither.
    #[must_use]
    pub fn parse(spec: Option<&str>) -> Self {
        let entries = spec.unwrap_or(DEFAULT).split(',').filter_map(|entry| {
            let (address, bits) = match entry.trim().split_once('/') {
                Some((address, bits)) => (address, Some(bits.parse::<u32>().ok()?)),
                None => (entry.trim(), None),
            };
            let address: IpAddr = address.parse().ok()?;
            let width = if address.is_ipv4() { 32 } else { 128 };
            let bits = bits.unwrap_or(width);
            (bits <= width).then_some((address, bits))
        });
        Self(entries.collect())
    }

    #[must_use]
    pub fn contains(&self, address: IpAddr) -> bool {
        // A socket that listens on both families reports an IPv4 caller as `::ffff:a.b.c.d`.
        let address = address.to_canonical();
        self.0.iter().any(|(network, bits)| match (network, address) {
            (IpAddr::V4(n), IpAddr::V4(a)) => (n.to_bits() ^ a.to_bits()).checked_shr(32 - bits).unwrap_or(0) == 0,
            (IpAddr::V6(n), IpAddr::V6(a)) => (n.to_bits() ^ a.to_bits()).checked_shr(128 - bits).unwrap_or(0) == 0,
            _ => false,
        })
    }

    /// The client address Python finds in a request this server forwards, for the history.
    #[must_use]
    pub fn client(&self, headers: &HeaderMap, peer: IpAddr, beside_python: bool) -> String {
        let mut headers = headers.clone();
        self.stamp(&mut headers, peer, beside_python);
        let chain = headers.get(FOR).and_then(|chain| chain.to_str().ok()).unwrap_or_default();
        let hops: Vec<&str> = chain.split(',').map(str::trim).filter(|hop| !hop.is_empty()).collect();
        let stranger = hops.iter().rev().find(|hop| !hop.parse().is_ok_and(|address| self.contains(address)));
        let client = stranger.or(hops.first()).map_or_else(|| peer.to_canonical().to_string(), |hop| (*hop).to_owned());
        client.chars().take(45).collect()
    }

    /// Rewrite the forwarding headers so that Python resolves the same client address it would
    /// resolve if `peer` were connected to it directly.
    ///
    /// Python sees this server as a trusted proxy, so a caller that is not one must not get its
    /// own forwarding headers through.
    ///
    /// Python trusts a caller on its own machine more than one behind a proxy. With `beside_python`
    /// such a caller, if it comes without forwarding headers, is passed on without any.
    pub fn stamp(&self, headers: &mut HeaderMap, peer: IpAddr, beside_python: bool) {
        let peer = peer.to_canonical();
        let forwarded = ["forwarded", FOR, "x-forwarded-host", "x-forwarded-proto", REAL_IP];
        if beside_python && peer.is_loopback() && !forwarded.iter().any(|name| headers.contains_key(*name)) {
            return;
        }
        let chain = if self.contains(peer) {
            let text = |v: &HeaderValue| v.to_str().ok().filter(|v| !v.trim().is_empty()).map(str::to_owned);
            let mut hops: Vec<String> = headers.get_all(FOR).iter().filter_map(text).collect();
            if hops.is_empty() {
                hops.extend(headers.get(REAL_IP).and_then(text));
            }
            hops.push(peer.to_string());
            hops.join(", ")
        } else {
            for name in ["x-forwarded-host", "x-forwarded-proto", REAL_IP, "forwarded"] {
                headers.remove(name);
            }
            peer.to_string()
        };
        if let Ok(value) = HeaderValue::from_str(&chain) {
            headers.insert(FOR, value);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_caller_on_this_machine_stays_one() {
        let stamped = |name: &'static str, peer: &str, beside_python| {
            let mut headers = HeaderMap::new();
            headers.insert(name, HeaderValue::from_static("x"));
            TrustedProxies::parse(None).stamp(&mut headers, peer.parse().unwrap(), beside_python);
            headers.contains_key(FOR)
        };
        assert!(!stamped("accept", "127.0.0.1", true));
        assert!(!stamped("accept", "::ffff:127.0.0.1", true));
        assert!(stamped("accept", "127.0.0.1", false));
        assert!(stamped("accept", "203.0.113.9", true));
        for forwarded in ["forwarded", "x-forwarded-host", "x-forwarded-proto", "x-real-ip"] {
            assert!(stamped(forwarded, "127.0.0.1", true), "{forwarded}");
        }
    }

    #[test]
    fn an_ipv4_caller_on_an_ipv6_socket() {
        let trusted = TrustedProxies::parse(Some("10.0.0.0/8"));
        assert!(trusted.contains("::ffff:10.1.2.3".parse().unwrap()));
        assert!(!trusted.contains("::ffff:11.1.2.3".parse().unwrap()));
    }

    fn stamped(peer: &str, sent: &[(&'static str, &str)]) -> HeaderMap {
        let mut headers = HeaderMap::new();
        for (name, value) in sent {
            headers.append(*name, value.parse().unwrap());
        }
        TrustedProxies::parse(None).stamp(&mut headers, peer.parse().unwrap(), false);
        headers
    }

    #[test]
    fn knows_its_networks() {
        let nets = TrustedProxies::parse(Some("10.1.2.3/8, junk, 203.0.113.7, 0.0.0.0/99"));
        assert!(nets.contains("10.200.0.1".parse().unwrap()));
        assert!(nets.contains("203.0.113.7".parse().unwrap()));
        assert!(!nets.contains("203.0.113.8".parse().unwrap()));
        assert!(!nets.contains("::1".parse().unwrap()));
        assert!(TrustedProxies::parse(Some("0.0.0.0/0")).contains("8.8.8.8".parse().unwrap()));
    }

    #[test]
    fn a_stranger_cannot_claim_another_address() {
        let headers = stamped(
            "203.0.113.9",
            &[(FOR, "127.0.0.1"), (REAL_IP, "127.0.0.1"), ("x-forwarded-proto", "https"), ("forwarded", "for=1.1.1.1")],
        );
        assert_eq!(headers.len(), 1);
        assert_eq!(headers[FOR], "203.0.113.9");
    }

    #[test]
    fn finds_the_client_python_would_find() {
        let client = |peer: &str, chain: &str| {
            let mut headers = HeaderMap::new();
            if !chain.is_empty() {
                headers.insert(FOR, chain.parse().unwrap());
            }
            TrustedProxies::parse(None).client(&headers, peer.parse().unwrap(), true)
        };
        assert_eq!(client("::ffff:127.0.0.1", ""), "127.0.0.1");
        assert_eq!(client("203.0.113.9", "198.51.100.1"), "203.0.113.9");
        assert_eq!(client("127.0.0.1", "198.51.100.1, 203.0.113.9, 10.0.0.1"), "203.0.113.9");
        assert_eq!(client("127.0.0.1", "10.0.0.2, 10.0.0.1"), "10.0.0.2");
        assert_eq!(client("127.0.0.1", "unknown, 10.0.0.1"), "unknown");
    }

    #[test]
    fn a_proxy_keeps_its_chain() {
        let headers = stamped("127.0.0.1", &[(FOR, "203.0.113.9"), ("x-forwarded-proto", "https")]);
        assert_eq!(headers[FOR], "203.0.113.9, 127.0.0.1");
        assert_eq!(headers["x-forwarded-proto"], "https");
        assert_eq!(stamped("127.0.0.1", &[(REAL_IP, "203.0.113.9")])[FOR], "203.0.113.9, 127.0.0.1");
    }
}
