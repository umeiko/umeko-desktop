# Data analysis with Rubik {#database}

Use a regular attachment to inspect a few columns. Use the Database Widget for repeat queries, joins and traceable calculations. This walkthrough requires **Windows x64, a local workspace and the embedded Pi runtime**.

::: info Version differences
The automatic sidebar, first-task setup and Rubik switch in Data analysis landed on `main` after v0.10.1. On older versions, install the components under **Settings → Database** and open **Database** from the Widget menu below the chat.
:::

[![Rubik switch at the top of the Database sidebar and its three source scopes](/images/database-en.png)](/images/database-en.png)

## Decide how to handle tables {#switch}

Create an instance under **Cowork → Data analysis**. New conversations use regular attachments by default and require no database installation. The Rubik switch at the top right affects this conversation only.

- **On**. Sending the first task can install the missing data engine and embedding model via [local capabilities](/en/guide/local-capabilities), then continue the task. If the download pauses or fails, check the restored message and attachments before sending again.
- **Off**. Tables go to ordinary file or Office tools, including tables you attached before turning the switch off. This skips automatic installation and indexing. Existing sources remain available when you turn it back on.
- **Exclude one file**. Choose a regular attachment from its purpose menu. The database marker disappears. Turning Rubik back on preserves this choice.

The default under **Settings → Database** applies to regular chats. Safe mode, a remote workspace or a disabled Database Widget can prevent setup.

## Reconcile five orders {#example}

1. [Download the sample orders](/examples/spring-orders.csv) and save the CSV. It contains five orders, including one full refund.
2. Turn Rubik on. Drag the file to the current session and release it when that section is highlighted. Wait for the source to become ready and send this prompt.

> Use only spring-orders.csv. Group by store and subtract refund from paid. Show payments, refunds and net sales for each store. Include fully refunded orders. Give me the totals and show the calculation.

| Store | Paid | Refunded | Net |
| --- | ---: | ---: | ---: |
| East | 235 | 85 | 150 |
| West | 170 | 10 | 160 |
| Total | 405 | 95 | **310** |

Open the question in query history. If SQL is available, check the grouping and refund formula. If totals differ, ask for the order IDs used. Order 105 contributes zero net sales but still counts toward payments and refunds.

## Choose a scope {#scope}

| Scope | Who can query it | Example |
| --- | --- | --- |
| Current session | Just this instance or chat | Orders for this review |
| Current project | Local chats in the same working directory | Store list or project definitions |
| Global | Local chats with Database enabled | Shared product catalog |

Tables can be unencrypted XLSX, XLS or CSV files. Engines with document support also accept DOCX, Markdown, TXT and PDF. Use a one-query reference for temporary context. If your engine supports business rules, save the refund formula as a reusable rule when adding a source.

When an original changes, right-click its entry to rebuild the table or replace the document. Removing a source clears its index and cache and leaves the original file intact. The database runs locally. Relevant information may still be sent to your selected model.
