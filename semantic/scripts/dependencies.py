"""Fetch/cache ontology imports and write their XML catalog; run before deployment, never at startup."""

import argparse
import hashlib
import json
from pathlib import Path
import tempfile
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

from rdflib import Graph, RDF, URIRef
from rdflib.namespace import OWL


HONEYSTUFF = "https://w3id.org/honeystuff/"
VERSION = "0.1.0"
ONTOLOGY_IRI = HONEYSTUFF + VERSION
MODULES = ("infrastructure", "interaction", "evidence", "enrichment")
RELEASE = {ONTOLOGY_IRI: HONEYSTUFF}
RELEASE.update({f"{HONEYSTUFF}{module}/{VERSION}": HONEYSTUFF + module for module in MODULES})
CATALOG = "urn:oasis:names:tc:entity:xmlns:xml:catalog"
CACHE_FORMAT = 1


def upstream_url(iri):
    if iri.startswith(HONEYSTUFF) and iri not in RELEASE:
        raise ValueError(f"Expected a honeystuff {VERSION} version IRI: {iri}")
    prefix = "https://ontology.unifiedcyberontology.org/"
    if iri.startswith(prefix):
        path, version = iri[len(prefix):].rsplit("/", 1)
        if version != "1.5.0":
            raise ValueError(f"Unexpected UCO dependency version: {iri}")
        module = path.rsplit("/", 1)[-1]
        return f"https://raw.githubusercontent.com/ucoProject/UCO/1.5.0/ontology/{path}/{module}.ttl"
    if iri == "http://www.w3.org/ns/prov-o-20130430":
        return "https://www.w3.org/ns/prov-o-20130430.ttl"
    if iri == "http://purl.org/co":
        return "https://raw.githubusercontent.com/collections-ontology/collections-ontology/619e7b02646321174635fd04be658e338bf7d1d7/collections.owl"
    return iri.replace("http://", "https://", 1)


def validate_document(iri, graph):
    if not graph:
        raise ValueError(f"Empty RDF document: {iri}")
    if iri.startswith(HONEYSTUFF):
        if iri not in RELEASE:
            raise ValueError(f"Expected a honeystuff {VERSION} version IRI: {iri}")
        subject = URIRef(RELEASE[iri])
        if set(graph.subjects(RDF.type, OWL.Ontology)) != {subject}:
            raise ValueError(f"Unexpected ontology identifier: {iri}")
        if set(graph.objects(subject, OWL.versionIRI)) != {URIRef(iri)}:
            raise ValueError(f"Unexpected ontology version: {iri}")
        if {str(value) for value in graph.objects(subject, OWL.versionInfo)} != {VERSION}:
            raise ValueError(f"Unexpected ontology versionInfo: {iri}")
        local_imports = {str(value) for value in graph.objects(None, OWL.imports)
                         if str(value).startswith(HONEYSTUFF)}
        if local_imports - RELEASE.keys():
            raise ValueError(f"Unpinned honeystuff imports in {iri}: {sorted(local_imports - RELEASE.keys())}")
        if iri == ONTOLOGY_IRI and local_imports != RELEASE.keys() - {ONTOLOGY_IRI}:
            raise ValueError(f"Missing honeystuff module imports: {iri}")
    elif iri.startswith("https://ontology.unifiedcyberontology.org/"):
        subject = URIRef(iri.rsplit("/", 1)[0])
        if (subject, RDF.type, OWL.Ontology) not in graph or set(graph.objects(subject, OWL.versionIRI)) != {URIRef(iri)}:
            raise ValueError(f"Unexpected UCO ontology/version identifier: {iri}")
    for value in graph.objects(None, OWL.imports):
        if not isinstance(value, URIRef):
            raise ValueError(f"Invalid ontology import in {iri}: {value}")


def parse_document(data, iri, fmt):
    try:
        graph = Graph().parse(data=data, format=fmt, publicID=iri)
    except Exception as exc:
        raise ValueError(f"Invalid RDF document for {iri}: {exc}") from exc
    validate_document(iri, graph)
    return graph


def atomic_write(path, data):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        temporary.chmod(0o644)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def json_bytes(value):
    return (json.dumps(value, indent=2) + "\n").encode()


