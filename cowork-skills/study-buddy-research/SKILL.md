---
name: study-buddy-research
description: Investigate an open-ended question through planned, iterative source discovery, verification and a cited HTML report.
---

# Deep research

1. Read the generation requirements. Break the research question into a small set of subquestions. Consider definitions, timeframe, evidence needed, and alternate interpretations. Share a short plan in chat before collecting evidence.
2. Respect the selected scope. For selected files, read them with `read` or `read_pdf_text`. When web research is selected, use `web_search` to discover sources and `web_fetch` to read original pages. For relevant publicly accessible PDF papers, use `web_download_pdf` with the direct PDF URL and paper title. It saves the PDF under the topic's references. Read that local file with `read_pdf_text`. For relevant pages that are blank or garbled after extraction, use `ocr_pdf` on no more than six pages per call. It saves a Markdown reference, which you can read when needed as evidence. If no vision model is configured, describe the unreadable pages and point the user to **Settings → Multimodal → Auxiliary vision**. Cite only claims from sources you actually read.
3. Keep an evidence list as you go. Record the claim, publisher, date when available, file location or actual URL, and any measurement conditions. Prefer primary documentation, data and original studies. Find independent evidence for important disputed claims. Search again for gaps, contradictory results, and more recent versions where dates matter.
4. Match the depth. Standard research covers the key subquestions and relevant source disagreements. Extended research explores alternatives, independently checks material claims, and looks for boundary conditions. Stop when further searching adds little or the available sources cannot answer the question. State material gaps and tool failures.
5. Write a standalone HTML report at the requested path. Put the main finding first, then explain the evidence and trade-offs. Keep findings, reasonable inferences and open questions distinguishable. Use numbered citations near the claims, with a sources section linking to the pages you actually read or naming the local files and sections. Use a readable, responsive layout with no external assets. Send a short completion message in chat.
