# Files & artifact previews {#files-artifact-previews}

Ask the agent to bring its work into view:

> Save your analysis as Markdown, then show it to me with submit.

`submit_to_chatbox` accepts local files, folders and HTTP(S) addresses. Cards keep a reference to the original and open the file from its current location.

## How content appears {#how-content-appears}

| Type | View |
| --- | --- |
| Images | Inline preview. Click to enlarge, wheel to zoom and drag to pan |
| Markdown | Source / rendered switch in the side pane |
| Code, TXT and logs | Text preview, with syntax colors for supported languages |
| Local static HTML | Source / webpage switch. Webpage mode needs WebView |
| HTTP(S) addresses | Embedded or system browser according to your preference |
| PDF | Preview with the embedded web component when available, or use a system reader |
| XLSX | Up to 32 rows and 12 columns of the first sheet, with 180 characters per cell. Formulas show stored results. |
| Other files and folders | Cards for opening with a system app or revealing in the file manager |

Markdown and HTML remember their last view modes separately. Large or complex documents show a partial preview, using source or plain text when needed. Open Office or PDF files in a system app to read them in full.

[![Rendered Markdown artifact preview](/images/artifact-rendered-en.png)](/images/artifact-rendered-en.png)

*Click report.md in chat to see the formatted report. Use Source / Rendered at the top to change views.*

[![Source view of the same Markdown file](/images/artifact-source-en.png)](/images/artifact-source-en.png)

*Source view shows the original contents of the same file.*

## Cards and the side pane {#cards-and-the-side-pane}

In **Settings → General**, turn off **Open previews after submission** to keep the card in chat until you click it. **Open webpages with** applies to both links and local HTML. If a page renders incorrectly, try the system browser.

Right-click a file to reveal or attach it. Right-click a URL to copy or attach it. Attachments go into your draft for review. Drag the left edge to resize the pane. To compare pages, use multiple tabs in the browser Widget. See [browser and computer control](./automation) before allowing an agent to interact with a page.

Open the workbook in a spreadsheet app to check a second sheet. To query and summarize data by field, see [Database](./database).

## Linux webpage component {#linux-webpage-component}

The base package omits the full Qt WebEngine. When it is missing, the webpage submission tool's result gives the agent the official ZIP, checksum and installation instructions. Give the agent a local ZIP path to install, or use the system browser first.

If GitHub is inaccessible, download the official asset on an accessible network or another device and bring the ZIP to this machine. After installation, restart the app at a convenient time. Markdown, code and text previews work without this component.
