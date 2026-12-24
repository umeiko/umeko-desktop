# 数据库 (Database)

Umeko Database integrates a local spreadsheet query engine (`umeko-rubiksql`) and local Chinese embedding model directly into everyday local chats on Windows x64.

## Setup & Controls
- **Install & Configure**: Open **Settings → 数据库** to download the engine and embedding model (or import both offline ZIP archives from local files).
- **Default Behavior**: Once installed, Database is enabled by default for new local built-in Pi chats (configurable in **Settings → 数据库**). The shared local daemon starts lazily only when a Database tool is invoked or when managing sources, and unloads idle embedding memory automatically.
- **Per-Chat Toggle & Query log**: Open the **Widgets** menu on the main chat page to see Database status, toggle Database on/off for the current chat, or open the **数据库** side panel. Use **资料库** (Library) to browse `Current chat` / `Current project` / `Global` sources and **查询记录** (Query log) to inspect full SQL query history and CSV exports.

## Data Scopes
- **Global (`global`)**: Persistent spreadsheets configured in **Settings → 数据库**, readable from any local chat where Database is enabled.
- **Project (`project`)**: Persistent spreadsheets bound to a local workspace directory, automatically visible in chats opened under that workspace and isolated from other projects.
- **Current chat (`session`)**: Ad-hoc `.xlsx` / `.xls` / `.csv` files added inside a conversation via `add_data_file` or the Database side panel; automatically purged when that conversation is deleted without affecting global or project sources.

## Tools & Workflow
When Database is enabled in a chat, its four MCP tools (`add_data_file`, `data_status`, `list_data`, `ask`) and built-in `database` Skill are active automatically:
1. Call `list_data` to inspect ready sources across `session`, `project`, and `global`.
2. Call `add_data_file` with an absolute path for each newly attached `.xlsx` / `.xls` / `.csv` marked **数据库** (Database). Never import a file marked **普通附件** (Ordinary file). For imports, poll `data_status` until `ready`.
3. Call `ask` specifying `source` (and `scope` if needed) to obtain verified results, exact SQL, row count, and full exported CSV.

## Privacy & Limits
- Supported formats: unencrypted `.xlsx`, `.xls`, and `.csv` files.
- Only table schemas and query snippets required to answer are sent to the active chat's selected model; model credentials are short-lived, session-scoped, and never stored in engine files.
- Engine indexes live in an isolated private folder denied to agent file/shell tools under Windows Sandbox.
- Database is unavailable in remote workspace sessions and External Pi sessions.
