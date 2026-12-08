# honey

SSH/Telnet honeypot that captures attacker sessions and serves them in a live web dashboard with downloadable credential wordlists.

**Stack:** Cowrie → PostgreSQL → Rust (axum) → Nginx (SSL + reCAPTCHA)

It also has a Semantic Web publication that adds a public `/sparql` endpoint backed by Ontop and read-only PostgreSQL access, plus `/data/` resource descriptions served by Rust. The implementation follows `UCO`, `PROV-O` and `R2RML` vocabularies, and the [honeystuff application ontology](https://w3id.org/honeystuff/) for honeypot federation.

Cowrie listens on 2222/2223 (redirected from 22/23 via iptables). Sessions, logins, commands, and downloads go to PostgreSQL. Stats and wordlists are precomputed by background workers and served instantly by the web server.

---

## Prerequisites

- Linux VPS with a public IP and a domain pointed at it
- Python 3 with pip and venv support
- Docker and Docker Compose v2
- Root / sudo access

---

## Setup

These instructions are for a new installation. For an existing deployment, follow the [honeystuff upgrade and rollback guide](semantic/UPGRADE.md); retain its configured identities and credentials.

### 1. Clone

```bash
git clone <repo-url> ~/honey
cd ~/honey
```

### 2. Move your real SSH off port 22

Do this **before** touching iptables or you will lock yourself out.

```bash
echo "Port 22222" | sudo tee -a /etc/ssh/sshd_config
sudo systemctl restart sshd
```

Open a new terminal and confirm login on the new port before continuing.

### 3. Configure .env

For a new installation, generate the two persistent UUIDs that identify the deployment and its SQL source:

```bash
python3 semantic/scripts/identity.py --new
```

Create `.env` and copy the printed UUIDs into its semantic settings:

```bash
cp .env.example .env
nano .env
```

```env
POSTGRES_HOST=127.0.0.1
POSTGRES_PORT=5432
POSTGRES_DB=cowrie
POSTGRES_USER=cowrie
POSTGRES_PASSWORD=strong-password-here

TARGET_HOST=honey.example.com

SEMANTIC_DEPLOYMENT_ID=generated-deployment-uuid
SEMANTIC_SOURCE_NAMESPACE_UUID=generated-source-uuid
SEMANTIC_DB_PASSWORD=strong-reader-password-here

RECAPTCHA_SITE_KEY=
RECAPTCHA_SECRET_KEY=
```

Get reCAPTCHA keys at [google.com/recaptcha/admin](https://www.google.com/recaptcha/admin): add your domain, choose v3, and paste both keys. Leave blank to disable the gate.

### 4. Prepare semantic publication

```bash
python3 -m venv semantic/.venv
semantic/.venv/bin/python -m pip install -r semantic/requirements.txt
semantic/.venv/bin/python semantic/scripts/dependencies.py
semantic/.venv/bin/python semantic/scripts/dependencies.py --offline

cp semantic/ontop.properties.example semantic/ontop.properties
nano semantic/ontop.properties
```

Set `jdbc.password` at `semantic/ontop.properties` to the same value as `SEMANTIC_DB_PASSWORD`. Adjust the JDBC URL if you changed the database connection settings.

The dependency script downloads the published honeystuff 0.1.0 release, UCO, PROV-O and their transitive imports into `semantic/cache/`. Ontop loads this prepared cache read-only; no ontology checkout is required to run the stack. Downloads happen during preparation, while startup and queries use the cache. Keep the complete cache, including its catalog and manifest, available for offline restarts. See the [ontology loading notes](semantic/README.md#dependencies-and-ontology-loading).

### 5. Start the stack

```bash
docker compose up -d --build cowrie
docker compose --profile semantic-admin run --rm semantic-db-init
docker compose up -d --build --wait ontop
docker compose up -d --build
```

| Service | Role |
|---|---|
| `postgres` | Stores all honeypot data |
| `postgres-init` | Applies DB schema (runs once, exits) |
| `cowrie` | SSH/Telnet honeypot on 2222/2223 |
| `stats-gen` | Precomputes dashboard stats every 5 minutes |
| `wordlist-gen` | Generates credential wordlists every 6 hours |
| `web` | Dashboard and RDF resource descriptions on localhost:8373 |
| `nginx` | Routes 80/443 by domain |
| `certbot` | Renews SSL every 12 hours |
| `semantic-db-init` | Provisions the database reader for the SPARQL endpoint |
| `semantic-render` | Renders mapping and metadata templates (runs once, exits) |
| `ontop` | SPARQL endpoint on localhost:8380 |


### 6. Obtain SSL certificate

```bash
TARGET_HOST=honey.example.com CERTBOT_EMAIL=you@example.com ./scripts/init-letsencrypt.sh
docker compose restart nginx
```

### 7. Redirect ports 22 and 23 to Cowrie

```bash
sudo bash scripts/setup-port-redirect.sh
sudo apt-get install -y iptables-persistent
sudo netfilter-persistent save
```

### 8. Verify

Start attempting a login at your honeypot's fake shell:

```bash
ssh root@your-server-ip    # should land in a fake shell
```

After this attempt, query the authentication observations using the published honeystuff vocabulary:

```bash
curl --fail-with-body 'https://honey.example.com/sparql' \
  --data-urlencode 'query@semantic/queries/authentications.rq' \
  -H 'Accept: application/sparql-results+json'
```

For dashboard visualization, open `https://honey.example.com`.

For `/data/` redirects and Turtle/JSON-LD descriptions, see the [resource description examples](semantic/README.md#resource-descriptions). The [isolated semantic tests](semantic/README.md#isolated-tests) verify publication without using production data.

---

## Importing existing Cowrie logs

If you have existing Cowrie JSON logs, import them into the database:

```bash
cargo run --release --bin honey-import -- /path/to/cowrie.json*
```

- Reads DB credentials from the environment, then from `.env` in the current directory
- Each file imports in one transaction
- Re-runs skip known sessions, sensors and clients, but insert auth, input, download and fingerprint rows again
- After import, `stats-gen` and `wordlist-gen` will pick up the new data on their next run

---

## Notes

- The production PostgreSQL, capture, web, proxy and Ontop services use host networking and communicate via `127.0.0.1`. The isolated semantic fixture uses its own internal bridge.
- `.env` and `semantic/ontop.properties` are gitignored. Keep their credentials private.
- Dashboard stats refresh every 5 minutes; wordlists every 6 hours.
- `setup-port-redirect.sh` is idempotent, so you can run it again.
- Back up the semantic UUIDs, `semantic/ontop.properties` and dependency cache.
- `/sparql` is public and bypasses the dashboard reCAPTCHA.
- For semantic configuration, maintenance and tests, see [semantic/README.md](semantic/README.md).
