# macOS drag installation

macOS Apple Silicon and Intel builds produce a **DMG** in addition to the ZIP. Open the DMG and drag the application icon onto **Applications**, then launch the installed copy from Applications and eject the image. The Finder window uses a minimal white icon view with the app on the left and an Applications shortcut on the right.

The in-app updater uses the ZIP; installing from the DMG and updating from the app work side by side.

## Developer ID builds

Use a trusted Mac with the project set up, the Xcode command line tools and a
[Developer ID Application identity](https://developer.apple.com/help/account/certificates/create-developer-id-certificates/)
in the login Keychain. Check that `security find-identity -v -p codesigning`
lists it. A downloaded certificate needs its matching private key. Create the
certificate request on this Mac or transfer the identity securely from the Mac
that created it. Keep keys and credentials outside the repository.

Save the notary credentials interactively once. For Apple ID authentication
use an app-specific password and the developer team ID. The script uses only
the profile name.

```sh
xcrun notarytool store-credentials umeko-notary
```

To build for direct distribution, run the following command from the root of
a trusted source checkout. It signs the local app, runs the packaged smoke
tests, submits the app archive and disk image to Apple, staples the tickets
and verifies both with Gatekeeper. It writes the ZIP and DMG in
`release-assets/`. It does not publish a GitHub release.

```sh
bash scripts/build-signed-macos.sh
```

If more than one Developer ID Application identity is present, set
`UMEKO_MAC_SIGN_IDENTITY` to the desired certificate fingerprint from
`security find-identity`. Set `UMEKO_MAC_NOTARY_PROFILE` for a different
Keychain profile. Both settings apply throughout the signed build. A failed
signing, notarization or verification step stops the process. To investigate
a rejection, use `xcrun notarytool log <submission-id> --keychain-profile umeko-notary`.

Ordinary development builds and CI without signing configuration retain ad hoc
signatures. Signing this way requires a release host that holds the identity and
notary profile. No secrets are stored in GitHub by the local build.

Apple's [notarization workflow](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow)
requires stapling the app before creating the final updater ZIP. The DMG gets
its own signature and ticket before its final verification and checksum.

## Packaging and verification

`scripts/macos_dmg.py` copies the verified, signed `.app` with `ditto`, leaving the bundle as built. It writes Finder layout metadata with pinned build-only `ds-store==1.3.1` / `mac-alias==2.2.3`, adds a link to `/Applications`, and creates a compressed HFS+ image with Apple's `hdiutil`.

Packaging verifies the image, mounts it read-only without opening Finder, verifies the app bundle and Applications link, checks the bundle's code signature, and always detaches the test mount. The DMG is then copied into release assets and its SHA-256 recorded. If the mount or signature check fails, the build fails and no DMG is published. No Finder automation permission is needed.

Release metadata carries size/hash records for both the archive and the disk image. The publisher requires the DMG and its checksum for each macOS architecture, validates every artifact before creating a Release, and checks GitHub's upload digests. Complete releases have 19 assets; retention also recognizes historical 15-asset releases.

The `.app` keeps the project's signing/notarization status; the DMG simply packages that app for delivery. macOS builds and mount checks run on the macOS CI runners. Linux tests cover Finder metadata, the failure cleanup path, update selection and the release metadata logic.

## Publishing a signed Apple Silicon build

For v0.10.4 and newer, the publisher requires signed Apple Silicon files in a
GitHub draft targeting the exact tested commit. The signed build also signs the
nested CUA helper and recalculates the component digest. The project signing
team is C44APAHF3X. The private key and notary credentials stay on the Mac.

After release authorization, use the same clean main commit locally and for
`build.yml` with `all_platforms=true`. Run `bash scripts/build-signed-macos.sh`
on the trusted Apple Silicon Mac. After the required CI jobs and local checks
pass, set RUN to the verified build run ID. From the repository root, stage
only the signed ZIP, DMG and build report. Review any existing draft before retrying.

```bash
set -euo pipefail
: "${RUN:?Set RUN to the verified GitHub build ID}"
test -z "$(git status --porcelain)"
sha=$(git rev-parse HEAD)
test "$(gh run view "$RUN" --json headSha --jq .headSha)" = "$sha"
gh run watch "$RUN" --exit-status
tag=v$(.venv/bin/python -c 'from app.project_info import VERSION; print(VERSION)')
base="release-assets/Umeko-${tag#v}-macos-arm64-${sha:0:7}"
report="release-assets/Umeko-$tag-macos-arm64.json"
cp release-assets/build.json "$report"
gh release create "$tag" --draft --target "$sha" --title "$tag" --notes "Pending signed build verification" "$report" "$base.zip" "$base.dmg"
gh workflow run publish.yml --ref main -f build_run="$RUN" -f tag="$tag" -f platforms=all
```

The publisher verifies CI artifacts, checks the signed draft against that
commit, validates the team and stapled tickets on macOS, and generates final
checksums before publishing. Verify the final tag, asset digests and download
links. Keep previous releases unless cleanup was explicitly requested.
For a separately authorized same-version replacement stage a draft named
`signed-<tag>` instead and use the replacement option in the workflow.
