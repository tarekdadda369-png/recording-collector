# صندوق التسجيلات — Recording Collector (the online inbox)

This is the **only piece that goes online.** The employee recorder must run locally on each
employee's PC (it opens a real browser they drive). When the employee presses FINISH, the
recorder uploads the finished recording here, so the whole team collects every recording from
every employee in one place — even though the big automation platform isn't deployed yet.

```
Employee PC (start_recorder.bat)  ──upload on FINISH──►  this collector on Render  ──►  team dashboard
   browser opens locally ✅                                 one online inbox 📥
```

---

## 1. Deploy on Render (5 minutes, once)

1. Push this repo to GitHub.
2. Render → **New** → **Blueprint** → pick this repo. Render reads `render.yaml` (at the repo
   root) and provisions the web service + a 1 GB persistent disk automatically.
3. After it deploys, open the service → **Environment** → copy the auto-generated
   **`COLLECTOR_TOKEN`** value. (This is the shared password.)
4. Your inbox URL is `https://<your-service>.onrender.com`.

> The `starter` plan (or higher) is required — the free plan can't attach a persistent disk,
> and recordings would be lost on every restart.

---

## 2. Point each employee's recorder at the inbox

On each employee PC, create a file named **`.env`** next to `start_recorder.bat` containing:

```
COLLECTOR_URL=https://<your-service>.onrender.com
COLLECTOR_TOKEN=<the token you copied from Render>
```

That's it. Next time they record and press FINISH, the green badge **"↑ أُرسل للفريق"**
("sent to team") confirms it uploaded. If the inbox is unreachable, the recording is still
saved locally and the badge turns red — nothing is lost.

> If `.env` isn't loaded automatically on their machine, set the two variables in the system
> environment, or prepend them in `start_recorder.bat`:
> `set COLLECTOR_URL=...` and `set COLLECTOR_TOKEN=...` before the `uvicorn` line.

---

## How "Send without stopping" works (important)

The employee never has to wait for the network, and a recording is **never lost**:

1. On FINISH the recording is saved locally **and** dropped into a local **outbox**.
2. A background worker delivers every outbox item to the inbox and **retries forever** —
   it survives the inbox not being deployed yet, the laptop being offline, or Wi-Fi dropping.
   The moment the inbox is reachable, everything queued drains automatically.
3. The page shows a live **Delivery to team** status: ⏳ how many are still sending vs.
   ✅ all delivered. The blue **"Send to team now"** button forces an immediate attempt.

So you can hand the recorder to employees **today, before IT finishes the deploy**. They
record; everything queues; the instant you set `COLLECTOR_URL` + `COLLECTOR_TOKEN` (step 2)
and restart their recorder, every backlog recording flushes to your inbox on its own.

**15+ at the same time:** each employee runs their own recorder locally, so 15 employees =
15 outboxes all draining into the one inbox. The collector handles concurrent uploads and
files each one organized — no collisions (every file gets a unique timestamp+id name).

## 3. View the recordings (team)

Open the inbox URL, enter the token, and you'll see a dashboard listing every recording:
site, service, type, step count, valid/needs-review, employee, date — with a **download** link
for each. That downloaded `.json` is the record-of-truth an engineer reviews and turns into a
production automation.

---

## Security notes

- Uploads require the `X-Token` header; the dashboard and downloads require `?token=`.
  With no token configured the service refuses everything (fail-safe).
- Path traversal on `/download` is blocked (only files under the data dir are served).
- Uploads are capped at 5 MB (recordings are tiny JSON).
- The token is a shared secret — treat it like a password; rotate it in Render's Environment
  tab and update each employee's `.env` if it leaks.

## Local test (optional)

```
cd collector
pip install -r requirements.txt
set COLLECTOR_TOKEN=testsecret      # PowerShell: $env:COLLECTOR_TOKEN="testsecret"
uvicorn app:app --port 8900
# open http://127.0.0.1:8900/?token=testsecret
```
