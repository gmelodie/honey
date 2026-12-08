# Upgrade an existing endpoint to honeystuff

Run these commands from the honey repository on the deployment host, in the same Bash session. They apply to an existing PostgreSQL–Ontop deployment using the semantic mapping and reader role. For a new installation, use the [root setup guide](../README.md#setup).

The migration replaces the provisional application vocabulary with the published honeystuff 0.1.0 release. Keep `TARGET_HOST`, `SEMANTIC_DEPLOYMENT_ID`, `SEMANTIC_SOURCE_NAMESPACE_UUID`, the database and reader credentials unchanged. Do not run `identity.py --new` or copy `.env.example` over an existing `.env`. Source records, deterministic UUIDs and `/data/` instance IRIs retain their identities. UCO and PROV-O namespaces are unchanged.

PostgreSQL schema and reader grants do not change for this vocabulary migration. Cowrie, dashboard workers, Rust and Nginx need no rebuild or restart. Older installations that have not yet adopted the eight-table mapping must first complete its [reader-role setup](README.md#reader-role-and-startup).

## 1. Preserve the running publication

Before changing the deployed checkout, back up the existing files and the actual artifacts mounted by the running Ontop container. The backup includes credentials, so the commands create it in a private directory outside the repository.

```bash
umask 077
mkdir -p "$HOME/honey-semantic-backups"
upgrade_backup_dir=$(mktemp -d "$HOME/honey-semantic-backups/$(date -u +%Y%m%dT%H%M%SZ).XXXXXX")
git rev-parse HEAD > "$upgrade_backup_dir/code-revision.txt"
cp .env docker-compose.yml semantic/mappings/mapping.ttl semantic/mappings/facts.ttl "$upgrade_backup_dir/"

python3 - "$upgrade_backup_dir" <<'PY'
import json
from pathlib import Path
import subprocess
import sys

backup = Path(sys.argv[1]).resolve()
container = subprocess.check_output(
    ["docker", "compose", "ps", "-q", "ontop"], text=True
).strip()
if not container:
    raise SystemExit("Start from the existing running endpoint before creating its backup")
state = json.loads(subprocess.check_output(["docker", "inspect", container], text=True))[0]
targets = {
    "/opt/ontop/input": "input",
    "/opt/ontop/cache": "cache",
    "/opt/ontop/config/ontop.properties": "ontop.properties",
}
if any(mount["Destination"] == "/opt/ontop/ontology" for mount in state["Mounts"]):
    targets["/opt/ontop/ontology"] = "ontology"
volumes = []
for target, name in targets.items():
    destination = backup / name
    subprocess.run(["docker", "cp", f"{container}:{target}", str(destination)], check=True)
    # Allow the non-root Ontop user to read each mounted snapshot. The enclosing
    # backup directory stays private (0700) on the host.
    destination.chmod(0o755 if destination.is_dir() else 0o644)
    volumes.append({
        "type": "bind", "source": str(destination), "target": target,
        "read_only": True, "bind": {"create_host_path": False},
    })
image = "honey-ontop:rollback-" + backup.name
subprocess.run(["docker", "image", "tag", state["Image"], image], check=True)
(backup / "image-id.txt").write_text(state["Image"] + "\n")
(backup / "rollback.json").write_text(json.dumps({
    "services": {"ontop": {"image": image, "volumes": volumes}}
}, indent=2) + "\n")
print("Publication backup:", backup)
PY
```

Keep that backup and its tagged image until the upgrade is accepted. It contains the old rendered mapping/facts, complete cache/catalog, JDBC configuration, and the old local ontology mount when present. The rollback does not depend on the ontology checkout remaining at the same revision.

## 2. Prepare the reviewed code and published release

Update the checkout to the reviewed `feat/sparql-endpoint` revision. Retain the existing `.env`, `semantic/ontop.properties` and any curated deployment metadata in the templates.

Prepare a fresh cache separately from the one the endpoint currently uses:

```bash
python3 -m venv semantic/.venv
semantic/.venv/bin/python -m pip install -r semantic/requirements.txt
mkdir -p semantic/generated
prepared_cache_dir=$(mktemp -d "$PWD/semantic/generated/honeystuff-cache.XXXXXX")
semantic/.venv/bin/python semantic/scripts/dependencies.py --cache "$prepared_cache_dir"
semantic/.venv/bin/python semantic/scripts/dependencies.py --cache "$prepared_cache_dir" --offline
chmod 755 "$prepared_cache_dir"
docker compose build semantic-render ontop
```

Preparation starts at `https://w3id.org/honeystuff/0.1.0`, follows redirects and imports, and writes `honeystuff.ttl`, the individual imported documents, catalog and manifest. Preserve all files together. The five honeystuff version URLs currently resolve to commit-pinned RDF; the application terms use unversioned namespaces such as `https://w3id.org/honeystuff/evidence/`.

An old dependency cache can lack the new provenance format. A fresh staging directory avoids overwriting it or mixing releases. No sibling ontology repository is needed for the new configuration.

## 3. Switch the publication artifacts

Only the semantic endpoint is stopped. Cowrie continues capturing data and PostgreSQL remains running. Replace `YOUR_PUBLICATION_HOST` below with the existing `TARGET_HOST`, including its port if configured, before running the block. The subshell stops at the first failed command; use the rollback below if it fails.

```bash
(
set -e
docker compose stop ontop
if [ -d semantic/cache ]; then
    mv semantic/cache "$upgrade_backup_dir/replaced-cache"
fi
mv "$prepared_cache_dir" semantic/cache
semantic/.venv/bin/python semantic/scripts/dependencies.py --offline
semantic/.venv/bin/python -m unittest discover -s semantic/tests -p 'test_*.py' -v

# Inspect a rendered copy before replacing the shared runtime files.
mkdir -p semantic/generated/upgrade-runtime
docker compose run --rm --no-deps \
    -v "$PWD/semantic/generated/upgrade-runtime:/generated" semantic-render
semantic/.venv/bin/python semantic/scripts/check_config.py \
    --mapping semantic/generated/upgrade-runtime/mapping.ttl \
    --facts semantic/generated/upgrade-runtime/facts.ttl \
    --target-host YOUR_PUBLICATION_HOST

# Publish the same templates and configured identities, then load the new cache.
docker compose run --rm --no-deps semantic-render
docker compose up -d --no-deps --no-build --pull never \
    --force-recreate --wait --wait-timeout 180 ontop
)
```

The renderer obtains its existing identities from Compose; Python does not implicitly load `.env`. The checker uses the existing `semantic/ontop.properties` by default. Keep `HONEY_SEMANTIC_INTEGRATION` unset when running these offline checks; container integration tests use the separate synthetic fixture.

Ontop now opens `/opt/ontop/cache/honeystuff.ttl` with `/opt/ontop/cache/catalog.xml`. Ontology documents, mapping/facts and JDBC properties are mounted read-only. Downloads occur during preparation; startup and query execution use the prepared files. Recreating the endpoint is necessary after replacing the cache directory so the new bind mount is attached. A container restart alone also does not rerender the mapping/facts.

## 4. Check the public endpoint and update clients

Substitute the existing publication host and deployment UUID below. This query must return both named outcome individuals, even if no authentication rows exist yet:

```bash
curl --fail-with-body 'https://YOUR_PUBLICATION_HOST/sparql' \
    -H 'Accept: application/sparql-results+json' \
    --data-urlencode 'query=PREFIX evidence: <https://w3id.org/honeystuff/evidence/>
SELECT ?outcome WHERE { ?outcome a evidence:AuthenticationOutcome } ORDER BY ?outcome'

curl --fail-with-body -i \
    'https://YOUR_PUBLICATION_HOST/data/deployments/EXISTING_DEPLOYMENT_UUID'
curl --fail-with-body -L -H 'Accept: text/turtle' \
    'https://YOUR_PUBLICATION_HOST/data/deployments/EXISTING_DEPLOYMENT_UUID'
curl --fail-with-body -L -H 'Accept: application/ld+json' \
    'https://YOUR_PUBLICATION_HOST/data/deployments/EXISTING_DEPLOYMENT_UUID'
```

The resource request must return 303 to the same instance IRI plus `/description`. Following it must return RDF describing that original instance. Query the deployment's existing data with [the updated examples](queries/) as well; row counts depend on the live database.

Update saved queries and federation clients to the honeystuff prefixes. Existing queries using the provisional vocabulary require that change; no compatibility aliases are added. This also means both honey and the OpenCanary fork must adopt the same vocabulary before their federation demonstration is resumed. Vocabulary URLs resolve on the ontology website; instance IRIs continue resolving on the existing honey publication host. Internal loopback connections between PostgreSQL, Ontop, Rust and Nginx remain in use.

## Roll back the endpoint

In the same repository and shell, use the saved Compose file and override. If using a new shell, set `upgrade_backup_dir` to the preserved backup directory first.

```bash
docker compose --project-directory "$PWD" --env-file "$upgrade_backup_dir/.env" \
    -f "$upgrade_backup_dir/docker-compose.yml" -f "$upgrade_backup_dir/rollback.json" \
    up -d --no-deps --no-build --pull never --force-recreate --wait \
    --wait-timeout 180 ontop
```

This loads the saved image, command/configuration and matching read-only snapshots of the old mapping/facts, ontology and dependencies. It does not rerender from the updated templates or roll back database contents. Check the old endpoint behavior with its original queries and unchanged instance IRIs. Until retrying the upgrade, retain the saved Compose/override arguments when managing Ontop; the current repository's default configuration describes the new publication.

For the synthetic acceptance procedure and its recorded results, see [isolated tests](README.md#isolated-tests). The expensive container suite need not be repeated for documentation-only changes.
