//! Use the official catalog and the stable QuoteMem and CUA releases. Keep the executable layout,
//! paths, permissions and extraction rules from this build of the desktop.
use super::*;

pub(crate) mod cleanup;
pub(crate) mod cua;

const INDEX: &str = "https://raw.githubusercontent.com/umeiko/umeko-desktop/main/native/local-capabilities/catalog.json";
const QUOTEMEM: &str = "quotemem-service";
const LATEST: &str = "https://api.github.com/repos/QuoteMem/QuoteMem/releases/latest";

fn package_name(version: &str, platform: &str) -> Option<String> {
    let suffix = match platform {
        "windows-x64" => "windows-x64.zip",
        "macos-arm64" => "macos-arm64.dmg",
        _ => return None,
    };
    Some(format!("QuoteMem-{version}-{suffix}"))
}

fn package_url(version: &str, name: &str) -> String {
    format!("https://github.com/QuoteMem/QuoteMem/releases/download/v{version}/{name}")
}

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

// Online candidates must be stable. A bundled CUA preview may advance to the
// stable release with the same major, minor and patch numbers.
fn newer(asset: &Asset, next: [u32; 3]) -> bool {
    let (base, preview) = if asset.id == cua::ID {
        asset.version.split_once('-').map(|(v, _)| (v, true))
    } else {
        None
    }
    .unwrap_or((&asset.version, false));
    version(base).is_some_and(|current| next > current || (preview && next == current))
}

impl Pin {
    fn accepts(&self, store: &Store, asset: &Asset) -> bool {
        let (Some((platform, source)), Some(next)) = (store.variant(asset), version(&self.version))
        else {
            return false;
        };
        // The joined BF16 model has its own checksum and must be upgraded as a unit.
        if self.platform != platform
            || self.bytes == 0
            || self.sha256.len() != 64
            || !self.sha256.bytes().all(|b| b.is_ascii_hexdigit())
            || BF16_PARTS.contains(&asset.id.as_str())
        {
            return false;
        }
        if asset.id == cua::ID {
            if !cua::accepts(self, platform) {
                return false;
            }
            // A later desktop can bundle the same version as a previously
            // activated tarball. Its ZIP digest differs. Retain the installed
            // pin only when its original receipt matches.
            if !newer(asset, next) {
                let mut pinned = asset.clone();
                pinned.version.clone_from(&self.version);
                let mut release = source.clone();
                release.sha256.clone_from(&self.sha256);
                release.bytes = self.bytes;
                return store
                    .installed_record(&pinned, platform, &release)
                    .is_ok_and(|receipt| receipt.url == self.url);
            }
            return true;
        }
        if !newer(asset, next) {
            return false;
        }
        let Some((base, _)) = source.url.split_once("/releases/download/") else {
            return false;
        };
        if asset.id == QUOTEMEM
            && !package_name(&self.version, platform)
                .is_some_and(|name| self.url == package_url(&self.version, &name))
        {
            return false;
        }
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
        if asset.version != pin.version {
            catalog.previous_assets.push(asset.clone());
        }
        asset.version.clone_from(&pin.version);
        let source = asset.variants.get_mut(&pin.platform).unwrap();
        source.url.clone_from(&pin.url);
        source.sha256.clone_from(&pin.sha256);
        if asset.id == cua::ID {
            source.format = "tar.gz".into();
            source.prefix = source.filename().trim_end_matches(".tar.gz").to_owned();
        }
        source.bytes = pin.bytes;
        source.mirrors.clear();
        source.legacy_files.clear();
    }
}

