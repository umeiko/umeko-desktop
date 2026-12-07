---
name: frontend-slides
description: Design a polished offline HTML presentation for Study Buddy, using the bundled Frontend Slides styles and source material from the current topic.
---

# Frontend Slides for Study Buddy

1. Read the Study Buddy generation requirements. Outline the argument page by page for the requested audience, duration, and page count. If a selected reference is a PowerPoint, use the offline PowerPoint extraction tool with the source file and the presentation project path. Read the extracted JSON and reuse relevant images from the returned asset folder. Preserve meaningful titles, tables and notes, and cite the original source.
2. Use [style presets](STYLE_PRESETS.md) or the [bold template index](bold-template-pack/selection-index.json) for the deck's visual direction. Shortlist from the index, read the matching preview cards and read the full design guide for the chosen look. Choose a direction from the topic and user instructions. Offer options when the user requests a comparison. Translate the chosen palette, typography, compositions, and charts to the Study Buddy player format. Use system font stacks or local fonts. Keep one clear visual hierarchy across pages.
3. Search the topic's image library for relevant figures. Use diagrams, charts, photographs, and examples where they communicate the material. Keep source captions and labels. Use native image generation for original illustrations if it is configured and helpful. Write deck.json, theme.css and the requested slides/NN.html fragments in separate calls. Put local media and fonts in assets/ and reference them with relative paths. Use optional local CSS motion with reduced-motion support. Keep slide text concise, and verify that the visual composition remains readable in the sidebar and full-screen view.
4. If enabled, call the slide HTML validation tool with the presentation source directory and requested page count. Fix missing pages, external dependencies and missing assets. Review the page order, layout and citations. Study Buddy assembles the HTML entry point, supplies the player, and lists the finished presentation in the topic's artifacts.

When adapting a finished HTML presentation, save its complete `index.html` with its local CSS, JavaScript and media in the presentation source directory. The validator will check the entry and its local references. Study Buddy then publishes the directory as one artifact.

The included preset and template files are visual references. Use the paths and page format from the generation requirements.
