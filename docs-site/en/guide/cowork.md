# Cowork and custom roles {#cowork}

For a weekly briefing, define the workflow once as a **Coworker**. Create a separate **instance** for each project. Instances share the role’s actions and tools, while each keeps its own conversations, sources and outputs.

[![Cowork workbench with roles, tools and entry points](/images/cowork-en.png)](/images/cowork-en.png)

## Pick a starting point {#choose}

Open **Cowork** at the bottom left. Choose a card in the workbench, click **Use**, name the instance and confirm its working directory. The sidebar lists roles with instances. Return to the workbench to find an unused role.

| Goal | Role | First step |
| --- | --- | --- |
| Study lecture notes | Study Buddy | Add two lectures and request questions with page references |
| Prepare a deliverable | Office creator | Choose Word, Excel, PowerPoint or HTML and describe the audience |
| Preserve a paper’s layout | Paper translator | Add a PDF, translate it and check equations in the bilingual copy |
| Extract text from screenshots | Quick OCR | Add an image for local recognition |
| Compare sources | Knowledge insights | Choose a folder and ask for contradictions with supporting evidence |
| Make a cover or clip | Image and video studio | [Configure a model](/en/guide/media) and specify aspect ratio, purpose and references |
| Query the same tables repeatedly | Data analysis | Add data by scope in the [Database sidebar](/en/guide/database) |
| Follow a set of sources | Morning Briefing | Select sources and run a sample before scheduling it |

On `main` after v0.10.1, an empty Cowork conversation offers sample prompts above the composer. **Clicking one sends it immediately.** To change the wording, type your own request instead. The shortcuts disappear after the conversation starts.

Quick OCR tries the local engine first. If recognition fails, it can ask to use a vision model for this OCR session only. Check whether the image is appropriate to share before agreeing. Check [local capabilities](/en/guide/local-capabilities) for missing components.

## Make a briefing you can verify {#briefing}

[![Morning Briefing with creation options, sources, schedule and outputs](/images/briefing-en.png)](/images/briefing-en.png)

1. Select two or three reliable sources. Add local references if needed and specify the time window.
2. Pick an in-depth or general briefing. Ask for the date and original link for each story. Open the result in the outputs section and check a few references.
3. For a video briefing, specify duration, language and narration. Ask the agent to check rendering dependencies, monitor progress and preview the finished file. If a long job stops, have it inspect the existing script and render log before resuming.
4. Once the sample works, set the publication time in scheduled tasks. Keep the working directory and sources available. Pause the schedule when needed.

> Cover only updates from the last 24 hours. Give one sentence on the change and one on its impact. Include dates and links. List unreachable sources separately and leave out older stories.

## Build your own Coworker {#build}

Create a custom role in the workbench and start an instance. Turn on build mode at the top right. Built-in roles do not have this switch. Try sending this request to the builder.

> Make a weekly review assistant. Keep actions, references and outputs in the sidebar. Add a “Create review” card with fields for the week, team and focus. Only after I click Run, read this instance’s references and produce a one-page HTML review with facts, risks and open questions. Set up the card now and wait to generate the report.

The builder can write Skills, register MCP servers and adjust tools and actions. It uses the main agent’s tools and approval settings. Switching back restores your original conversation with the role’s configured tools. Each mode has separate messages, drafts and tasks. Switching leaves background work running.

**Edits affect every instance of the role.** Put reusable rules in actions or Skills. Leave build mode and test with sample data first. Before deleting a custom role, save any outputs you need and review the confirmation from the trash icon in the workbench.

A regular chat can also use `umeko_desktop` to look up the `cowork` help topic and create a role. See the [builder interface](https://github.com/umeiko/umeko-desktop/blob/main/runtime/umeko-docs/cowork.md) for fields and action templates.