fn compatible(store: &Store, local: &Catalog, remote: &Catalog) -> BTreeMap<String, Pin> {
    let mut pins = BTreeMap::new();
    for asset in &local.assets {
        if asset.id == cua::ID {
            continue; // Always check the dedicated release repository.
        }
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

async fn fetch<T: serde::de::DeserializeOwned>(client: Client, index: &str) -> Result<T> {
    let mut response = client
        .get(index)
        .timeout(Duration::from_secs(12))
        .header("Cache-Control", "no-cache")
        .send()
        .await?
        .error_for_status()?;
    if response.url().as_str() != index {
        bail!("Unexpected catalog redirect");
    }
    let mut data = Vec::new();
    while let Some(chunk) = response.chunk().await? {
        if data.len() + chunk.len() > 1024 * 1024 {
            bail!("Catalog too large");
        }
        data.extend_from_slice(&chunk);
    }
    Ok(serde_json::from_slice(&data)?)
}

pub(super) fn check(request: &Request, store: &Store, catalog: &Catalog) -> Result<Value> {
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    for route in download_routes(request)? {
        if let Ok(client) = route.client
            && let Ok(remote) = runtime.block_on(fetch::<Catalog>(client, INDEX))
            && remote.schema == 1
            && !remote.assets.is_empty()
        {
            return Ok(json!({"updates":compatible(store,catalog,&remote)}));
        }
    }
    bail!(
        "无法检查在线更新，请检查网络后重试 / Could not check for updates. Check your connection and try again."
    )
}

fn release_info(store: &Store, asset: &Asset, release: &Value) -> Result<Value> {
    let (platform, _) = store
        .variant(asset)
        .context("Unsupported release platform")?;
    let tag = release["tag_name"]
        .as_str()
        .and_then(|v| v.strip_prefix('v'))
        .context("Missing release tag")?;
    let next = version(tag).context("Invalid release version")?;
    if release["draft"] != false || release["prerelease"] != false {
        bail!("Not a stable release");
    }
    let mut pins = BTreeMap::new();
    if newer(asset, next) {
        let name = match asset.id.as_str() {
            QUOTEMEM => package_name(tag, platform),
            cua::ID => cua::name(tag, platform),
            _ => None,
        }
        .context("Unsupported release platform")?;
        let mut files = release["assets"]
            .as_array()
            .context("Missing release assets")?
            .iter()
            .filter(|file| file["name"] == name);
        let file = files.next().context("Missing platform release package")?;
        if files.next().is_some() || file["state"] != "uploaded" {
            bail!("Invalid release package");
        }
        let pin = Pin {
            version: tag.to_owned(),
            platform: platform.to_owned(),
            url: file["browser_download_url"]
                .as_str()
                .unwrap_or_default()
                .to_owned(),
            sha256: file["digest"]
                .as_str()
                .and_then(|v| v.strip_prefix("sha256:"))
                .context("Missing SHA256 digest")?
                .to_ascii_lowercase(),
            bytes: file["size"].as_u64().unwrap_or_default(),
        };
        if !pin.accepts(store, asset) || pin.bytes > 1024 * 1024 * 1024 {
            bail!("Unexpected release package metadata");
        }
        pins.insert(&asset.id, pin);
    }
    Ok(json!({"latest":tag, "updates":pins}))
}

pub(super) fn check_release(request: &Request, store: &Store, catalog: &Catalog) -> Result<Value> {
    let (id, latest) = match request.operation.as_str() {
        "check-cua" => (cua::ID, cua::LATEST),
        "check-quotemem" => (QUOTEMEM, LATEST),
        _ => bail!("Unknown release source"),
    };
    let asset = catalog
        .assets
        .iter()
        .find(|a| a.id == id)
        .context("Missing release catalog entry")?;
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    for route in download_routes(request)? {
        if let Ok(client) = route.client
            && let Ok(release) = runtime.block_on(fetch::<Value>(client, latest))
        {
            return release_info(store, asset, &release);
        }
    }
    if id == cua::ID {
        bail!("无法检查 CUA 更新，请稍后重试 / Could not check CUA releases");
    }
    bail!("无法检查 QuoteMem 更新，请稍后重试 / Could not check QuoteMem releases")
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn quotemem_only_trusts_matching_stable_official_artifacts() {
        let catalog: Catalog = serde_json::from_str(CATALOG).unwrap();
        let asset = catalog.assets.iter().find(|a| a.id == QUOTEMEM).unwrap();
        let mut release = json!({"tag_name":"v1.2.3","draft":false,"prerelease":false,"assets":[]});
        for platform in ["windows-x64", "macos-arm64"] {
            let name = package_name("1.2.3", platform).unwrap();
            release["assets"].as_array_mut().unwrap().push(json!({
                "state":"uploaded","size":123456, "digest":format!("sha256:{}", "a".repeat(64)),
                "browser_download_url":package_url("1.2.3",&name),"name":name
            }));
        }
        let root = Path::new(".");
        let mut store = Store {
            root,
            resources: root,
            platform: "macos-arm64".into(),
        };
        for platform in ["macos-arm64", "windows-x64"] {
            store.platform = platform.into();
            let info = release_info(&store, asset, &release).unwrap();
            assert_eq!(info["updates"][QUOTEMEM]["platform"], platform);
            assert_eq!(info["updates"][QUOTEMEM]["version"], "1.2.3");
        }
        for (key, value) in [
            ("tag_name", json!("v1.2.3-rc1")),
            ("prerelease", json!(true)),
            ("draft", json!(true)),
        ] {
            let mut bad = release.clone();
            bad[key] = value;
            assert!(release_info(&store, asset, &bad).is_err());
        }
        for (key, value) in [
            ("digest", json!(null)),
            ("digest", json!("sha256:abc")),
            ("size", json!(0)),
            (
                "browser_download_url",
                json!("https://github.com/other/repo/releases/download/v1.2.3/x.zip"),
            ),
            ("name", json!("other.zip")),
            ("state", json!("new")),
        ] {
            let mut bad = release.clone();
            bad["assets"][0][key] = value;
            assert!(release_info(&store, asset, &bad).is_err());
        }
        release["tag_name"] = json!("v0.0.1");
        assert_eq!(
            release_info(&store, asset, &release).unwrap()["updates"],
            json!({})
        );
    }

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
