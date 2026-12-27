//! Official CUA releases use Node platform names and a versioned tar root.
//! Keep the entry points and execution permissions pinned by the offline package.
use super::*;

pub(crate) const ID: &str = "umeko-cua";
pub(super) const LATEST: &str = "https://api.github.com/repos/umeiko/umeko-cua/releases/latest";

fn target(platform: &str) -> Option<(&str, &str)> {
    let (os, arch) = platform.split_once('-')?;
    match (os, arch) {
        ("macos", "arm64" | "x64") => Some(("darwin", arch)),
        ("windows", "x64") => Some(("win32", arch)),
        ("linux", "arm64" | "x64") => Some(("linux", arch)),
        _ => None,
    }
}

pub(super) fn name(version: &str, platform: &str) -> Option<String> {
    let (os, arch) = target(platform)?;
    Some(format!("umeko-cua-{version}-{os}-{arch}.tar.gz"))
}

pub(super) fn url(version: &str, name: &str) -> String {
    format!("https://github.com/umeiko/umeko-cua/releases/download/v{version}/{name}")
}

pub(super) fn accepts(pin: &Pin, platform: &str) -> bool {
    pin.bytes <= 128 * 1024 * 1024
        && name(&pin.version, platform).is_some_and(|n| pin.url == url(&pin.version, &n))
}

pub(crate) fn validate(
    asset: &Asset,
    platform: &str,
    source: &Source,
    folder: &Path,
    files: &BTreeMap<String, FileInfo>,
) -> Result<()> {
    let (os, arch) = target(platform).context("Unsupported CUA platform")?;
    let manifest_path = source
        .paths
        .get("manifest")
        .context("Missing CUA manifest path")?;
    let metadata = files.get(manifest_path).context("Missing CUA manifest")?;
    if metadata.bytes > 1024 * 1024 {
        bail!("Oversized CUA manifest");
    }
    let manifest: Value = serde_json::from_slice(&fs::read(folder.join(manifest_path))?)?;
    if manifest["name"] != ID
        || manifest["version"] != asset.version
        || manifest["protocol"] != 1
        || manifest["platform"] != os
        || manifest["arch"] != arch
    {
        bail!("CUA 版本、平台或协议不兼容 / Incompatible CUA version, platform or protocol");
    }
    for (key, path) in &source.paths {
        if key == "manifest" {
            continue;
        }
        let file = files.get(path).context("Missing CUA runtime file")?;
        if manifest[key] != *path || file.bytes == 0 {
            bail!("Invalid CUA runtime path: {key}");
        }
        if matches!(key.as_str(), "helper" | "x11")
            && (manifest[format!("{key}Sha256")] != file.sha256
                || manifest[format!("{key}Bytes")] != file.bytes)
        {
            bail!("CUA native component checksum mismatch: {key}");
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn bundled(platform: &str) -> Asset {
        serde_json::from_value(json!({
            "id": ID, "version": "0.0.2-preview.1", "kind": "engines",
            "capability": "computer-use", "names": ["CUA", "CUA"],
            "variants": {platform: {
                "format":"zip", "url":"bundle://local-capabilities/cua.zip",
                "bytes":100,"sha256":"b".repeat(64),"executable":["helper"],
                "paths":{"manifest":"capability.json","entry":"dist/cli.js","helper":"bin/helper"}
            }}
        }))
        .unwrap()
    }

    #[test]
    fn release_must_match_platform_stable_version_and_official_source() -> Result<()> {
        let dir = tempfile::tempdir()?;
        for (platform, suffix) in [
            ("windows-x64", "win32-x64"),
            ("macos-arm64", "darwin-arm64"),
            ("macos-x64", "darwin-x64"),
            ("linux-x64", "linux-x64"),
            ("linux-arm64", "linux-arm64"),
        ] {
            let store = Store {
                root: dir.path(),
                resources: dir.path(),
                platform: platform.into(),
            };
            let asset = bundled(platform);
            let name = format!("umeko-cua-0.0.2-{suffix}.tar.gz");
            let release = json!({"tag_name":"v0.0.2","draft":false,"prerelease":false,
                "assets":[{"name":name,"browser_download_url":url("0.0.2",&name),
                "state":"uploaded","size":1000,"digest":format!("sha256:{}", "a".repeat(64))}]});
            let info = release_info(&store, &asset, &release)?;
            let pins = serde_json::from_value(info["updates"].clone())?;
            let mut catalog = Catalog {
                schema: 1,
                assets: vec![asset.clone()],
                previous_assets: vec![],
                image_bf16_model: None,
            };
            apply(&store, &mut catalog, &pins);
            let updated = &catalog.assets[0];
            let source = &updated.variants[platform];
            assert_eq!(source.prefix, name.trim_end_matches(".tar.gz"));
            assert_eq!(source.format, "tar.gz");
            assert_eq!(source.paths, asset.variants[platform].paths);
            assert_eq!(source.executable, asset.variants[platform].executable);
            assert_eq!(catalog.previous_assets[0].version, asset.version);
            assert_eq!(
                release_info(&store, updated, &release)?["updates"],
                json!({})
            );
            let mut older = release.clone();
            older["tag_name"] = json!("v0.0.1");
            assert_eq!(release_info(&store, &asset, &older)?["updates"], json!({}));
            for (field, value) in [
                ("name", json!("wrong-platform.tar.gz")),
                ("size", json!(134217729)),
                ("digest", json!(null)),
                ("state", json!("open")),
                (
                    "browser_download_url",
                    json!("https://github.com/other/project/asset"),
                ),
            ] {
                let mut bad = release.clone();
                bad["assets"][0][field] = value;
                assert!(release_info(&store, &asset, &bad).is_err(), "{field}");
            }
        }
        Ok(())
    }

    #[test]
    fn extracted_manifest_must_match_desktop_contract_and_helper() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let platform = "macos-arm64";
        let mut asset = bundled(platform);
        asset.version = "0.0.2".into();
        let source = &asset.variants[platform];
        let files = source
            .paths
            .values()
            .map(|path| {
                (
                    path.clone(),
                    FileInfo {
                        bytes: 512,
                        sha256: "a".repeat(64),
                    },
                )
            })
            .collect();
        let manifest = json!({"name":ID,"version":"0.0.2","protocol":1,"platform":"darwin","arch":"arm64",
            "entry":"dist/cli.js","helper":"bin/helper","helperBytes":512,"helperSha256":"a".repeat(64)});
        let check = |value: &Value| -> Result<()> {
            fs::write(
                dir.path().join("capability.json"),
                serde_json::to_vec(value)?,
            )?;
            validate(&asset, platform, source, dir.path(), &files)
        };
        check(&manifest)?;
        for (key, value) in [
            ("protocol", json!(2)),
            ("version", json!("0.0.3")),
            ("arch", json!("x64")),
            ("platform", json!("win32")),
            ("entry", json!("other.js")),
            ("helper", json!("bin/other")),
            ("helperSha256", json!("b".repeat(64))),
            ("helperBytes", json!(123)),
        ] {
            let mut bad = manifest.clone();
            bad[key] = value;
            assert!(check(&bad).is_err(), "{key}");
        }
        Ok(())
    }
}
