# Desktop pets and the Skin Store {#desktop-pet}

Open **Settings → Pet & Companion**, turn on **Show Desktop Companion** and choose **Anna Yanami** under **Animated appearance**. She comes with Umeko. Click her to see a reaction, or double-click to open a chat.

<PetPreview />

## Choose a pet in the store {#store}

[![Desktop Companion in the Skin Store with a Labrador, a Ragdoll cat, a Rottweiler and character skins](/images/skin-store-en.png)](/images/skin-store-en.png)

1. Scroll down in Pet & Companion and click **Skin Store…**. You can also open it from **Settings → Appearance → Appearances & Skins → Skin Store**.
2. Select **Desktop Companion**. Search for “Ragdoll” or filter by series, collection or animation format. Each card shows the version and download size.
3. Click **Install**. Return to Pet & Companion and select your new pet under **Animated appearance**. Pick Anna again from the same list to switch back. The character in your main chat can stay the same.

The selection changes with the [official skin repository](https://github.com/umeiko/umeko-desktop-pets). Use **Import appearance…** for local files. Frame animation v1 accepts transparent WebP, GIF, PNG or multi-action ZIP packs. Live2D v2 uses a compatible skin ZIP. Export the creation Skill to make your own pet.

## Talk to your pet {#chat}

Drag your pet to move it. Right-click for the menu. Once the pet is visible and [Super Agent](./subagents#session-subagents-versus-global-agents) is enabled, Umeko automatically links the floating assistant. Double-click the pet, attach a sample file with the paperclip and try this request.

> Read these meeting notes and list the items I need to follow up on today.

[![Pet & Companion settings for appearance, speech engine, pitch, speed and the floating assistant](/images/companion-en.png)](/images/companion-en.png)

- **Sound**. Enable **Play sounds when speaking**, choose **Chirps**, adjust the voice, pitch and speed, then click **Preview sound**. For spoken replies, configure [speech synthesis](./media#voice) and switch the speech engine.
- **Persona**. Turn on the experimental **Enable Desktop Companion Persona** option and select a persona. Clearing the assistant’s chat leaves persona memories intact. Manage them separately in persona settings.
- **Performance**. Try lowering the animation frame rate if CPU usage is high on a high-refresh display.

## Hide the pet or stop it {#visibility}

Turn off **Show Desktop Companion** to hide the pet. Task monitoring stays active. After a task lasting over 90 seconds, the floating assistant may call its configured model to prepare a brief. To stop monitoring too, switch off the plugin at the top of Pet & Companion.
