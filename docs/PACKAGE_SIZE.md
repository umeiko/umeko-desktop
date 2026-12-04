# Release payload size and artwork policy

Packaging writes component reports to `build/ci-smoke/package-size.json` and
adds a CI summary. ZIP reports attribute actual
compressed entry sizes; headers account for remaining bytes. Tar reports
attribute expanded bytes because gzip uses a shared compression stream.
MB below means 1,000,000 bytes.

## Published Windows baseline, 2026-11-17

| Compressed content | Umeko Desktop v0.7.5 |
| --- | ---: |
| Desktop-pet animations | 92.6 MB |
| External UI artwork | 75.5 MB |
| Application executable | 7.1 MB |
| Node and npm | 36.8 MB |
| Pi and dependencies | 35.7 MB |
| Qt and native libraries | 50.3 MB |
| Bundled Python | 2.6 MB |
| **Whole ZIP, including other resources and headers** | **321.4 MB** |

The package excludes the art source directory. These measurements cover the
staged files in the release archive.

## Current staged artwork policy

Original source assets stay unchanged. scripts/package_payload.py transforms
only fresh distribution staging trees:

- Bound static images by UI role, preserving aspect ratio and never upscaling.
  Avatars use about 256 px; loading/drop art 384 px; welcome portraits 512 px;
  character welcome/background art up to 768 px.
- Use WebP quality 92 for larger character art and welcome portraits. Keep small
  avatars lossless after resizing. Preserve legacy PNG paths by resizing their
  PNG canvases rather than changing hard-coded URLs.
- Target a 320 px longest edge for pet animations, using animated WebP quality 90.
  Existing animated WebP is also considered. Keep originals when re-encoding
  would enlarge them. Do not deliberately drop motion frames or change speed.
- Validate alpha exactly against each resized reference frame. Check visible RGB
  RMS error on light and dark backgrounds, with a 4.5/255 bound. Raise quality to
  96 for static art / 95 for animation, then fall back to lossless when necessary.
  This bound measures encoding error after resizing; it does not claim original
  full-resolution pixel equality.
- Compare the full animation timeline, including coalesced identical holds,
  durations and finite/infinite loop semantics. Update staged state references,
  frame/canvas metadata and rare-idle filenames together. Retain persona,
  dialogue, relative content offsets, aspect ratios and interaction physics.
- Record output hashes in payload-assets.json. Re-running the optimizer on
  unchanged optimized staging performs no further lossy encoding. A changed
  policy or changed output requires fresh staging.
- Remove standard JavaScript source maps and the obsolete lossless-assets.json
  build manifest. Keep SDK code, declarations, examples and licenses.

Pillow is a build dependency, not an application runtime requirement. Existing
Qt WebP support plays the animations.

## Windows resource repack experiment

The original download was verified against its release SHA-256 file. The
experiment keeps the Windows executable and ZIP compression levels from that release.

| Archive | Published | Lossless trial | Current resized/quality-bounded |
| --- | ---: | ---: | ---: |
| Umeko Desktop v0.7.5 | 321,359,702 B | 283,757,213 B | 202,433,939 B |

The resized resource trial reduced the archive by 37.0%. Native Windows CI
reports the complete size of each rebuilt release package.

## Validation

- Nine payload regression tests cover scaling, alpha, timing,
  loop conversion, fine-line quality fallback, metadata, no repeated degradation,
  source checkout protection, SDK retention and macOS Frameworks data links.
- Local Qt 6.10.2 compared every transformed encoded asset with Pillow decoding
  across 121 assets and 2,122 frames.
  Qt loop counts and total playback durations match the original animations.
- Animation decode medians were about 0.67 ms before the repack and 0.72 ms
  afterward. The post-repack p95 decoder time was about 1.19 ms.
- The pruned staged Pi passed its native-tool self-test and read-only Skills,
  extension and background-job catalog requests.
- Update-engine/native installer tests cover successful installation and rejection
  of a changed archive. Visual comparison uses the same on-screen artwork sizes
  over light and dark backgrounds.

The user accepted the local preview on 2026-11-17 after testing it with the
prepared Pi bridge and an isolated data profile.
