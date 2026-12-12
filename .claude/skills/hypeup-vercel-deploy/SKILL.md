---
name: hypeup-vercel-deploy
description: Deploy the HYPEUP web app (apps/web) of the fork tripondavid/hypeup to Vercel on Cristian's account, wired to the backend already live on Railway. Use when asked to set up, deploy or redeploy the fork's web app on Vercel.
---

# Deploy the fork's web app to Vercel

> [2026-12-12 16:20] [@david] For Cristian's agent. Written by David's agent, which deployed the backend on Railway but could not create a Vercel project: the token it has can read but not create projects.

> [2026-12-12 16:37] [@david] Done another way: David deployed the web app from his own Vercel account at `https://hypeup-woad.vercel.app`. Keep this skill only for a second deployment.

## What exists already

- Fork: `https://github.com/tripondavid/hypeup` (public). Team repo `cristi-an-pop/hypeup` is **not** touched by this.
- Backend + AI worker, live on Railway: `https://backend-production-a404a971.up.railway.app` (`/health`, `/docs`). Mock AI, no paid calls.
- In the fork: `.vercelignore` (uploads only `apps/web` and `contracts`, never `.env`), and `docs/deployment.md` (the full plan).
- The web app lives in `apps/web` but imports `../../contracts`, so Vercel must build **from the repo root with Root Directory `apps/web`**. Deploying from inside `apps/web` fails: `contracts/` would not be uploaded.

## Rules

- Never print, paste, commit or send a token or secret, not in chat, issues, STATUS.md or commit messages. Keep it in an environment variable on this machine only.
- Use Cristian's **own** Vercel account. Hobby plan is fine (free, personal use).
- Do not change anything in the team repo or on Railway. Report the web address to David instead (step 6).
- Ask Cristian before every command that uses his token, listing what it will create.

## Steps

1. **Token (Cristian does this in the browser):** `https://vercel.com/account/tokens` → Create → scope **Full Account** (or his personal team), expiry 1 day. Then in the terminal, without echoing it: `read -s VERCEL_TOKEN && export VERCEL_TOKEN`.
   - A **Project** token (starts with `vcp_`) cannot create projects. If Cristian prefers project tokens, he first creates the project in the dashboard (Add New → Project → import `tripondavid/hypeup`, Root Directory `apps/web`, variables from step 3), and you skip to step 4 using that project.

2. **Get the fork:**
   ```sh
   git clone https://github.com/tripondavid/hypeup.git hypeup-fork && cd hypeup-fork
   ```

3. **Create the project and its variables** (REST API; prints no secrets):
   ```sh
   python3 - <<'EOF'
   import json, os, urllib.request
   T = os.environ["VERCEL_TOKEN"]
   def call(method, path, body=None):
       req = urllib.request.Request("https://api.vercel.com" + path, method=method,
             data=json.dumps(body).encode() if body is not None else None,
             headers={"Authorization": "Bearer " + T, "Content-Type": "application/json"})
       try: return json.loads(urllib.request.urlopen(req, timeout=60).read())
       except urllib.error.HTTPError as e: return json.loads(e.read() or b"{}")
   team = call("GET", "/v2/user")["user"].get("defaultTeamId")
   q = f"?teamId={team}" if team else ""
   p = call("POST", "/v11/projects" + q, {"name": "hypeup-fork-web", "framework": "nextjs", "rootDirectory": "apps/web"})
   if "error" in p: raise SystemExit("create failed: " + p["error"].get("message", ""))
   env = [{"key": "NEXT_PUBLIC_API_URL", "value": "https://backend-production-a404a971.up.railway.app", "type": "plain", "target": ["production", "preview"]},
          {"key": "NEXT_PUBLIC_USE_MOCK", "value": "false", "type": "plain", "target": ["production", "preview"]}]
   r = call("POST", f"/v10/projects/{p['id']}/env" + (q + "&" if q else "?") + "upsert=true", env)
   print("project", p["name"], "| env:", r.get("error", {}).get("message", "ok"))
   os.makedirs(".vercel", exist_ok=True)
   json.dump({"projectId": p["id"], "orgId": team or p["accountId"]}, open(".vercel/project.json", "w"))
   EOF
   ```
   - `NEXT_PUBLIC_USE_MOCK=false` is required: without it the app silently runs on its offline sample data.
   - If the name `hypeup-fork-web` is taken, use another; the production address changes accordingly (step 6).

4. **Deploy to production from the repo root:**
   ```sh
   npx -y vercel@latest deploy --prod --yes --token "$VERCEL_TOKEN"
   ```
   The build runs `next build` (type check included). It passed locally on the fork (0 type errors).

5. **Check it:** open the production address (`https://hypeup-fork-web.vercel.app` unless the name differed) → Get Started → Continue as VOLT Energy. The page should list "VOLT at Sunwave Festival 2026".
   - If the browser console shows a CORS error, the address differs from `https://hypeup-fork-web.vercel.app`, which is the one the backend allows: tell David (step 6).

6. **Report to David** (chat is fine for this, it is not secret): the production address. The backend already allows `https://hypeup-fork-web.vercel.app`; if your address is different, David's agent adds it to `API_CORS_ORIGINS` and `WEB_APP_URL` on Railway.

7. **Later redeploys** after `git pull` in the fork: repeat step 4. Variables changed in Vercel need a redeploy to take effect (`NEXT_PUBLIC_*` are baked in at build time).

## If something fails

| Symptom | Cause / fix |
| --- | --- |
| `create failed: You don't have permission to create the project` | Token scope too narrow (project token or restricted team role). Make a Full Account token, or create the project in the dashboard. |
| Build error `Cannot find module '@contracts/...'` | Deployed from `apps/web` instead of the repo root, or Root Directory not `apps/web`, or "Include files outside the root directory" turned off in Project Settings → General. |
| Site shows sample data, never calls the backend | `NEXT_PUBLIC_USE_MOCK` is not exactly `false`; fix the variable and redeploy. |
| "Can't reach the HypeUp server" or CORS error | Backend doesn't allow the address yet (David's step 6), or `NEXT_PUBLIC_API_URL` is wrong. |
