# 1 · Local Meridian Setup

Stand up the Meridian Ops Console and REST API (`/api/v1`) on your laptop.

**Prerequisites:** Docker Desktop or OrbStack (running), Node 20+, Python 3.11+, `uv`.

---

## Step 1 — Initialize Postgres, Seed Data & Mint Keys (Run Once)

From the repository root:

```bash
cd codebase
make up
```

What this does:
1. Starts `postgres:16` bound to `127.0.0.1:5432`.
2. Loads the deterministic demo seed + `api.sql` (RBAC + idempotency tables).
3. Prints **two scoped API keys** (`type_a` and `type_b`) — **copy them now** (plaintext keys are shown once).

> **Important:** Do **not** re-run `make up` just to restart Postgres later — `make up` drops and reseeds the schema. After a reboot, start the existing database with:
> ```bash
> (cd codebase/platform/db && docker compose up -d)
> ```

---

## Step 2 — Save Local Environment Variables

Create `codebase/labs/build/demo/.env` (gitignored) with your `type_a` key:

```bash
cat > codebase/labs/build/demo/.env <<'EOF'
MERIDIAN_BASE_URL=http://localhost:3100/api/v1
MERIDIAN_API_KEY=mrdn_<paste_your_type_a_key_here>
BEDROCK_REGION=us-east-1
EOF
```

---

## Step 3 — Start the Meridian Ops Console (Keep Terminal Open)

In a dedicated terminal from the repository root:

```bash
cd codebase/platform/web
PORT=3100 npm run dev -- --hostname 127.0.0.1
```

---

## Step 4 — Verify

In a second terminal:

```bash
curl -s http://localhost:3100/api/v1/health
```

- **Expected API response:** `{"status":"ok","service":"meridian-api","db":"up",...}`
- **Portal UI:** Open **http://localhost:3100**, sign in with **`jason.soto@meridianbank.com`** (Type A analyst), and open **`/disputes/29`**.

Next: **[2 · Local Demos 1 & 2](02-Local-Agent-Demos-1-and-2)**
