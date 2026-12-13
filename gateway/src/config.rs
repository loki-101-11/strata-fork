//! Single-backend profile of the Strata LAN gateway.
use anyhow::{bail, ensure, Context, Result};
use serde::Deserialize;
use std::{
    fs,
    io::Read,
    net::{IpAddr, Ipv4Addr},
    os::unix::fs::{MetadataExt, OpenOptionsExt},
    path::{Path, PathBuf},
    sync::Arc,
};

#[derive(Clone, Debug)]
pub struct Cidr {
    network: u32,
    prefix: u8,
}
impl Cidr {
    fn parse(text: &str) -> Result<Self> {
        let (addr, prefix) = text.split_once('/').context("invalid CIDR")?;
        let addr: Ipv4Addr = addr.parse().context("IPv4 CIDR required")?;
        let prefix: u8 = prefix.parse().context("invalid CIDR prefix")?;
        if prefix > 32 {
            bail!("invalid CIDR prefix");
        }
        let mask = if prefix == 0 {
            0
        } else {
            u32::MAX << (32 - prefix)
        };
        let n = u32::from(addr);
        if n & mask != n {
            bail!("CIDR must use a strict network address");
        }
        Ok(Self { network: n, prefix })
    }
    fn contains(&self, addr: Ipv4Addr) -> bool {
        let mask = if self.prefix == 0 {
            0
        } else {
            u32::MAX << (32 - self.prefix)
        };
        u32::from(addr) & mask == self.network
    }
    fn subnet_of(&self, other: &Self) -> bool {
        self.prefix >= other.prefix && other.contains(Ipv4Addr::from(self.network))
    }
}

fn private(path: &Path) -> Result<fs::File> {
    let f = fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)?;
    let m = f.metadata()?;
    ensure!(
        m.is_file()
            && m.nlink() == 1
            && m.mode() & 0o077 == 0
            && m.uid() == unsafe { libc::geteuid() }
            && m.len() <= 256 * 1024,
        "unsafe_private_file"
    );
    Ok(f)
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Tls {
    pub chain: PathBuf,
    pub private_key: PathBuf,
}
impl Tls {
    pub fn acceptor(&self) -> Result<tokio_rustls::TlsAcceptor> {
        use tokio_rustls::rustls::{
            pki_types::{pem::PemObject, CertificateDer, PrivateKeyDer},
            ServerConfig,
        };
        let mut pem = Vec::new();
        private(&self.private_key)?.read_to_end(&mut pem)?;
        let cfg = ServerConfig::builder()
            .with_no_client_auth()
            .with_single_cert(
                CertificateDer::pem_file_iter(&self.chain)?
                    .collect::<std::result::Result<_, _>>()?,
                PrivateKeyDer::from_pem_slice(&pem)?,
            )?;
        Ok(tokio_rustls::TlsAcceptor::from(Arc::new(cfg)))
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct FileConfig {
    host: Ipv4Addr,
    port: u16,
    allowed_networks: Vec<String>,
    api_key_file: PathBuf,
    upstream_key_file: PathBuf,
    tls: Tls,
}

#[derive(Clone)]
pub struct EdgeConfig {
    pub host: Ipv4Addr,
    pub port: u16,
    allowed_networks: Vec<Cidr>,
    pub api_key: String,
    pub upstream_key: String,
    pub tls: Tls,
}

fn read_key(path: &Path) -> Result<String> {
    let mut data = String::new();
    private(path)?.read_to_string(&mut data)?;
    let key = data.trim_end_matches(['\r', '\n']);
    ensure!(
        (32..=256).contains(&key.len()) && key.bytes().all(|c| c.is_ascii_graphic()),
        "invalid_key_file"
    );
    Ok(key.to_owned())
}

impl EdgeConfig {
    pub fn load(path: &Path) -> Result<Self> {
        let input: FileConfig = serde_json::from_reader(fs::File::open(path)?)?;
        let base = path.parent().context("config parent required")?;
        let mut tls = input.tls;
        tls.chain = base.join(tls.chain);
        tls.private_key = base.join(tls.private_key);
        let host = input.host;
        let port = input.port;
        ensure!(port >= 1024 && port != 18150, "invalid_gateway_port");
        let private = [
            Cidr::parse("10.0.0.0/8")?,
            Cidr::parse("172.16.0.0/12")?,
            Cidr::parse("192.168.0.0/16")?,
        ];
        let local = [Cidr::parse("127.0.0.1/32")?];
        let roots = if host == Ipv4Addr::LOCALHOST {
            &local[..]
        } else {
            &private[..]
        };
        ensure!(
            roots.iter().any(|n| n.contains(host)),
            "host_must_be_private_lan_ipv4"
        );
        let allowed_networks: Vec<Cidr> = input
            .allowed_networks
            .iter()
            .map(|s| Cidr::parse(s))
            .collect::<Result<_>>()?;
        ensure!(
            !allowed_networks.is_empty()
                && allowed_networks
                    .iter()
                    .all(|n| roots.iter().any(|r| n.subnet_of(r))),
            "private_ipv4_networks_required"
        );
        ensure!(
            allowed_networks.iter().any(|n| n.contains(host)),
            "bind_address_outside_allowed_networks"
        );
        let api_key = read_key(&base.join(input.api_key_file))?;
        let upstream_key = read_key(&base.join(input.upstream_key_file))?;
        ensure!(api_key != upstream_key, "use_distinct_keys");
        Ok(Self {
            host,
            port,
            allowed_networks,
            api_key,
            upstream_key,
            tls,
        })
    }
    pub fn allowed(&self, peer: IpAddr) -> bool {
        matches!(peer, IpAddr::V4(ip) if self.allowed_networks.iter().any(|n| n.contains(ip)))
    }
}
