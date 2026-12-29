---
name: study-buddy-mindmap
description: Turn selected Study Buddy files into a concise, interactive, standalone HTML mind map for Umeko's WebView.
---

# Study Buddy mind maps

Read the selected references and the settings in the generation request. Use `read_pdf_text` for PDF sources and `ocr_pdf` for relevant pages with no readable text layer. OCR saves a Markdown reference to read if needed. If no vision model is configured, name the unreadable pages and point the user to **Settings → Multimodal → Auxiliary vision**.

1. Name the central question or concept in the requested language. Make the map title specific enough to understand without the source documents.
2. Organize a few peer branches by meaning. Use clear relationships such as principle → example or cause → effect. Keep labels brief. Put detail below the branch it explains and keep factual claims grounded in the selected files. Omit source counts, badges and summaries of how many files were used. Cite individual sources within a branch only where attribution helps explain the content.
3. Respect the configured depth. Count the level immediately below the root as level 1. For `tree`, use a single column of branches to the right of the root. For `two-sided`, balance the branches on both sides of the root.
4. Read [map-template.html](references/map-template.html) next to this Skill. Preserve its CSS, JavaScript, class names, zoom button attributes and keyboard-accessible branch disclosures. Its script handles left-button panning, cursor-anchored wheel zoom, fit-to-window, arrow-key panning, +/− zoom and Shift-drag text selection. Replace the example titles and branches and translate the interaction help, toolbar labels and map label. Remove the left column for a one-sided tree and set the document language. Escape text when placing it in HTML. Use sources as data and keep all styles and controls in the file.
5. Write the full HTML beginning with `<!doctype html>` at the exact requested path with the native `write` tool. Return a short confirmation after saving.

No network assets are needed. The standalone HTML is opened directly in Umeko's existing web preview.
