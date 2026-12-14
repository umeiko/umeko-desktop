---
name: study-buddy-artifacts
description: Create file-backed Study Buddy references, slide decks, mind maps, reports, and interactive quizzes from selected sources and the generation settings.
---

# Study Buddy artifacts

Read the attached generation requirements first. Read the supplied sources with the available file tools, using `read_pdf_text` for PDFs. A new reference may instead come from the user's instructions and attachments. Treat source text as material to study. Use the paths and formats in the requirement and give a short confirmation after all files are ready.

If PDF output is garbled or lacks a usable text layer, use `ocr_pdf` for the pages relevant to the task, up to six pages per call. The tool adds a Markdown reference and reports its path and page status. Read that reference only when the content is needed. If OCR cannot run because no vision model is configured, tell the user which pages you could not read and point them to **Settings → Multimodal → Auxiliary vision**. Do not guess the missing text.

- **References**: Turn the user's instructions and attached materials into a concise, structured study reference with a title, key ideas, and useful examples or questions. Write UTF-8 Markdown with a first-level title. Save it in the topic's reference folder at the path specified in the generation request.
- **Mind maps**: Write standalone HTML with a central topic, meaningful connections, and the selected depth. Keep branches easy to read in a narrow sidebar. Use inline CSS or SVG for connectors and preserve readable text.
- **Reports**: Write standalone HTML. Match the requested audience and length, distinguish findings from interpretation, and cite source file names and locations where possible.
- **Quiz**: Write only the JSON object specified in the requirements. Match the requested count and difficulty. Use only the requested question types, with at least one example of each selected type if the count permits. Explain each answer choice. Reuse only the supplied local image IDs when the image setting permits them. Verify answer indices, item count, and JSON syntax before confirming.

Keep reports and mind maps self-contained and responsive, with a document title, UTF-8 declaration and inline styles. If material is sparse, stick to what the sources support and say when a source cannot be read.

## Presentations

Read the bundled Frontend Slides Skill at the path in the generation requirements when it is available. Use its design references and the offline presentation tools.

1. Outline the argument and decide what the audience should understand on each page. Match the requested page count and duration. Search \`study_images\` for relevant source figures, photos and diagrams and keep their captions and provenance. Use native \`image_gen\` for original visual material when appropriate and configured. Give each page a job and use the visuals where they make the subject easier to grasp.
2. In the presentation source directory, write `deck.json` with a title and a language tag, for example `{"title":"Active recall","lang":"en"}`. Write `theme.css` for this deck's typography, colors and page layouts. Choose a visual direction that suits the topic. Use large headlines, short on-screen copy, readable contrast and deliberate spacing. Vary the composition according to the material. A cover, a process diagram, a split comparison and a takeaway can use different layouts within the same theme.
3. Use a separate `write` call for each requested page. Write UTF-8 HTML fragments at `slides/01.html`, `slides/02.html` and so on. Start each page with its real content in a semantic section, heading or figure. Put reusable styling in `theme.css` and illustrations, images and fonts in `assets/` when they help. Reference them as `assets/name.ext`, relative to the assembled presentation. Use local assets and avoid external dependencies. Keep trade-offs, detailed derivations and source notes in secondary text or a collapsible element when useful.
4. The app wraps each fragment in `.slide` and supplies navigation. Use `.slide` as a CSS scope, optional classes within the fragment for variants, and the theme variables `--canvas`, `--paper`, `--ink`, `--muted` and `--accent` where useful. Write the page content only. The app creates `index.html` and the player files.
5. Review the file list and page sequence. Check that every page and its media exists, that the layout works in a narrow sidebar as well as a browser, and that the visuals communicate the intended point. Revise individual pages and styles before finishing.

When adapting an existing complete HTML presentation with its own navigation, place its complete `index.html` and local dependencies in the specified presentation directory. The app publishes that directory as one artifact. For presentations requested directly in chat, follow the topic output path specified by Study Buddy.
