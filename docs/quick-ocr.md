# OCR in Cowork

When you attach an image to **Quick OCR**, the Agent asks the **Local capability manager** in Settings → Agent → Umeko Desktop to locate the pinned engine and weights. The manager downloads missing assets from the [Haidass OCR release](https://github.com/Haidass/Haidass_rs/releases/tag/ocr-v0.1.0), verifies SHA-256, and exposes the local paths to the Skill. You can also import the original release files in the manager.

| Need | Engine |
| --- | --- |
| Copyable text from screenshots, photos, and simple scans | Quick OCR, using PP-OCRv6 Small |
| Table structure, LaTeX formulas, and reading order across columns | Separate Xiaomi-OCR-0 complex document Skill |

The Agent selects based on the requested output. Quick OCR supports still PNG, JPEG, BMP, WebP, and TIFF. The published Xiaomi OCR CPU package targets Windows x64 (AVX2, FMA, F16C) and Apple Silicon. A preconfigured Xiaomi engine may also be supplied with the absolute paths `UMEKO_XIAOMI_OCR_BIN`, `UMEKO_XIAOMI_OCR_MODEL`, and `UMEKO_XIAOMI_OCR_MMPROJ`.

Before the first model request, Umeko runs `ocr_image` locally on each attached image. The chat model receives file paths and extracted text. It does not receive image pixels. Setup errors, cancellation and partial text do not trigger auxiliary vision.

If local recognition fails or returns no text, Umeko can ask for permission to send the affected originals to a named vision provider and model. Accepting reloads only the current OCR session and temporarily makes `analyze_image` available for those images in this turn. Global vision settings and other sessions remain unchanged. Quick OCR requires fresh approval on future requests, even if the tool is already enabled in Settings.
