# OCR in Cowork

When you attach an image to **Quick OCR**, the Agent uses the [Haidass OCR release](https://github.com/Haidass/Haidass_rs/releases/tag/ocr-v0.1.0) to prepare the selected local engine on first use. It downloads a platform-specific executable and the corresponding weights, verifies their SHA-256, and continues with the original image. The versioned user cache supports later offline runs.

| Need | Engine |
| --- | --- |
| Copyable text from screenshots, photos, and simple scans | Quick OCR, using PP-OCRv6 Small |
| Table structure, LaTeX formulas, and reading order across columns | Separate Xiaomi-OCR-0 complex document Skill |

The Agent selects based on the requested output. Quick OCR supports still PNG, JPEG, BMP, WebP, and TIFF. The published Xiaomi OCR CPU package targets Apple Silicon. A preconfigured Xiaomi engine may also be supplied with the absolute paths `UMEKO_XIAOMI_OCR_BIN`, `UMEKO_XIAOMI_OCR_MODEL`, and `UMEKO_XIAOMI_OCR_MMPROJ`.

Local inference reads the original image. The attachment path and recognized text can be visible to the selected chat model provider. Umeko asks for provider confirmation if you opt into image understanding.
