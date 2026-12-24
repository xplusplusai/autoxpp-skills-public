# autoxpp-common — shared free layer

Files used by more than one skill **where at least one of those skills is free** (published to the public repo). This folder is not a skill: it has no `SKILL.md` and is never invoked.

## The layering rule

- A free skill may reference only free skills and `autoxpp-common/`.
- A Pro skill may reference anything, including `autoxpp-common/`.
- A file that a free skill needs belongs here, not in a Pro skill's folder and not in the Pro-only shared `scripts/` folder.

The public sync job (`.github/workflows/sync-downstream.yml`, job `push-public-skills`) runs `.github/scripts/check-public-deps.sh` first and stops if a public skill references a file outside the public set.

## Contents

| File | Used by | Purpose |
|------|---------|---------|
| `scripts/focus_maximize_vs.ps1` | build, sql-jit | Show / restore the VS2022 window (`-Restore` for an invisible window). Never use `-Hide`. |
| `scripts/continue_without_code.ps1` | build, sql-jit | Click "Continue without code" on the VS2022 start window via UIA. |
| `scripts/dismiss_sdk_dialog.ps1` | build, sql-jit | Dismiss the cold-start "Please install Modeling SDK" dialog. |
| `scripts/handle_solution_dialog.ps1` | sql-jit | Pick the Default solution and click Done in the Power Platform "Select Solution" dialog. |
| `scripts/sql.py` | sql-jit, tester, dev-v2, fo-investigate, test-data-seeder | Read-only D365 F&O SQL CLI (`query`, `status`). Reads JIT credentials from `~/.autoxpp/ude-configs.json` → `udeConfigs[].sqlCache`, written by `/autoxpp-sql-jit`. Rejects write statements. Needs `pyodbc` (or `pymssql`). |
| `scripts/signin.py` | browser-v2, tester, test-data-seeder | Signs in on the Microsoft login page of the open `playwright-cli` browser. Reads the account from `~/.autoxpp/ude-configs.json` → `udeConfigs[].login`. The password never appears in a command, in output or in a file. Prints one line: `SIGNED_IN`, `ALREADY_SIGNED_IN` or `FAILED: <reason>`. stdlib only. |

## How a skill finds these files

- **Installed locally** (public repo or source checkout): `{skills-root}/autoxpp-common/scripts/<file>`, where `{skills-root}` holds the `autoxpp-*` folders.
- **Served by the AutoXPP MCP server**: `get_reference("autoxpp-common/scripts/<file>")`, with the extension.

## Usage

```bash
python autoxpp-common/scripts/sql.py status --env <env-name>
python autoxpp-common/scripts/sql.py query --env <env-name> \
  --sql "SELECT TOP 10 ItemId, Qty FROM InventTrans WHERE DataAreaId = '<DA>'"
```
