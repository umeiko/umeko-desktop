# Themes & characters {#themes-characters}

## Make text comfortable {#make-text-comfortable}

Under **Settings → Appearance**, choose a TTF, OTF, TTC or OTC font file and drag the size slider. Check letters and numbers in the sample, then release to apply the size across the app. If text looks cramped, check **Shortcuts** for the reset shortcut.

**Settings → Appearance** switches between Simplified Chinese and English and scales text from 30% to 200%. The change is saved automatically. Conversation contents, project names and custom provider data stay in their original language.

[![Language and text-size settings](/images/appearance-en.png)](/images/appearance-en.png)

## Choose colors and characters separately {#choose-colors-and-characters-separately}

Themes control colors. The main character supplies welcome art, avatars, reply interactions, loading and file-catching art. You set them separately, and your character stays the same when you change themes.

Sea-salt blue is a color theme that works with any main character. Open **Appearance → Appearances & Skins → Main Character** to select a built-in or import a character ZIP. Complete built-in main characters include Yanami, Komari, Kaju Nukumizu, Tiara Basori and Whale Girl. They are always kept, so you can switch back at any time.

Lemon Yellow pairs a yellow palette and green accents with its own chat wallpaper. A custom wallpaper takes precedence. To restore the theme artwork, go to **Appearance → Chat wallpaper → Configure wallpaper**, choose **Restore defaults**, and apply.

Assign subagent slots under Main Character. Super Agents choose a character during creation or editing. Kazuhiko Nukumizu is available as a subagent character. Choose Desktop Companion on the same page for your pet’s appearance. Configure its voice and persona in [Pet & Companion](./desktop-pet).

[![Theme cards, icon style and chat wallpaper](/images/themes-en.png)](/images/themes-en.png)

*Browse **Manage themes → Theme Store** and try Outline or Soft Tint icons. You can download and import the [pure-white theme](/examples/pure-white.umeko-theme.json) used in these screenshots.*

[![Main character selection and ZIP import](/images/characters-en.png)](/images/characters-en.png)

*Select a built-in character, import a ZIP, or export the character-making Skill at the bottom.*

## Create and import themes {#create-and-import-themes}

Open **Appearance → Manage themes** to import a theme or copy the theme creation prompt. Use the **…** menu next to a custom theme to export or delete it. You can also ask the agent to create a theme.

> Create and apply a pure-white theme with a muted green accent and readable text. Keep my current character.

Import a theme JSON to apply its colors. Importing the same ID updates the theme. A ZIP with the theme JSON and a wallpaper applies both together. You can also ask the agent to read the `themes` guide in `umeko_desktop` and change your chat wallpaper.

## Create character packs {#create-character-packs}

Export the character-making Skill from the character dialog. Give it to an agent to prepare transparent art, a manifest and optional dialogue, then package them in a ZIP. Importing copies the whole pack into the profile, so you can delete the original creation folder afterwards.

Packs consist of JSON and images, with every asset inside the pack. See the [character asset specification](https://github.com/umeiko/umeko-desktop/blob/main/docs/characters.md) for formats and limits. This reference is written in Chinese.
