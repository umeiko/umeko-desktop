# Umeko documentation site

The Chinese and English user guide for Umeko Desktop, built with VitePress. The site has its own dependencies, separate from the desktop app.

## Local development

Use Node.js 22.19+ and npm:

```bash
cd docs-site
npm ci
npm run dev
```

Build and check the actual static output:

```bash
npm run build
npm run preview
```

Open the Local URL printed by VitePress (including `/umeko-desktop/`). Preview binds to `127.0.0.1`. `npm run build` checks language parity and every generated internal target, asset and anchor, and VitePress reports dead Markdown links. To test root-path hosting, run `DOCS_BASE=/ npm run build`.

The lockfile pins the dependency tree. The site uses VitePress 1.6.4 with Vite overridden to 6.4.5, which the bundled Vue plugin supports. This avoids advisories in VitePress's original Vite 5 dependency. After changing this override, check build, preview and search. All dependencies are build-time only and live outside `runtime/package.json`.

## Structure and translation

- Root: Simplified Chinese. `en/`: matching English pages. Language switching keeps the current page.
- `.vitepress/config.mts`: shared navigation, localized labels, local search and base path.
- `.vitepress/theme/`: a small theme extension with local assets only.
- `public/`: local branding, separately captured Chinese/English application screenshots, capture manifests and an importable pure-white theme. Branding provenance lives in `app/icons`.
- `scripts/check-site.mjs`: checks the production output locally.

Change matching language pages together. Headings use explicit shared `{#anchor}` IDs so language switching and search links land on the same section. Keep these IDs when rewording headings. To add a language, provide matching routes and localized navigation, then extend the parity checker to cover it. Write task-oriented user instructions and link exact SDK interfaces to their source documentation.

Content follows `main`. Mark edition differences and features that are not in a stable Release yet. Source links point to each repository's `main`. The build checks internal links only.

Local search uses `Intl.Segmenter` for Chinese and mixed-language text and needs a browser that supports it. The site runs as static files with local search, fonts and assets.

## Update screenshots

Prepare the [source environment](../docs/user-guide.md#run-from-source), including the matching Pi runtime, provider and Widget resources and the native capability manager. Run these commands at the repository root. On Windows, use `.venv/Scripts/python.exe` instead.

```bash
git clone --filter=blob:none --sparse https://github.com/umeiko/umeko-desktop-pets.git ../umeko-desktop-pets
git -C ../umeko-desktop-pets sparse-checkout set preview
git -C ../umeko-desktop-pets checkout --detach 5c3fa59565be6d21e81c34af039a8bf44c73429b
.venv/bin/python scripts/capture-documentation.py --language zh --pet-catalog ../umeko-desktop-pets
.venv/bin/python scripts/capture-documentation.py --language en --pet-catalog ../umeko-desktop-pets
.venv/bin/python scripts/capture-companion.py
```

The Skin Store capture uses the local catalog and preview files. To refresh only messaging, companion settings and the store, pass `--section channels` and `--pet-catalog`. Use the same catalog revision for both languages. The companion recorder uses the built-in Yanami QML control and FFmpeg with `libwebp_anim` to capture a four-second loop and its still frame. The guide shows the still by default when reduced motion is enabled.

Use `--section core` to refresh general screenshots or `--section workflows` for Cowork, the demo database, browser, remote settings and local capabilities. A partial run merges with a manifest only at the same source commit. Run both languages without a section after changing revisions. To keep the project path in file previews stable, set `UMEKO_CAPTURE_DIR` to an existing disposable directory with no `zh` or `en` subdirectory. The script creates and removes only its own language folder there.

The capture script creates disposable profiles with synthetic data and captures the current QML and Widget interfaces without model calls. The database fixture demonstrates the three scopes with synthetic metadata. Browser tabs are sample titles. These captures verify layout, not live queries or website navigation. It applies `public/examples/pure-white.umeko-theme.json` in both languages. Each manifest records the source commit, app version, language, theme and image hashes. The site build verifies them and keeps each language on its own images. Regenerate both sets when the UI changes. Keep personal profiles and credentials out of captures. Markdown images load lazily with reserved dimensions and link to full-size originals.

### First-run provider forms

The Quick start examples need a new profile with no providers. Capture them separately from the full desktop screenshots, using the same source checkout for both languages.

```bash
.venv/bin/python docs-site/scripts/capture-provider-setup.py --language zh
.venv/bin/python docs-site/scripts/capture-provider-setup.py --language en
```

The script renders the welcome cards and composer directly from Qt at twice their display size. It uses a dummy key, disables model discovery when saving and leaves the test message unsent. The build checks both `capture-setup-*.json` manifests, including each control's dimensions and SHA-256.

## GitHub Pages

The `Documentation` workflow builds and validates on relevant PRs, main pushes and manual runs. PR runs use read-only permissions and only build. Main pushes deploy after the documentation build passes, independently of desktop packaging and Releases. A manual run can build only or deploy main.

To publish the site, a maintainer can:

1. Enable **Settings → Pages → Source: GitHub Actions** in `umeiko/umeko-desktop`.
2. Merge validated documentation into `main` to deploy it, or run **Actions → Documentation → Run workflow** on `main` with **Deploy the validated documentation to GitHub Pages** enabled.
3. Check that both build and deployment succeed. The project site is `https://umeiko.github.io/umeko-desktop/`.

The default base is `/umeko-desktop/`. Use `DOCS_BASE=/` for a root-domain deployment and rebuild for each destination. The static output in `.vitepress/dist` works on any static host. The Pages deployment uses the `github-pages` environment and publishes only the site. Tags, app versions and desktop Releases stay as they are.
