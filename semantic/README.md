# Honey semantic publication

Ontop translates SPARQL queries into read-only SQL over the existing PostgreSQL database. The R2RML and metadata remain explicit, versioned templates. A small startup renderer replaces their identity markers; it does not construct semantic rules, SQL, ontology definitions, or JDBC settings. Query execution does not call Python, and no capture tables, functions, schemas, or extensions are changed.

Nginx exposes /sparql through Ontop and forwards /data/ to the existing Rust web server. The semantic Rust module returns resource descriptions using Ontop; it does not connect to PostgreSQL or maintain a second RDF store. No production deployment is configured or performed by these files.

For an existing endpoint adopting the published vocabulary, use the [honeystuff upgrade and rollback guide](UPGRADE.md). It preserves deployment/source identities and credentials, stages the release cache, and updates only the publication configuration.

## File responsibilities

| File | Responsibility |
|---|---|
| [mappings/mapping.ttl](mappings/mapping.ttl) | Versioned R2RML template: logical SQL tables, canonical identity names, classes, and predicates. Only identity/publication markers are substituted. |
| mapping-coverage.md | Implemented table/term associations, interpretation limits, and the procedure for updating an existing endpoint. |
| ontop.properties.example | Connection example. Copy to the ignored ontop.properties and fill it manually. |
| [mappings/facts.ttl](mappings/facts.ttl) | Versioned deployment/dataset/software/persona metadata template. Identity values are substituted at startup. |
| semantic-rendered volume | Final mapping.ttl and facts.ttl, mounted read-only by Ontop. |
| cache/honeystuff.ttl | Cached entry point acquired from the published honeystuff 0.1.0 version IRI. |
| cache/catalog.xml | Self-contained offline resolution of honeystuff and all transitive imports. |
| cache/manifest.json | Acquisition provenance and checksums for every document in the import closure. |
| [scripts/dependencies.py](scripts/dependencies.py) | Explicit dependency acquisition/integrity check before deployment or an ontology update. |
| [scripts/identity.py](scripts/identity.py) | Explicit initial identity generation and deterministic marker substitution using existing configuration. |
| [scripts/check_config.py](scripts/check_config.py) | Optional offline consistency checks of rendered files and the manual JDBC properties. |
| ../src/semantic.rs | Resource validation, 303 redirects, RDF description requests and HTTP errors. |
| [scripts/database-role.sql](scripts/database-role.sql) | Explicit administrative provisioning of the reader role. |

