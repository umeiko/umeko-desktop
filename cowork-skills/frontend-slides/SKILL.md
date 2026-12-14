---
name: frontend-slides
description: Design an offline HTML presentation in a CoWork workspace using the bundled Frontend Slides styles and the selected sources.
---

# Frontend Slides for Study Buddy

1. Use the bundled HTML templates. In Umeko, `localCapabilities.get` with ID `html-slides` reports the bundled paths; no separate engine download is required. Read the current generation requirements. Outline the argument for the requested audience, duration, and page count. For a PowerPoint reference, use the app-provided offline extraction tool when available. With an already available Node.js executable and shell tool, the bundled `scripts/extract-pptx-offline.mjs <input.pptx> <output_dir>` can also extract it locally. Read the extracted JSON and reuse relevant images from the returned asset folder. Preserve meaningful titles, tables and notes, and cite the original source.
2. Use [style presets](STYLE_PRESETS.md) or the [bold template index](bold-template-pack/selection-index.json) for the deck's visual direction. Shortlist from the index, read the matching preview cards and read the full design guide for the chosen look. Choose a direction from the topic and user instructions. Offer options when the user requests a comparison. Translate the chosen palette, typography, compositions, and charts to the Study Buddy player format. Use system font stacks or local fonts. Keep one clear visual hierarchy across pages.
3. Use relevant figures from the selected sources and the topic's image library when the library is available. Keep source captions and labels. Use native image generation for original illustrations if it is configured and helpful. Put local media and fonts in `assets/` and reference them with relative paths. Keep the deck readable in the sidebar and full-screen view.
4. For the Study Buddy presentation generator, write `deck.json`, `theme.css`, and the requested `slides/NN.html` fragments in separate calls. The app assembles the HTML entry point and supplies the player. For Office creator or a task that requests a complete `index.html`, write the HTML entry point with its own navigation and include its local dependencies.
5. Use the slide HTML validation tool if it is available. Review the page order, layout, citations and local asset paths before delivering the presentation.

When adapting a finished HTML presentation, save its complete `index.html` with its local CSS, JavaScript and media in the presentation source directory. The validator will check the entry and its local references. Study Buddy then publishes the directory as one artifact.

The included preset and template files are visual references. Use the paths and page format from the generation requirements.
