# PulseWatch AI - Beginner's Guide

A step-by-step guide to running, using, and deploying PulseWatch AI, written for someone who has never run a Python web app before. If you get stuck, the Troubleshooting section (#27) covers the most common issues.

---

## 1. What PulseWatch AI does

PulseWatch AI watches websites and APIs for you. You give it a URL (like `https://myapp.com/health`), and it periodically sends a real HTTP request to that URL, measures how long it took and what status code came back, and shows you the results on a live dashboard. If a service starts failing repeatedly, PulseWatch AI raises an alert and opens an incident automatically. If you've added an AI provider API key, you can also ask an AI assistant to explain *why* an incident might be happening, based only on the real data PulseWatch collected - it will never make up numbers.

## 2. Requirements

- A Windows or macOS computer
- Python 3.11 or newer
- (Optional) A free or paid API key from OpenAI, Anthropic, and/or Google (for the AI features - everything else works without any of these)
- (Optional) Google Chrome, or any modern browser

## 3. Installing Python

- **Windows**: go to https://www.python.org/downloads/, download the latest Python 3.x installer, run it, and **make sure to check "Add Python to PATH"** on the first screen before clicking Install.
- **macOS**: the easiest way is `brew install python@3.11` if you have Homebrew, or download the installer from https://www.python.org/downloads/. macOS ships an older system Python - don't rely on that one.
- To check it worked, open a terminal (Command Prompt/PowerShell on Windows, Terminal on macOS) and run `python --version` or `python3 --version`. You should see `Python 3.11` or newer.

## 4. VS Code (optional but recommended)

Download and install VS Code from https://code.visualstudio.com/ if you want a nice editor to look at the project's code. It's not required to run the app - the startup scripts handle everything.

## 5. Getting the project onto your computer

If you downloaded a ZIP file, extract it anywhere (e.g. your Desktop or Documents folder). If you're using Git, clone the repository:
```bash
git clone <your-repo-url>
cd pulsewatch-ai
```

## 6. Environment setup

The project reads its configuration from a file called `.env`. You don't need to create this yourself - the startup scripts (`Start App.bat` / `Start App (Mac).command`) automatically copy `.env.example` to `.env` the first time you run them. You can also do it manually:
```bash
cp .env.example .env      # macOS/Linux
copy .env.example .env    # Windows
```
Every setting in `.env` has a safe default. You only need to edit it if you want to add AI API keys or change monitoring behavior.

## 7. OpenAI setup (optional)

1. Go to https://platform.openai.com/api-keys and create an API key.
2. Open `.env` in a text editor and set `OPENAI_API_KEY=sk-...`
3. Restart the app. The AI Providers page will now show OpenAI as "Configured".

## 8. Claude (Anthropic) setup (optional)

1. Go to https://console.anthropic.com/settings/keys and create an API key.
2. Set `ANTHROPIC_API_KEY=sk-ant-...` in `.env`.
3. Restart the app.

## 9. Gemini (Google) setup (optional)

1. Go to https://aistudio.google.com/apikey and create an API key.
2. Set `GEMINI_API_KEY=...` in `.env`.
3. Restart the app.

You can configure **zero, one, two, or all three** providers - PulseWatch AI works fine with none configured, and it will automatically fall back between whichever ones you do configure if the first one fails.

## 10. Manual startup (any OS)

If you prefer not to use the startup scripts:
```bash
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
uvicorn app:app --host 127.0.0.1 --port 8000 --reload
```
Then open http://localhost:8000 in your browser.

## 11. Windows startup

Double-click **`Start App.bat`**. A window will open showing progress: it finds Python, creates a virtual environment (a private folder of installed packages just for this project), installs dependencies, sets up `.env`, and launches the server in its own window. When the server is healthy, your browser opens automatically to the dashboard. Keep the server window open while you use the app; close it (or press Ctrl+C inside it) to stop.

## 12. macOS startup

First time only, make the script executable:
```bash
chmod +x "Start App (Mac).command"
```
Then double-click it in Finder (you may need to right-click -> Open the first time, since it's a downloaded script). It performs the same steps as the Windows script in a Terminal window, and opens your browser automatically. Press Ctrl+C in that Terminal window to stop the server.

## 13. Adding a service

Click **Services** in the sidebar, then **+ Add Service**. Fill in:
- **Service Name** - a label, e.g. "My API"
- **URL** - the full `https://...` address to check
- **Expected Status Code** - usually `200`
- **Check Interval** - how often to check (minimum 30 seconds by default)
- **Importance** - affects incident severity/priority

Click **Save Service**. PulseWatch AI validates the URL is safe to monitor (see SECURITY.md) before saving.

## 14. Running a manual check

On the Services list, click **Run Check** next to any service to trigger an immediate real HTTP request, without waiting for the next scheduled check.

## 15. Automatic monitoring

Once a service is added and enabled, the background scheduler checks it automatically at its configured interval - you don't need to keep the browser tab open, and monitoring continues as long as the server process is running.

## 16. Dashboard

The Dashboard shows summary cards (total/online/degraded/offline services, open alerts/incidents, average response time, checks today), charts (response time, checks by status, incidents by severity, checks over time), and tables of current status, recent alerts, recent incidents, and the latest checks. It updates live via WebSocket.

## 17. Metrics

Click into any service (from Services or Dashboard) to see its detail page: current status, latency, uptime over different time windows, latency history and availability charts, and a table of recent checks.

## 18. Alerts

The **Alerts** page lists every alert PulseWatch has raised - service offline, high latency, HTTP 5xx, repeated failures, recovery, and anomalies - with severity and status. You can acknowledge or resolve alerts manually.

## 19. Incidents

The **Incidents** page lists incidents PulseWatch has opened automatically (after 3 consecutive failures by default) or that you created manually. Click into one to see its full timeline, add notes, and mark it resolved.

## 20. AI incident analysis

On an incident's detail page, click **🤖 AI Incident Analyst**. If you've configured at least one AI provider, PulseWatch sends the real, verified evidence about that incident (checks, status changes, logs, timeline) to the AI and displays a summary, observed symptoms, hypotheses (clearly labelled as hypotheses, with a confidence score), and recommended next steps. If no AI provider is configured, you'll see a clear message saying so - the incident data itself is still fully available.

## 21. Logs

The **Logs** page lets you paste log text or upload a small `.log`/`.txt`/`.json` file. PulseWatch parses it deterministically (timestamp, level, source, message), shows counts and detected error patterns, and - if AI is configured - can generate an AI summary of the most important errors.

## 22. Anomalies

The **Anomalies** page lists latency anomalies PulseWatch has detected using statistics (not AI) - a service whose latency suddenly deviates significantly from its own recent baseline. Click "Explain" on any anomaly for an AI-generated plain-language explanation (if AI is configured).

## 23. Reports

The **Reports** page generates a Daily Health Summary, Executive Status Report, or Technical Incident Report, using your real monitoring data. If AI is configured, the report reads as natural prose; if not, you still get a complete, well-organized report built directly from the data. Export any report as Markdown, TXT, JSON, or HTML.

## 24. WebSockets

The little indicator in the top bar shows **LIVE** (green) when your browser is connected to PulseWatch's real-time feed, **RECONNECTING** while it tries to reconnect, or **POLLING** (blue) if it's fallen back to checking for updates every few seconds instead. You never lose functionality - just the "instant" feel - if WebSockets can't connect (e.g. through certain restrictive proxies).

## 25. Local/private monitoring

By default, PulseWatch AI refuses to monitor `localhost`, `127.0.0.1`, private network addresses, and cloud metadata addresses, to prevent it from being used to probe your own internal network (SSRF protection). If you want to monitor something running on your own machine during local development, set `ALLOW_PRIVATE_MONITORING=true` in `.env` and restart. **Never set this to `true` on a publicly deployed instance.**

## 26. Security protections

See [SECURITY.md](SECURITY.md) for the full write-up. In short: URLs are validated before every request (scheme + resolved IP address + every redirect hop), response bodies are size-limited and not stored, uploaded log files are only ever read as text, and anything AI-adjacent explicitly treats log/incident content as untrusted data rather than instructions.

## 27. Troubleshooting

- **"Python was not found"**: reinstall Python and make sure "Add to PATH" was checked (Windows), or use `python3` instead of `python` (macOS).
- **The server window shows dependency install errors**: delete the `venv` folder and re-run the startup script so it rebuilds from scratch.
- **Browser doesn't open automatically**: manually go to http://localhost:8000
- **"Address already in use" / port 8000 busy**: another program is using port 8000. Close it, or edit `PORT` in `.env` and change the `uvicorn ... --port 8000` command accordingly.
- **A service I added always shows Offline**: check its detail page for the exact error message (DNS error, timeout, connection refused, unexpected status code) - it's telling you exactly what happened, not guessing.
- **AI features say "No AI provider configured"**: add at least one API key to `.env` and restart the app.
- **My URL was rejected when adding a service**: PulseWatch blocks private/internal addresses by default - see #25/#26 above.

## 28. GitHub

To upload this project to GitHub:
```bash
cd pulsewatch-ai
git init
git add .
git commit -m "Initial commit: PulseWatch AI"
git branch -M main
git remote add origin https://github.com/<your-username>/pulsewatch-ai.git
git push -u origin main
```
`.gitignore` already excludes your `.env` file, the virtual environment, and the local database, so secrets and generated data never get committed.

## 29. Render

1. Push the project to GitHub (#28).
2. Go to https://render.com, sign in, click **New +** -> **Web Service**.
3. Connect your GitHub repository (Render will detect `render.yaml` automatically, or configure manually - see #25 in README.md).
4. **Build Command**: `pip install -r requirements.txt`
5. **Start Command**: `uvicorn app:app --host 0.0.0.0 --port $PORT`
6. Click **Create Web Service**. Render will build and deploy; you'll get a public URL like `https://pulsewatch-ai.onrender.com`.

## 30. Render environment variables

In the Render dashboard, under your service's **Environment** tab, you can add:
- `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` (optional, for AI features)
- `DATABASE_URL` (optional, for a persistent PostgreSQL database instead of ephemeral SQLite)
- Any of the other variables from `.env.example` if you want non-default behavior

Never commit real API keys to `render.yaml` or any file in the repository - always set them through the Render dashboard.

## 31. Database limitations

By default, PulseWatch AI uses a local SQLite file (`pulsewatch.db`). This is fine for local use and demos. On Render's free tier, the filesystem is ephemeral - your data can be lost on redeploy or restart. For persistent history in production, create a Render PostgreSQL database and set `DATABASE_URL` to its connection string.

## 32. Stopping the application

- **Windows**: close the "PulseWatch AI - Server" window, or click inside it and press Ctrl+C.
- **macOS**: click into the Terminal window running the server and press Ctrl+C.
- **Manual startup**: press Ctrl+C in the terminal where `uvicorn` is running.

---

Built by **Oleh Datsyk**.