The [honeystuff ontology](https://w3id.org/honeystuff/) is the source of class/property definitions and named authentication outcomes. Its four vocabulary namespaces are `https://w3id.org/honeystuff/infrastructure/`, `https://w3id.org/honeystuff/interaction/`, `https://w3id.org/honeystuff/evidence/`, and `https://w3id.org/honeystuff/enrichment/`. The mapping refers to those terms. The facts file contains only installation-specific assertions, including the known software components and presented persona; it does not repeat AuthenticationAccepted or AuthenticationRejected declarations.

Queries must use these published vocabulary IRIs. Deployment/source UUIDs and `/data/` instance IRIs retain their identities; UCO and PROV-O namespaces are unchanged. Dependency preparation acquires the published release without a checkout. Both production Compose and the isolated endpoint fixture open the cached entry point at `/opt/ontop/cache/honeystuff.ttl` and resolve its imports through `/opt/ontop/cache/catalog.xml`.

UCO and PROV-O are loaded through the ontology's versioned imports. The mapping preserves observation information, source records, and session context as distinct resources. Evidential support does not automatically assert a PROV derivation or a UCO action status.

## One-time configuration

Run these commands from the honey directory. Neither the stack nor its semantic tests require a sibling ontology checkout. Prepare the published release cache before running the contract tests.

    python3 -m venv semantic/.venv
    semantic/.venv/bin/python -m pip install -r semantic/requirements.txt
    semantic/.venv/bin/python semantic/scripts/dependencies.py
    semantic/.venv/bin/python semantic/scripts/dependencies.py --offline
    cp semantic/ontop.properties.example semantic/ontop.properties

Generate identities once for a genuinely new installation/source:

    python3 semantic/scripts/identity.py --new

Copy the printed SEMANTIC_DEPLOYMENT_ID and SEMANTIC_SOURCE_NAMESPACE_UUID values into the existing .env. Keep TARGET_HOST configured as the dashboard publication domain. Persist and back up these values; startup must reuse them, including after the generated volume is recreated. The additional hexadecimal namespace and dataset UUID printed by the helper are derived values for inspection, not extra settings to maintain.

Preserve the publication domain too: changing TARGET_HOST changes complete instance IRIs despite unchanged UUIDs. Check it against the running endpoint before rerendering an existing installation; domain changes require an explicit publication migration.

For an existing installation, retain its identities. The helper can print the corresponding namespace encoding and dataset UUID without rotating them:

    python3 semantic/scripts/identity.py --deployment EXISTING_DEPLOYMENT_UUID --namespace EXISTING_SOURCE_NAMESPACE_UUID

The renderer fills these markers in memory without modifying either template:

| Marker | Value |
|---|---|
| __PUBLIC_HOST__ | The dashboard host configured as TARGET_HOST, without a scheme or path. |
| __DEPLOYMENT_UUID__ | Persistent installation UUID. |
| __SOURCE_NAMESPACE_UUID__ | Persistent source lifecycle UUID, with hyphens. |
| __SOURCE_NAMESPACE_HEX__ | The same source UUID's 32 hexadecimal digits, without hyphens. |
| __DATASET_UUID__ | Deterministic UUIDv8 for the logical dataset, derived from the source namespace. |

Infrastructure UUID markers are derived from the persistent deployment UUID rather than the SQL source namespace. They require no additional .env settings:

| Marker | Resource |
|---|---|
| __COWRIE_SOFTWARE_UUID__ | Installed Cowrie component. |
| __POSTGRESQL_SOFTWARE_UUID__ | PostgreSQL component. |
| __ONTOP_SOFTWARE_UUID__ | Ontop component. |
| __PRESENTED_ENVIRONMENT_UUID__ | Presented environment/persona. |

SoftwareFacet descriptors are inline blank nodes in facts.ttl and require no UUID markers.

These identities survive a SQL source lifecycle change within the same deployment. Their canonical names are explicit in identity.py; the script only computes UUIDs and substitutes markers. The RDF statements and literal values remain manually maintained in facts.ttl. Keep component versions aligned with their Dockerfiles/image tags and the persona name aligned with config/cowrie.cfg. PostgreSQL's declared version is its configured major series, not an asserted minor build.


Fill ontop.properties with the real JDBC host/port/database and reader password. It follows Java Properties escaping rules, including escaping literal backslashes. Keep this credential file outside version control.

The same configured identities fill the dashboard host, resource IRIs, namespace literals, SQL namespace bytes, and metadata links consistently. Rendering fails on missing identities, invalid UUIDs/hosts, unknown remaining markers, or an output path that would overwrite a source template. It never generates random identities as a fallback. R2RML column placeholders such as {record_uuid} remain intact for Ontop.

Normal startup writes the two final files to the semantic-rendered volume. For an optional local inspection and consistency check, render a copy using the same Compose environment:

    mkdir -p semantic/generated/runtime
    docker compose run --rm --build -v ./semantic/generated/runtime:/generated semantic-render
    semantic/.venv/bin/python semantic/scripts/check_config.py --target-host YOUR_DASHBOARD_HOST

Alternatively, run identity.py --render with --host, --deployment, and --namespace explicitly; it writes to semantic/generated/runtime by default. The checker's defaults point to that local directory and the manually maintained semantic/ontop.properties. No database connection is needed for the check.

The checker verifies UUID syntax, source namespace agreement, deployment/dataset relationships, publication bases, unfilled markers, and required connection settings. It does not prove global uniqueness or detect the reuse of old source keys for unrelated records.

## Dependencies and ontology loading

Prepare the full import closure explicitly:

    semantic/.venv/bin/python semantic/scripts/dependencies.py

This starts at `https://w3id.org/honeystuff/0.1.0`, follows redirects and the complete `owl:imports` closure, and validates the honeystuff ontology and version identifiers. The release entry point must import all four versioned modules. UCO ontology/version identifiers are checked against their requested 1.5.0 IRIs. Acquisition requests Turtle explicitly and accepts GitHub Raw's `text/plain` Turtle responses; RDF/XML dependencies are also supported. HTML responses and invalid RDF fail preparation.

The utility retains the pinned UCO 1.5.0 and dated PROV-O dependencies, resolves the broken Collections Ontology PURL using its official repository at commit 619e7b02646321174635fd04be658e338bf7d1d7, and follows the remaining transitive imports. Each document's metadata records the ontology/import IRI, requested URL, final redirect destination, response content type, downloaded-byte checksum, and cached Turtle checksum. Preserve the cache and its manifest, especially for unversioned upstream documents. Cached documents are reused without downloading them again.

To verify the existing cache without downloading anything:

    semantic/.venv/bin/python semantic/scripts/dependencies.py --offline

Offline verification makes no HTTP requests and changes no files. It checks every cached document and its ontology/version identifiers, then verifies that the manifest and catalog match the full import closure. Missing files, incompatible metadata and checksum mismatches fail clearly; damaged documents are never silently downloaded again.

The output includes `cache/honeystuff.ttl`, individually cached imports, a self-contained `cache/catalog.xml`, and `cache/manifest.json`. Catalog entries cover ontology and version IRIs and use only paths within the cache, with no chained sibling catalog. The utility does not merge ontologies, remove imports, define instances, write SQL, or generate R2RML. It publishes the manifest and catalog only after the full closure passes validation. A failed acquisition can leave reusable document files; rerun preparation after resolving the failure.

The old `--ontology-dir` option is removed. To prepare a fresh cache independently, use `--cache /path/to/new-cache` and then verify that directory with the same option plus `--offline`. Older caches lacking redirect provenance use an incompatible metadata format; prepare a fresh directory and preserve the old cache for rollback. Do not replace files used by a running Ontop instance. Compose mounts `semantic/cache/` at `/opt/ontop/cache` read-only and refuses to create a missing cache directory. Complete dependency preparation before starting Ontop. It uses the cached entry point and catalog without downloads at startup or during queries.

Run the acquisition tests without internet access using the installed requirements:

    semantic/.venv/bin/python -m unittest discover -s semantic/tests -p test_dependencies.py -v

Ontop mounts the ontology cache, rendered mapping/facts, and properties read-only. It loads configuration at startup. Semantic rule changes are made in the templates; changing the source schema or ontology does not automatically adapt those rules. Dependency acquisition and ontology handling remain separate from identity substitution.

Ontop provides OWL 2 QL inference, not complete OWL 2 DL reasoning. Imported constructs outside its supported profile may be logged as unsupported. Validation using shapes is reserved for a future project iteration; no shape engine or shape tests are included here.

## Reader role and startup

Provision the dedicated database reader explicitly before the first endpoint start:

    docker compose --profile semantic-admin run --rm semantic-db-init

Set SEMANTIC_DB_PASSWORD for this administrative command, and enter the same reader password in ontop.properties. The command grants SELECT explicitly on the eight mapped tables: auth, sessions, clients, input, ttylog, downloads, keyfingerprints and ip_geo_cache. Default transactions are read-only, with a 15-second statement timeout and a 3-second lock timeout. It creates/configures only the dedicated role and grants; it does not migrate capture schema objects. A reused role must not carry unrelated privileges. The script explicitly revokes the previous SELECT grants on sensors and campaign_events.

Existing installations adopting the expanded mapping must rerun this administrative command before rendering the mapping and recreating Ontop. Keep the existing identity settings and reader password.

The role setup is an optional Compose profile. Normal endpoint startup has no dependency on this administrative service. It waits for semantic-render to finish substituting the configured identities before loading the final files.

    docker compose up -d --build ontop
    docker compose up -d --build nginx

PostgreSQL remains on loopback. Ontop listens on 127.0.0.1:8380; Nginx exposes /sparql on the existing dashboard domain, without a reCAPTCHA requirement. Missing manual configuration files fail the bind mounts rather than being created as directories.

After editing templates, explicitly render and recreate the endpoint:

    docker compose run --rm --build --no-deps semantic-render
    docker compose up -d --no-deps --force-recreate --wait ontop

Restarting the Ontop container alone does not rerun marker substitution. Do not change persistent identity settings as part of routine maintenance. JDBC settings remain manual and are never rewritten by identity.py.

## Identity and mapping contract

Every logical source is associated with one registered installation. Check this association before publishing existing data; sensor labels do not establish installation identity.

The installation IRI is:

    https://PUBLIC_HOST/data/deployments/DEPLOYMENT_UUID

Named resources use /datasets/{uuid}, /records/{uuid}, /observations/{uuid}, /sessions/{uuid}, /objects/{uuid}, /artifacts/{uuid}, /hashes/{uuid}, /results/{uuid}, /software/{uuid}, or /environments/{uuid}. UUIDv8 uses SHA-256(namespace UUID bytes + canonical UTF-8 name), retains the first 16 bytes, and sets version 8 and RFC variant bits, following RFC 9562 Appendix B.2.

The calculation is written directly in the SELECT expressions inside mapping.ttl. No SQL helper function is installed. The original source names remain:

| Resource | Name within the source namespace |
|---|---|
| Logical dataset | dataset:logical-current-v1 |
| Authentication record | record-v1:public.auth:id:int4:{id} |
| Authentication observation | observation:authentication-v1:public.auth:id:int4:{id} |
| Session record | record-v1:public.sessions:id:bpchar:{id} |
| Session observation | observation:session-state-v1:public.sessions:id:bpchar:{id} |
| Session context | session-v1:public.sessions:id:bpchar:{id} |

The expanded mapping preserves these original identities. Additional queries expose their exact canonical inputs as *_name columns and scope additional report identities to versioned interpretation rules. See [mapping-coverage.md](mapping-coverage.md) for table coverage, resource paths, and interpretation limits.

Locators use locator-v1:public.auth:id:int4:{id} and locator-v1:public.sessions:id:bpchar:{id}. Integer keys use decimal text. PostgreSQL CHAR-to-text conversion removes type padding; no additional trimming, case folding, or Unicode normalization is applied. A fixed prefix followed by one final key has unambiguous boundaries.

Record and observation identities remain stable when current field values change. Changed mapping interpretations require an explicit new observation-rule version in the SQL. A replaced source or unrelated key reuse requires a new source lifecycle. Preserve identities across ordinary restarts and continuity-preserving restores. This mode retains no historical revisions and provides no cross-request snapshot guarantee.

Authentication observations expose stored usernames, passwords, timestamps, and named outcomes. SQL true maps to AuthenticationAccepted, false to AuthenticationRejected, and NULL yields no outcome triple. Empty strings remain empty. The source's original missing/empty distinctions cannot be reconstructed after producer substitutions. Authentication methods, original event IDs and unrecorded processes are not invented.

Session state observations expose available start/end times, separate records, and a shared session context. Matching keys or credentials across sources do not establish shared sessions or actors. Distinct source records with equal contents retain distinct identities.

Additional session reports expose available source-address context, stored protocol labels, client banners and safely decoded terminal dimensions. Stored protocol labels can contain historical defaults. Fingerprints and captured files/recordings remain separate descriptions, with UCO facets for their known characteristics. Country and ASN cache results use independent identities and cache-write time; PROV-O links their SQL-derived descriptions to their source records without inventing lookup activities or original providers.

Input true identifies command submission under the current producers, not successful execution. False/NULL input rows remain generic event observations without command text or an interpreted outcome. Campaign data is excluded from semantic publication until the analytical vocabulary is stabilized. See the coverage guide for all remaining gaps.

Internal UCO facets are blank nodes. SQL maps use matching `rr:column` maps with `rr:termType rr:BlankNode` on subjects and objects. The canonical `*_facet_name` values include the persistent source namespace; no facet UUID/hash expressions are evaluated. Column maps avoid the template-hashing path that can require pgcrypto when Ontop 5.5.0 combines heterogeneous blank-node results. These labels are local implementation details, not portable identifiers. Keep a complete characteristic traversal inside one source request or SERVICE block. Existing example queries use property paths and continue to return principal resources or values.

The former /facets/{uuid} IRIs are retired from publication. This includes network, address, recording/file, content, URL, autonomous-system and software facets. Reacquire their descriptions through the unchanged parent resource IRI; queries that address an old facet IRI directly must change. Independently cited facets can retain IRIs under the ontology's provisional identity policy, but the current mappings have none. Facet classes and core:hasFacet are retained. UCO 1.5.0's original validation shapes require facet IRIs; no SHACL validation is implemented or executed in this iteration.

The PostgreSQL-specific UUID expressions may be treated as black-box logical tables by Ontop. The explicit metadata-retrieval property allows read-only probes for column types. Optimizer pushdown may be limited; production-scale performance still requires measurement. No new indexes are installed.

## Querying

Run from honey, replacing the host:

    curl --get 'https://YOUR_DASHBOARD_HOST/sparql' --data-urlencode 'query=ASK {}' -H 'Accept: application/sparql-results+json'
    curl 'https://YOUR_DASHBOARD_HOST/sparql' --data-urlencode 'query@semantic/queries/authentications.rq' -H 'Accept: application/sparql-results+json'

The queries directory also includes traceability, accepted sessions, and shared credentials. The cross-deployment query requires a future federator with two independent sources; this endpoint does not create that federation.

infrastructure.rq lists the curated software versions and presented environment; commands.rq lists known command submissions; captured-files.rq shows reported artifacts, storage paths, URLs and valid hashes; geoip.rq joins session addresses to available country/ASN results.

## Resource descriptions

honey-web enables its semantic module when SEMANTIC_DEPLOYMENT_ID is set. TARGET_HOST must match the existing publication domain. SEMANTIC_ONTOP_URL defaults to http://127.0.0.1:8380/sparql; Compose explicitly supplies that local endpoint. The module has its own HTTP client/state and is merged with the dashboard router. It does not require Ontop to be available at dashboard startup.

The four GET routes are:

| Path below /data/ | Response |
|---|---|
| deployments/{deployment} | 303 to the deployment's /description. |
| deployments/{deployment}/description | RDF description of the deployment. |
| deployments/{deployment}/{kind}/{uuid} | 303 to that resource's /description. |
| deployments/{deployment}/{kind}/{uuid}/description | RDF description of that resource. |

Supported kinds are datasets, records, observations, sessions, objects, artifacts, hashes, results, software and environments. The configured deployment and canonical lowercase UUID syntax are checked before querying. Retired facets paths and unsupported kinds return 404. Redirects use the configured HTTPS publication domain, independently of request Host headers or query parameters.

Resource routes redirect after local path validation, without querying Ontop. A well-formed resource path redirects even if the resource is missing or Ontop is unavailable. Only /description executes a fixed ASK query to check for currently available subject triples before requesting a description. Following a resource redirect therefore involves two sequential SPARQL queries: ASK, then CONSTRUCT. Missing descriptions return 404; this is not an ontological assertion of nonexistence. On description routes, backend failures and invalid responses return 502, timeouts return 504, and unsupported formats return 406. GET routes also support HEAD. Responses use Cache-Control: no-store and Vary: Accept.

Descriptions contain the resource's outgoing triples and all outgoing triples of its directly attached blank-node facets, retrieved in the same CONSTRUCT request. Current mappings use direct facets; linked named objects remain references and can be dereferenced separately. Artifact descriptions contain metadata, not captured file bytes. The HTTP layer introduces no vocabulary terms, identity changes or SHACL validation. Existence and description are separate live queries, without a cross-query snapshot guarantee.

Turtle (text/turtle) is the default. JSON-LD (application/ld+json) is selected using Accept, including quality weights, wildcards and explicit exclusions. Ontop serializes both formats; Rust forwards the RDF body. The Ontop image includes a pinned full Temurin 11.0.30 runtime because its reduced upstream runtime omits java.net.http, required by the bundled JSON-LD writer. Ontop remains at version 5.5.0.

```bash
curl -L 'https://YOUR_DASHBOARD_HOST/data/deployments/DEPLOYMENT_UUID' \
  -H 'Accept: text/turtle'
curl -L 'https://YOUR_DASHBOARD_HOST/data/deployments/DEPLOYMENT_UUID/software/SOFTWARE_UUID' \
  -H 'Accept: application/ld+json'
```

For direct local testing, request http://127.0.0.1:8373/data/deployments/DEPLOYMENT_UUID/description. A resource request without /description redirects to the configured public domain; curl -L therefore needs that domain reachable. This does not change the identifiers to localhost.

When updating the Rust description implementation or its serialization runtime, existing installations can rebuild only the affected services:

```bash
docker compose up -d --build --no-deps --wait ontop
docker compose up -d --build --no-deps web
```

The existing Nginx dashboard forwarding already covers /data/. No administrative SQL or capture restart is required for that update. For the vocabulary migration, use the [upgrade guide](UPGRADE.md), which also prepares the ontology cache and rerenders mapping/facts.

## Isolated tests

The isolated fixture checks SQL/SPARQL comparisons, RDF descriptions, error responses, and an offline restart.

Run from the parent project directory:

    honey/semantic/.venv/bin/python honey/semantic/scripts/dependencies.py --offline
    honey/semantic/.venv/bin/python -m unittest discover -s honey/semantic/tests -p 'test_*.py' -v
    honey/semantic/.venv/bin/python honey/semantic/tests/configure.py
    docker compose -f honey/semantic/tests/compose.yml up -d --build --wait --wait-timeout 180
    env HONEY_SEMANTIC_INTEGRATION=1 honey/semantic/.venv/bin/python -m unittest discover -s honey/semantic/tests -p test_endpoint.py -v

On a fresh checkout, install the two development requirements and run dependency preparation without --offline first.

The offline suite verifies the prepared release cache without HTTP requests or a sibling ontology repository. Acquisition tests use synthetic responses and a loopback redirect server. They cover content negotiation, Turtle served as plain text, RDF/XML, recursive imports, incorrect identifiers/versions, missing documents, and cache corruption. Contract checks resolve mapped terms, SQL vocabulary constants, named outcomes, and example-query terms against the cached honeystuff release. `tests/identity-vectors.json` records the synthetic instance identities and resource templates from pre-migration commit `a7be794`; these remain fixed across the vocabulary migration. Missing preparation fails the contract checks with an explicit instruction, rather than skipping them or downloading automatically. Endpoint tests in the same discovery command remain skipped until `HONEY_SEMANTIC_INTEGRATION=1` is set for the running fixture.

The fixture runs the production renderer with fixed synthetic identifiers and the actual versioned templates. It does not construct mapping rules or alter production files. Its JDBC properties are written explicitly in tests/ontop.properties. The real honey-web binary serves descriptions through Nginx. Tests enumerate every local instance IRI appearing as a subject or object, then verify its 303 redirect and valid RDF description. They also check 404/406/405 behavior, HEAD, and equivalent Turtle/JSON-LD graphs including blank-node facets.

The fixture uses an internal Docker bridge with no internet egress or published ports. Host-side tests on Linux discover the private address of the namespace shared by Ontop, Rust and Nginx. HTTPS requests retain the honey.test Host header and use a self-signed certificate; only the synthetic test client disables certificate verification. The runtime check confirms the internal network and read-only mounts, restarts Ontop and then its Rust/Nginx siblings, and compares the complete instance IRI inventory before and after recovery. Docker replaces the shared namespace when Ontop restarts, so its siblings must rejoin it. PostgreSQL, the reader setup and the renderer are left running or completed; no data or mapping reload is performed. Imported outcomes, superclass inference and resource descriptions must still work after restart. Both initial startup and restart therefore use the prepared cache without access to the ontology website. Production network bindings are unchanged.

The Docker CI job runs dependency preparation, offline verification and contract checks, then builds and starts this fixture and runs the integration suite. Its web service reuses the same root image built for the existing binary/script checks, avoiding a second Rust compilation. Failure logs are collected and fixture containers, network and volumes are removed even when a check fails. The separate Rust CI job retains formatting, Clippy and test checks.

On 6 December 2026, validation covered 33 offline tests and 30 integration checks against honeystuff 0.1.0. All 95 local instance IRIs in the synthetic fixture resolved through 303 to valid RDF descriptions; the fixture exposed four authentication observations and 34 observations through superclass inference. The restart check was corrected for Docker's shared namespace lifecycle and rerun on its own. The fixture was removed after verification; no production deployment was changed.

Tests exercise unchanged templates, repeatable rendering, invalid/unfilled inputs, the template SQL against the RFC UUID vector and an independent Python calculation, read-only privileges, null/empty fields, traceability, current-state identity, imported outcome individuals without repeated facts, and superclass inference from the ontology. The fixture uses the production schema with synthetic data for the eight published tables, excluded sensor/campaign rows and an unrelated table that the reader cannot access. Extended checks cover conservative input, typed file hashes, partial recordings/fingerprints, terminal truncation, address/GeoIP joins, curated infrastructure metadata, blank-node facet links and Turtle export, and exclusion of sensor/campaign SQL data, including denied reader access to both tables.

Stop and remove the synthetic fixture when finished:

    docker compose -f honey/semantic/tests/compose.yml down --volumes

Rust HTTP tests use a synthetic Ontop server and preserve the dashboard regression suite:

```bash
cargo fmt --check
cargo test --locked --lib --test web --test semantic
cargo clippy --locked --all-targets -- -D warnings
```

PostgreSQL-specific Rust tests require their separately configured test database; the semantic Compose fixture verifies the actual Ontop/PostgreSQL publication path.
