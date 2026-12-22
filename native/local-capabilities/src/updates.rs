//! Only the official catalog supplies updates. Keep the executable layout,
//! paths, permissions and extraction rules from this build of the desktop.
use super::*;

const INDEX: &str = "https://raw.githubusercontent.com/umeiko/umeko-desktop/main/native/local-capabilities/catalog.json";

#[derive(Deserialize, Serialize)]
pub(super) struct Pin {
    version: String,
    platform: String,
    url: String,
    sha256: String,
    bytes: u64,
}

fn version(value: &str) -> Option<[u32; 3]> {
    let mut parts = value.split('.');
    let mut numbers = [0; 3];
    for n in &mut numbers {
        let part = parts.next()?;
        *n = part.parse().ok()?;
        if n.to_string() != part {
            return None;
        }
    }
    parts.next().is_none().then_some(numbers)
}

impl Pin {
    fn accepts(&self, store: &Store, asset: &Asset) -> bool {
        let (Some((platform, source)), Some(current), Some(next)) = (
            store.variant(asset),
            version(&asset.version),
            version(&self.version),
        ) else {
            return false;
        };
        // The joined BF16 model has its own checksum and must be upgraded as a unit.
        if next <= current
            || self.platform != platform
            || self.bytes == 0
            || self.sha256.len() != 64
            || !self.sha256.bytes().all(|b| b.is_ascii_hexdigit())
            || BF16_PARTS.contains(&asset.id.as_str())
        {
            return false;
        }
        let Some((base, _)) = source.url.split_once("/releases/download/") else {
            return false;
        };
        Url::parse(&self.url).is_ok_and(|url| {
            release_url(&url)
                && url.host_str() == Some("github.com")
                && url.as_str() == self.url
                && self.url.starts_with(&format!("{base}/releases/download/"))
                && url.query().is_none()
                && url.fragment().is_none()
        })
    }
}

pub(super) fn apply(store: &Store, catalog: &mut Catalog, pins: &BTreeMap<String, Pin>) {
    for asset in &mut catalog.assets {
        let Some(pin) = pins.get(&asset.id).filter(|p| p.accepts(store, asset)) else {
            continue;
        };
        catalog.previous_assets.push(asset.clone());
        asset.version.clone_from(&pin.version);
        let source = asset.variants.get_mut(&pin.platform).unwrap();
        source.url.clone_from(&pin.url);
        source.sha256.clone_from(&pin.sha256);
        source.bytes = pin.bytes;
        source.mirrors.clear();
        source.legacy_files.clear();
    }
}

fn compatible(store: &Store, local: &Catalog, remote: &Catalog) -> BTreeMap<String, Pin> {
    let mut pins = BTreeMap::new();
    for asset in &local.assets {
        let Some(next) = remote
            .assets
            .iter()
            .find(|a| a.id == asset.id && a.kind == asset.kind && a.capability == asset.capability)
        else {
            continue;
        };
        let (Some((_, old)), Some((platform, new))) = (store.variant(asset), store.variant(next))
        else {
            continue;
        };
        if new.format != old.format
            || new.paths != old.paths
            || new.prefix != old.prefix
            || new.member != old.member
            || new.executable != old.executable
            || new.cpu_features != old.cpu_features
            || new.optional_paths != old.optional_paths
        {
            continue;
        }
        let pin = Pin {
            version: next.version.clone(),
            platform: platform.into(),
            url: new.url.clone(),
            sha256: new.sha256.clone(),
            bytes: new.bytes,
        };
        if pin.accepts(store, asset) {
            pins.insert(asset.id.clone(), pin);
        }
    }
    pins
}

async fn fetch(client: Client) -> Result<Catalog> {
    let mut response = client
        .get(INDEX)
        .timeout(Duration::from_secs(12))
        .header("Cache-Control", "no-cache")
        .send()
        .await?
        .error_for_status()?;
    if response.url().as_str() != INDEX {
        bail!("Unexpected catalog redirect");
    }
    let mut data = Vec::new();
    while let Some(chunk) = response.chunk().await? {
        if data.len() + chunk.len() > 1024 * 1024 {
            bail!("Catalog too large");
        }
        data.extend_from_slice(&chunk);
    }
    let catalog: Catalog = serde_json::from_slice(&data)?;
    if catalog.schema != 1 || catalog.assets.is_empty() {
        bail!("Unsupported catalog");
    }
    Ok(catalog)
}

pub(super) fn check(request: &Request, store: &Store, catalog: &Catalog) -> Result<Value> {
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    for route in download_routes(request)? {
        if let Ok(client) = route.client
            && let Ok(remote) = runtime.block_on(fetch(client))
        {
            return Ok(json!({"updates":compatible(store,catalog,&remote)}));
        }
    }
    bail!(
        "无法检查在线更新，请检查网络后重试 / Could not check for updates. Check your connection and try again."
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn updates_are_additive_and_cannot_change_package_layout_or_repository() {
        let root = Path::new(".");
        let store = Store {
            root,
            resources: root,
            platform: "windows-x64".into(),
        };
        let mut local: Catalog = serde_json::from_str(CATALOG).unwrap();
        let mut remote: Catalog = serde_json::from_str(CATALOG).unwrap();
        let id = "qwen3-tts-engine";
        let a = remote.assets.iter_mut().find(|a| a.id == id).unwrap();
        let old = a.version.clone();
        a.version = "1.2.3".into();
        let pins = compatible(&store, &local, &remote);
        assert_eq!(pins.len(), 1);
        for candidate in ["1.2.3/../x", "0.0.0", "01.2.3"] {
            remote
                .assets
                .iter_mut()
                .find(|a| a.id == id)
                .unwrap()
                .version = candidate.into();
            assert!(compatible(&store, &local, &remote).is_empty());
        }
        let a = remote.assets.iter_mut().find(|a| a.id == id).unwrap();
        a.version = "1.2.3".into();
        a.variants.get_mut("windows-x64").unwrap().url =
            "https://github.com/other/repo/releases/download/v1/a.zip".into();
        assert!(compatible(&store, &local, &remote).is_empty());
        let a = remote.assets.iter_mut().find(|a| a.id == id).unwrap();
        let source = a.variants.get_mut("windows-x64").unwrap();
        source.url.clone_from(&pins[id].url);
        source.paths.clear();
        assert!(compatible(&store, &local, &remote).is_empty());
        apply(&store, &mut local, &pins);
        assert_eq!(
            local.assets.iter().find(|a| a.id == id).unwrap().version,
            "1.2.3"
        );
        assert!(
            local
                .previous_assets
                .iter()
                .any(|a| a.id == id && a.version == old)
        );
    }
}
