# Manually verify the honeystuff migration

Run the commands one section at a time, in the same Bash terminal on your Linux machine. Inspect each result before continuing. These checks use `curl`, PostgreSQL and an RDF parser directly, without invoking the repository's unittest suite.

Sections 1–10 use a fresh synthetic database in a separate Compose project. Section 11 checks capture and the dashboard on your deployed honey server. You need Docker Compose access, Python 3 with venv support, and curl. Building the fixture is the expensive part; build/start it once and reuse it throughout this tutorial.

## 1. Prepare your terminal and dependencies

```bash
cd /home/renan/Documents/GitHub/honey
git branch --show-current
docker compose version
docker ps

python3 -m venv semantic/.venv
semantic/.venv/bin/python -m pip install -r semantic/requirements.txt
```

Expected branch: `feat/sparql-endpoint`. `docker ps` must succeed. If it reports socket permission denied, fix Docker access before continuing.

For a fresh checkout without a prepared `semantic/cache/`, acquire the published documents once:

```bash
semantic/.venv/bin/python semantic/dependencies.py
```

With an existing prepared cache, go directly to its read-only verification:

```bash
semantic/.venv/bin/python semantic/dependencies.py --offline
```

Expected: **19 ontology documents verified** for the current release. This includes five honeystuff documents. If an old cache is incompatible, follow the staging procedure in [UPGRADE.md](UPGRADE.md#2-prepare-the-reviewed-code-and-published-release) before replacing it; a deployed endpoint may be using that directory.

You can also inspect the published entry point independently:

```bash
curl --fail-with-body --location \
    --header 'Accept: text/turtle' \
    'https://w3id.org/honeystuff/0.1.0'
```

Expected: Turtle declaring `https://w3id.org/honeystuff/`, version `0.1.0`, and four versioned imports. No localhost URL should be needed to fetch it.

## 2. Start one fresh, isolated fixture

Create a unique project name so this run has its own database, network and volumes:

```bash
manual_project="honey-manual-$(date +%s)"
manual_results_dir="$PWD/semantic/generated/$manual_project"
mkdir -p "$manual_results_dir"

fixture_compose() {
    docker compose --env-file /dev/null --project-name "$manual_project" \
        -f semantic/tests/compose.yml "$@"
}

fixture_compose up -d --build --wait --wait-timeout 180
fixture_compose ps -a
```

Expected: `db` and `ontop` are healthy; `web` and `nginx` are running; `render` and `role` exited with code **0**. Their successful exit is normal. This stack uses synthetic fixture credentials and data, and does not start Cowrie or dashboard workers.

If startup fails, inspect the actual errors:

```bash
fixture_compose logs --tail 80 db role render ontop web nginx
```

## 3. Discover the endpoint and ask a basic question

The fixture has an internal bridge with no internet egress or published host port. Get its private address directly from Docker:

```bash
fixture_container=$(fixture_compose ps -q ontop)
fixture_ip=$(docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$fixture_container")
fixture_origin="https://$fixture_ip"
fixture_base='https://honey.test/data/deployments/5dc6ee46-12a8-421c-b901-1ae2d69aca1f'
printf 'Fixture address: %s\n' "$fixture_origin"

fixture_curl() {
    curl --noproxy '*' --insecure --silent --show-error --max-time 30 \
        --header 'Host: honey.test' "$@"
}

fixture_query() {
    fixture_curl --fail-with-body \
        --header 'Accept: application/sparql-results+json' \
        --data-urlencode "query=$1" "$fixture_origin/sparql"
}

fixture_query 'ASK {}' | python3 -m json.tool
```

Expected: **`"boolean": true`**. The self-signed certificate and fake `honey.test` host are specific to this fixture; `--insecure` belongs only in these local fixture commands. The helper preserves the Host header while connecting to the private IP.

## 4. Compare SQL data with SPARQL results

Count the fixture authentication rows directly in PostgreSQL:

```bash
fixture_compose exec -T db psql -U fixture_admin -d semantic_test \
    -c 'SELECT count(*) AS authentication_rows FROM public.auth;'
```

Expected: **4**. Now ask the public query path for the corresponding observations:

```bash
fixture_query 'PREFIX evidence: <https://w3id.org/honeystuff/evidence/>
SELECT (COUNT(?o) AS ?count) WHERE {
    ?o a evidence:AuthenticationObservation
}' | python3 -m json.tool
```

Expected: the `count` binding has value **`"4"`**. Inspect the actual mapped rows:

```bash
fixture_curl --fail-with-body \
    --header 'Accept: application/sparql-results+json' \
    --data-urlencode 'query@semantic/queries/authentications.rq' \
    "$fixture_origin/sparql" | python3 -m json.tool
```

Expected: four result rows with these credential/outcome values. Result order can differ.

| Username | Password | Outcome |
|---|---|---|
| `root` | `wrong` | `…/evidence/AuthenticationRejected` |
| `root` | `synthetic-password` | `…/evidence/AuthenticationAccepted` |
| Unbound | Empty string | Unbound |
| `reader` | Unbound | `…/evidence/AuthenticationRejected` |

An unbound value is an absent JSON binding; an empty string is a binding whose `value` is `""`.

## 5. Verify ontology loading and inference

Ask for individuals defined by the ontology itself:

```bash
fixture_query 'PREFIX evidence: <https://w3id.org/honeystuff/evidence/>
SELECT ?outcome WHERE {
    ?outcome a evidence:AuthenticationOutcome
} ORDER BY ?outcome' | python3 -m json.tool
```

Expected: exactly **AuthenticationAccepted** and **AuthenticationRejected**, under the new honeystuff namespace.

Ask for their observations through the shared superclass:

```bash
fixture_query 'PREFIX evidence: <https://w3id.org/honeystuff/evidence/>
SELECT (COUNT(?o) AS ?count) WHERE {
    ?o a evidence:Observation
}' | python3 -m json.tool
```

Expected: **34**. This checks that imported superclass relationships are available, in addition to direct mapping assertions.

Finally, look for the retired vocabulary anywhere in published triples:

```bash
fixture_query 'ASK {
    ?s ?p ?o .
    FILTER(
        STRSTARTS(STR(?s), "https://example.org/honeypot") ||
        STRSTARTS(STR(?p), "https://example.org/honeypot") ||
        (isIRI(?o) && STRSTARTS(STR(?o), "https://example.org/honeypot"))
    )
}' | python3 -m json.tool
```

Expected: **`"boolean": false`**. This check targets the retired vocabulary specifically; example data addresses and fixture domains remain valid.

## 6. Inspect a redirect and both description formats

Find the Cowrie software resource through SPARQL, then save its identifier:

```bash
fixture_query 'PREFIX core: <https://ontology.unifiedcyberontology.org/uco/core/>
SELECT ?software WHERE { ?software core:name "Cowrie" }' \
    > "$manual_results_dir/software.json"
python3 -m json.tool "$manual_results_dir/software.json"

fixture_resource=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["results"]["bindings"][0]["software"]["value"])' \
    "$manual_results_dir/software.json")
fixture_path=${fixture_resource#https://honey.test}

fixture_curl --dump-header - --output /dev/null \
    "$fixture_origin$fixture_path"
```

Expected: **303** and `Location: <the same resource IRI>/description`. Its identity must still start with `https://honey.test/data/`, rather than the bridge IP or the ontology vocabulary URL.

The fake domain is not public DNS. Request the redirected path through the fixture connection explicitly:

```bash
fixture_curl --fail-with-body --header 'Accept: text/turtle' \
    --dump-header "$manual_results_dir/turtle.headers" \
    --output "$manual_results_dir/resource.ttl" \
    "$fixture_origin$fixture_path/description"

fixture_curl --fail-with-body --header 'Accept: application/ld+json' \
    --dump-header "$manual_results_dir/jsonld.headers" \
    --output "$manual_results_dir/resource.jsonld" \
    "$fixture_origin$fixture_path/description"

cat "$manual_results_dir/turtle.headers"
cat "$manual_results_dir/resource.ttl"
cat "$manual_results_dir/jsonld.headers"
python3 -m json.tool "$manual_results_dir/resource.jsonld"
```

Expected: **200** for both, with `text/turtle` and `application/ld+json` respectively. Both bodies must identify the original software resource and describe its blank-node SoftwareFacet.

Parse and compare the two saved files independently:

```bash
semantic/.venv/bin/python - "$fixture_resource" "$manual_results_dir" <<'PY'
from pathlib import Path
import sys
from rdflib import BNode, Graph, Namespace, URIRef
from rdflib.compare import isomorphic

iri = URIRef(sys.argv[1])
folder = Path(sys.argv[2])
core = Namespace("https://ontology.unifiedcyberontology.org/uco/core/")
graphs = [Graph().parse(folder / "resource.ttl", format="turtle"),
          Graph().parse(folder / "resource.jsonld", format="json-ld")]
for graph in graphs:
    assert list(graph.triples((iri, None, None))), "Original resource identity missing"
    facets = list(graph.objects(iri, core.hasFacet))
    assert facets and all(isinstance(facet, BNode) for facet in facets), "Blank-node facets missing"
    assert all(list(graph.triples((facet, None, None))) for facet in facets), "Facet descriptions missing"
    print("Triples:", len(graph), "described facets:", len(facets))
assert isomorphic(*graphs), "The two formats describe different RDF graphs"
print("Same resource identity, described facets, and equivalent RDF in both formats.")
PY
```

## 7. Check error responses

```bash
fixture_curl --output /dev/null --write-out 'Unsupported format: %{http_code}\n' \
    --header 'Accept: application/json' \
    "$fixture_origin$fixture_path/description"

fixture_curl --output /dev/null --write-out 'Missing resource: %{http_code}\n' \
    "$fixture_origin${fixture_base#https://honey.test}/objects/00000000-0000-8000-8000-000000000000"

fixture_curl --output /dev/null --write-out 'Invalid UUID: %{http_code}\n' \
    "$fixture_origin${fixture_base#https://honey.test}/objects/not-a-uuid"
```

Expected, in order: **406, 404, 404**.

## 8. Check every published local IRI (optional, more thorough)

Enumerate subjects **and objects**, independently of the test runner:

```bash
fixture_query "SELECT DISTINCT ?resource WHERE {
    { ?resource ?p ?o } UNION { ?s ?p ?resource }
    FILTER(isIRI(?resource) &&
        (STR(?resource) = \"$fixture_base\" || STRSTARTS(STR(?resource), \"$fixture_base/\")))
} ORDER BY ?resource" > "$manual_results_dir/resources.json"

python3 -c 'import json,sys; print("\n".join(row["resource"]["value"] for row in json.load(open(sys.argv[1]))["results"]["bindings"]))' \
    "$manual_results_dir/resources.json" > "$manual_results_dir/resources.txt"
wc -l "$manual_results_dir/resources.txt"
```

Expected: **95** resources for the current fixture. To inspect each response:

```bash
resource_number=0
while IFS= read -r iri; do
    resource_number=$((resource_number + 1))
    resource_path=${iri#https://honey.test}
    redirect_code=$(fixture_curl --output /dev/null --write-out '%{http_code}' \
        "$fixture_origin$resource_path")
    printf '%s %s\n' "$redirect_code" "$iri"
    [ "$redirect_code" = 303 ] || break
    rdf_file="$manual_results_dir/description-$resource_number.ttl"
    fixture_curl --fail-with-body --header 'Accept: text/turtle' \
        --output "$rdf_file" "$fixture_origin$resource_path/description" || break
    semantic/.venv/bin/python - "$iri" "$rdf_file" <<'PY' || break
import sys
from rdflib import Graph, URIRef
graph = Graph().parse(sys.argv[2], format="turtle")
assert list(graph.triples((URIRef(sys.argv[1]), None, None))), "Resource subject missing"
print("  Valid RDF; triples:", len(graph))
PY
done < "$manual_results_dir/resources.txt"
printf 'Resources visited: %s\n' "$resource_number"
```

Expected: **95** visits, every redirect **303**, and every description parses and contains its original resource as a subject. An error or early exit needs investigation.

## 9. Restart from the cache with no internet egress

Confirm the network and cache mount first:

```bash
fixture_network=$(docker inspect --format '{{range .NetworkSettings.Networks}}{{.NetworkID}}{{end}}' "$fixture_container")
docker network inspect --format 'Internal network: {{.Internal}}' "$fixture_network"
docker inspect --format '{{range .Mounts}}{{println .Destination "writable:" .RW}}{{end}}' "$fixture_container"
```

Expected: **Internal network: true**. `/opt/ontop/cache`, `/opt/ontop/input` and `/opt/ontop/config/ontop.properties` must each show **writable: false**.

Restart Ontop, followed by the services sharing its network namespace:

```bash
fixture_compose restart ontop
fixture_compose restart web nginx
fixture_compose ps

fixture_ip=$(docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$fixture_container")
fixture_origin="https://$fixture_ip"
fixture_query 'ASK {}' | python3 -m json.tool
```

Ontop can take around 20 seconds to recover. If it is still starting, rerun the final query after `ps` shows it healthy. Expected: **true**. Rerun the two count queries from sections 4 and 5: they must still return **4** and **34**. The software description in section 6 must still return **200**. Do not rerun acquisition, the renderer, role initialization or imports for this restart.

Docker replaces Ontop's network namespace when its container restarts, which is why the fixture's Rust/Nginx siblings restart after it. Production uses host networking and does not share this fixture-specific lifecycle.

## 10. Remove only your manual fixture

```bash
printf 'Removing project: %s\n' "$manual_project"
fixture_compose down --volumes --remove-orphans
fixture_compose ps -a
```

Expected: no containers remain for this project. The uniquely named fixture's volumes are removed; saved response files remain in `semantic/generated/` for your inspection.

## 11. Check the real deployment's existing features

Run this section on the deployment host after installing the upgrade using [UPGRADE.md](UPGRADE.md). Production counts vary; the fixture's 4/34/95 values do not apply here.

```bash
cd /path/to/your/deployed/honey
public_origin='https://YOUR_EXISTING_PUBLICATION_HOST'

docker compose ps -a
docker compose logs --tail 40 cowrie web ontop stats-gen wordlist-gen nginx
curl --fail-with-body --head "$public_origin/"
curl --fail-with-body --head "$public_origin/static/css/style.css"
curl --fail-with-body "$public_origin/sparql" \
    --header 'Accept: application/sparql-results+json' \
    --data-urlencode 'query=ASK {}'
```

Expected: the usual capture, database, web, worker and proxy services are running, the homepage/CSS return **200**, and SPARQL returns **true**. Completed one-shot initialization services can show exit code 0. Open the dashboard in your browser and check its charts and wordlist downloads through the normal reCAPTCHA flow. Direct protected API requests can legitimately return 403 without a valid token. Dashboard stats refresh every five minutes; wordlists are generated every six hours.

To verify capture, make one identifiable test login against your **Cowrie SSH port**, from another terminal:

```bash
ssh -p 2222 -o PreferredAuthentications=password -o PubkeyAuthentication=no \
    manual_honeystuff_check@YOUR_HONEYPOT_IP
```

Enter a made-up test password, then exit any fake shell. Use your configured Cowrie port if it differs from 2222. Either an accepted or rejected password attempt should create an authentication record. On the deployment host, inspect the corresponding source rows:

```bash
docker compose exec -T postgres sh -c \
    'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
SELECT id, username, success, "timestamp"
FROM public.auth
WHERE username = 'manual_honeystuff_check'
ORDER BY id DESC
LIMIT 5;
SQL

curl --fail-with-body "$public_origin/sparql" \
    --header 'Accept: application/sparql-results+json' \
    --data-urlencode 'query=PREFIX evidence: <https://w3id.org/honeystuff/evidence/>
SELECT ?observation ?time ?outcome WHERE {
    ?observation a evidence:AuthenticationObservation ;
        evidence:presentedUsername "manual_honeystuff_check" .
    OPTIONAL { ?observation evidence:observedAtTime ?time }
    OPTIONAL { ?observation evidence:authenticationOutcome ?outcome }
} ORDER BY DESC(?time) LIMIT 5' | python3 -m json.tool
```

Expected: your new login appears in SQL and SPARQL, with the same time and an appropriate honeystuff outcome. Capture/import timing can introduce a short delay. Copy an observation IRI from that response and verify it directly:

```bash
observation_iri='PASTE_THE_OBSERVATION_IRI_HERE'
curl --fail-with-body --dump-header - --output /dev/null "$observation_iri"
curl --fail-with-body --location --header 'Accept: text/turtle' "$observation_iri"
curl --fail-with-body --location --header 'Accept: application/ld+json' "$observation_iri"
```

Expected: **303**, then valid descriptions in both formats. These real-domain requests follow the actual public redirect and use normal certificate verification.

If something fails, save the command, response/status and relevant service logs. A SQL row with no SPARQL observation points to publication/mapping; no SQL row points to capture/import; working SPARQL with a failing `/data/` description points to Rust/proxy routing. These distinctions help locate the failure before deciding whether to roll back.
