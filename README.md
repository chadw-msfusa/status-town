# Status Town

A static GitHub Pages dashboard that aggregates public incident updates from:

- Salesforce
- GoFundMe Pro
- Asana
- Microsoft Azure
- Google
- Slack
- GitHub
- Pantheon

Updates appear newest first and link to the vendor source. Failed retrievals are marked **unavailable** or **error**, never healthy.

## Scope

- Information comes from vendor-published sources and is not an independent health assessment.
- Severity is mapped from vendor labels and wording:
  - 1 dumpster fire: low
  - 2: moderate
  - 3: significant
  - 4: high
  - 5: critical
  - 🤔: unknown or unspecified
- Microsoft data comes from the public Azure status feed. Microsoft 365 service health generally requires authentication and is not included.
- Public endpoints and formats may change without notice.
- Always check the linked vendor page before making operational decisions.

## Deploy to GitHub Pages

1. Copy the project files to the `main` branch of a GitHub repository.
2. Open **Settings → Pages**.
3. Set **Source** to **GitHub Actions**.
4. Open **Actions → Refresh status data and deploy Pages**.
5. Select **Run workflow**.
6. Open the Pages URL after deployment completes.

No credentials should be required for configured public endpoints.

## Automatic refresh

The workflow runs four times per hour, in UTC:

```yaml
schedule:
  - cron: "7,22,37,52 * * * *"
```

GitHub may start scheduled runs a few minutes late. Use a manual run for immediate updates, testing, failed runs, or schedules disabled due to inactivity.

Do not add another Pages deployment workflow, as deployments may conflict.

## Run locally

Python 3 is required:

```bash
python scripts/fetch_status.py
python -m http.server 8000
```

Open `http://localhost:8000` and stop the server with `Ctrl+C`.

Do not open `index.html` directly; browser security may block `data/status.json`.

## Project files

```text
.
├── .github/workflows/refresh-and-deploy.yml
├── data/status.json
├── scripts/fetch_status.py
├── TD.jpg
├── dumpster-fire.png
├── index.html
├── styles.css
├── app.js
└── README.md
```

Keep `TD.jpg` and `dumpster-fire.png` in the repository root unless their references are updated.

## Endpoint overrides

These environment variables can override default endpoints:

- `SALESFORCE_STATUS_API`
- `GOFUNDME_PRO_STATUS_API`
- `GOFUNDME_PRO_STATUS_PAGE`
- `ASANA_STATUS_API`
- `MICROSOFT_STATUS_FEED`

Example:

```yaml
- name: Retrieve public status data
  env:
    GOFUNDME_PRO_STATUS_API: https://example.org/api/v2/incidents.json
  run: python scripts/fetch_status.py
```

Use only official public endpoints. Never store credentials, personal data, patient information, or private operational information in the repository.

## Data states

`data/status.json` contains the retrieval time, source states, diagnostic messages, and normalized incidents.

Source states are:

- **available:** Retrieved successfully, including feeds with no incidents.
- **unavailable:** The source could not be reached.
- **error:** Retrieval or parsing failed.
- **pending:** No result has been generated.

Unavailable, error, or pending sources must not be shown as healthy.

## Troubleshooting

### Old dashboard version

1. Confirm the latest workflow and deployment succeeded.
2. Confirm it used the latest `main` commit.
3. Hard-refresh the page:
   - Windows/Linux: `Ctrl+Shift+R` or `Ctrl+F5`
   - macOS: `Cmd+Shift+R`
4. Clear the site’s browser data if needed.

### Missing `github-pages` artifact

Ensure the workflow includes:

```yaml
- name: Configure GitHub Pages
  uses: actions/configure-pages@v5

- name: Upload static site
  uses: actions/upload-pages-artifact@v3
  with:
    path: "."

- name: Deploy to GitHub Pages
  id: deployment
  uses: actions/deploy-pages@v4
```

Commit the fix and start a new workflow run.

### Source unavailable

Check the **Retrieve public status data** workflow log. Common causes include endpoint outages or changes, response-format changes, network failures, and parser errors.

Do not manually mark the source healthy. Fix the endpoint or parser and rerun the workflow.

## Disclaimer

This dashboard may be delayed or incomplete. Consult the original vendor status pages for current, authoritative information.