def cache_import(iri, cache, offline):
    key = hashlib.sha256(iri.encode()).hexdigest()
    filename = "honeystuff.ttl" if iri == ONTOLOGY_IRI else f"{key}.ttl"
    path, lock = cache / filename, cache / f"{key}.json"
    url = upstream_url(iri)
    if not path.exists():
        if offline:
            raise ValueError(f"Missing offline dependency: {iri}")
        if lock.exists():
            raise ValueError(f"Dependency cache file is missing: {iri}; use a fresh --cache directory")
        print(f"Fetching {iri}", flush=True)
        request = Request(url, headers={
            "Accept": "text/turtle, application/rdf+xml;q=0.9",
            "User-Agent": "Honey-Ontop/1.0",
        })
        with urlopen(request, timeout=45) as response:
            data = response.read()
            content_type = response.headers.get("Content-Type", "")
            resolved_url = response.geturl()
        if "text/html" in content_type.lower():
            raise ValueError(f"Expected RDF but received HTML: {iri}")
        fmt = "xml" if "xml" in content_type or data.lstrip().startswith(b"<?xml") else "turtle"
        graph = parse_document(data, iri, fmt)
        document = graph.serialize(format="turtle", encoding="utf-8")
        metadata = {
            "format_version": CACHE_FORMAT, "iri": iri, "url": url,
            "resolved_url": resolved_url, "content_type": content_type,
            "file": filename, "download_sha256": hashlib.sha256(data).hexdigest(),
            "sha256": hashlib.sha256(document).hexdigest(),
        }
        atomic_write(path, document)
        atomic_write(lock, json_bytes(metadata))
    try:
        metadata = json.loads(lock.read_text())
    except (OSError, ValueError) as exc:
        raise ValueError(f"Missing or invalid cache metadata: {iri}; use a fresh --cache directory") from exc
    required = {"format_version", "iri", "url", "resolved_url", "content_type", "file", "download_sha256", "sha256"}
    if not isinstance(metadata, dict) or not required <= metadata.keys() or metadata["format_version"] != CACHE_FORMAT:
        raise ValueError(f"Incompatible cache metadata: {iri}; use a fresh --cache directory")
    if (metadata["iri"] != iri or metadata["url"] != url or metadata["file"] != filename
            or metadata["sha256"] != hashlib.sha256(path.read_bytes()).hexdigest()):
        raise ValueError(f"Dependency cache integrity failure: {iri}")
    return parse_document(path.read_bytes(), iri, "turtle"), filename, metadata


def prepare_dependencies(cache, offline=False):
    cache = Path(cache)
    if not offline:
        cache.mkdir(parents=True, exist_ok=True)
    visited, aliases, manifest = set(), {}, []
    pending = [ONTOLOGY_IRI]
    while pending:
        iri = pending.pop()
        if iri in visited:
            continue
        visited.add(iri)
        graph, filename, metadata = cache_import(iri, cache, offline)
        manifest.append(metadata)
        document_aliases = {iri}
        for subject in graph.subjects(RDF.type, OWL.Ontology):
            document_aliases.add(str(subject))
            document_aliases.update(str(value) for value in graph.objects(subject, OWL.versionIRI))
        for alias in document_aliases:
            if alias in aliases and aliases[alias] != filename:
                raise ValueError(f"Conflicting ontology catalog alias: {alias}")
            aliases[alias] = filename
        pending.extend(sorted(str(value) for value in graph.objects(None, OWL.imports)))

    # All paths are relative to this cache; no sibling checkout/catalog is needed.
    # Original documents and owl:imports remain intact; no merged ontology is produced.
    ET.register_namespace("", CATALOG)
    root = ET.Element(f"{{{CATALOG}}}catalog", {"prefer": "public"})
    for iri, filename in sorted(aliases.items()):
        ET.SubElement(root, f"{{{CATALOG}}}uri", {"name": iri, "uri": filename})
    ET.indent(root)
    artifacts = {
        "manifest.json": json_bytes(sorted(manifest, key=lambda item: item["iri"])),
        "catalog.xml": ET.tostring(root, encoding="utf-8", xml_declaration=True),
    }
    # Publish only after the full closure passes. Offline verification never repairs files.
    for filename, document in artifacts.items():
        path = cache / filename
        if offline:
            if not path.exists() or path.read_bytes() != document:
                raise ValueError(f"Missing or inconsistent offline artifact: {path}")
        else:
            atomic_write(path, document)
    print(f"Verified {len(manifest)} ontology documents; entry point: {cache / 'honeystuff.ttl'}; catalog: {cache / 'catalog.xml'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(__file__).resolve().parents[1] / "cache")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    try:
        prepare_dependencies(args.cache, args.offline)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Dependency preparation failed: {exc}\n")
