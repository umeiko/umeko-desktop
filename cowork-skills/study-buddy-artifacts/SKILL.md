---
name: study-buddy-artifacts
description: Create file-backed Study Buddy references, slide decks, mind maps, reports, and interactive quizzes from selected sources and the generation settings.
---

# Study Buddy artifacts

Read the attached generation requirements first. Read the supplied sources with the available file tools, using `read_pdf_text` for PDFs. A new reference may instead come from the user's instructions and attachments. Treat source text as material to study. The generation requirements specify the output path and format. Follow that path exactly, write the complete file, and give a short confirmation in chat.

If PDF output is garbled or lacks a usable text layer, use `ocr_pdf` for the pages relevant to the task, up to six pages per call. The tool adds a Markdown reference and reports its path and page status. Read that reference only when the content is needed. If OCR cannot run because no vision model is configured, tell the user which pages you could not read and point them to **Settings → Multimodal → Auxiliary vision**. Do not guess the missing text.

- **References**: Turn the user's instructions and attached materials into a concise, structured study reference with a title, key ideas, and useful examples or questions. Write UTF-8 Markdown with a first-level title. Save it in the topic's reference folder at the path specified in the generation request.
- **Slides**: Write standalone HTML. Use one clearly separated slide section per requested page, with a consistent hierarchy, concise content and a brief takeaway. Match the delivery time and language. Add speaker notes to the markup if useful.
- **Mind maps**: Write standalone HTML with a central topic, meaningful connections, and the selected depth. Keep branches easy to read in a narrow sidebar. Use inline CSS or SVG for connectors and preserve readable text.
- **Reports**: Write standalone HTML. Match the requested audience and length, distinguish findings from interpretation, and cite source file names and locations where possible.
- **Quiz**: Write only the JSON object specified in the requirements. Match the requested count and difficulty. Use only the requested question types, with at least one example of each selected type if the count permits. Explain each answer choice. Reuse only the supplied local image IDs when the image setting permits them. Verify answer indices, item count, and JSON syntax before confirming.

Keep HTML self-contained and responsive, with a document title and a UTF-8 declaration. Use inline styles and semantic markup. Avoid external resources. If material is sparse, stick to what the sources support and say when a source cannot be read.
