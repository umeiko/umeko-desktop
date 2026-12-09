# Pinned Haidass OCR downloads

Use [Haidass OCR v0.1.0](https://github.com/Haidass/Haidass_rs/releases/tag/ocr-v0.1.0). Download only the engine and weights required by the selected Skill, after an image or document has been provided.

## Quick OCR

The engine archive contains `haidass-quick-ocr` or `haidass-quick-ocr.exe`. The separate model archive extracts to `models/`.

| Platform | Engine |
| --- | --- |
| macOS Apple Silicon | [haidass-quick-ocr-macos-arm64.zip](https://github.com/Haidass/Haidass_rs/releases/download/ocr-v0.1.0/haidass-quick-ocr-macos-arm64.zip) |
| macOS Intel | [haidass-quick-ocr-macos-x64.zip](https://github.com/Haidass/Haidass_rs/releases/download/ocr-v0.1.0/haidass-quick-ocr-macos-x64.zip) |
| Linux x86-64 | [haidass-quick-ocr-linux-x64.zip](https://github.com/Haidass/Haidass_rs/releases/download/ocr-v0.1.0/haidass-quick-ocr-linux-x64.zip) |
| Windows x64 | [haidass-quick-ocr-windows-x64.zip](https://github.com/Haidass/Haidass_rs/releases/download/ocr-v0.1.0/haidass-quick-ocr-windows-x64.zip) |

[quick-ocr-models.zip](https://github.com/Haidass/Haidass_rs/releases/download/ocr-v0.1.0/quick-ocr-models.zip) contains PP-OCRv6 Small detection and recognition weights and the mobile angle classifier.

## Xiaomi-OCR-0

| File | Download |
| --- | --- |
| Apple Silicon CPU engine | [haidass-ocr-macos-arm64.zip](https://github.com/Haidass/Haidass_rs/releases/download/ocr-v0.1.0/haidass-ocr-macos-arm64.zip) |
| Q4_K_M language model | [xiaomi-ocr-0-q4_k_m.gguf](https://github.com/Haidass/Haidass_rs/releases/download/ocr-v0.1.0/xiaomi-ocr-0-q4_k_m.gguf) |
| FP16 vision projector | [xiaomi-ocr-0-mmproj-fp16.gguf](https://github.com/Haidass/Haidass_rs/releases/download/ocr-v0.1.0/xiaomi-ocr-0-mmproj-fp16.gguf) |

## Verify and prepare

Download [SHA256SUMS](https://github.com/Haidass/Haidass_rs/releases/download/ocr-v0.1.0/SHA256SUMS) and the selected files into a temporary directory. Use `curl --fail --location --output` on Unix or `curl.exe` on Windows. Check each selected filename against its exact entry in SHA256SUMS before extracting or using it. On macOS use `shasum -a 256`. On Linux use `sha256sum`. In PowerShell use `Get-FileHash -Algorithm SHA256 -LiteralPath`. Abort the preparation if an entry is missing or a hash differs.

Extract ZIP files into the per-user version directory using `unzip` or PowerShell `Expand-Archive -LiteralPath`. On Unix, make the verified executable executable if needed. Keep the verified GGUF files as-is. If preparation stops partway, resume or retry the incomplete download before running the engine. Subsequent recognition uses the local files.
