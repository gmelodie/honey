"""Exercise published ontology acquisition and offline verification without the web."""

from contextlib import contextmanager, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from rdflib import Graph
from rdflib.namespace import OWL

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dependencies as deps


EXTERNAL = "https://dependency.test/vocabulary/1"


def document(subject, version, imports=()):
    result = f'''@prefix owl: <http://www.w3.org/2002/07/owl#> .
<{subject}> a owl:Ontology ; owl:versionIRI <{version}> ; owl:versionInfo "0.1.0" .
'''
    return (result + "".join(f"<{subject}> owl:imports <{iri}> .\n" for iri in imports)).encode()


def release_documents():
    result = {}
    for iri, subject in deps.RELEASE.items():
        imports = sorted(deps.RELEASE.keys() - {deps.ONTOLOGY_IRI}) if iri == deps.ONTOLOGY_IRI else [EXTERNAL]
        result[iri] = document(subject, iri, imports)
    # A shared transitive dependency and a cycle exercise traversal/deduplication.
    result[EXTERNAL] = document("https://dependency.test/vocabulary", EXTERNAL, [deps.ONTOLOGY_IRI])
    return result


class Response(io.BytesIO):
    def __init__(self, data, url, content_type="text/plain; charset=utf-8"):
        super().__init__(data)
        self.headers = {"Content-Type": content_type}
        self.url = url

    def geturl(self):
        return self.url


@contextmanager
def acquisition(documents=None):
    documents = documents if documents is not None else release_documents()

    def fetch(request, timeout):
        return Response(documents[request.full_url], "https://raw.test/pinned/" + request.full_url.rsplit("/", 2)[-2])

    with patch.object(deps, "urlopen", side_effect=fetch) as calls, redirect_stdout(io.StringIO()):
        yield calls


class Dependencies(unittest.TestCase):
    def test_full_closure_catalog_provenance_and_offline_verification(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            with acquisition() as calls:
                deps.prepare_dependencies(cache)
                self.assertEqual(calls.call_count, 6)
                self.assertTrue(all("text/turtle" in call.args[0].get_header("Accept") for call in calls.call_args_list))
            root = ET.parse(cache / "catalog.xml").getroot()
            self.assertEqual(list(root.findall(f"{{{deps.CATALOG}}}nextCatalog")), [])
            aliases = {element.attrib["name"]: element.attrib["uri"] for element in root}
            self.assertEqual(aliases[deps.HONEYSTUFF], "honeystuff.ttl")
            self.assertEqual(aliases[deps.ONTOLOGY_IRI], "honeystuff.ttl")
            for iri, subject in deps.RELEASE.items():
                self.assertEqual(aliases[iri], aliases[subject])
                graph = Graph().parse(cache / aliases[iri], format="turtle")
                for imported in graph.objects(None, OWL.imports):
                    self.assertIn(str(imported), aliases)
            manifest = json.loads((cache / "manifest.json").read_text())
            self.assertEqual(len(manifest), 6)
            for item in manifest:
                self.assertEqual(item["url"], item["iri"])
                self.assertTrue(item["resolved_url"].startswith("https://raw.test/pinned/"))
                self.assertEqual(item["sha256"], hashlib.sha256((cache / item["file"]).read_bytes()).hexdigest())
                self.assertEqual(item["download_sha256"], hashlib.sha256(release_documents()[item["iri"]]).hexdigest())
            original = {path.name: path.read_bytes() for path in cache.iterdir()}
            with patch.object(deps, "urlopen", side_effect=AssertionError("Offline network request")), redirect_stdout(io.StringIO()):
                deps.prepare_dependencies(cache, offline=True)
            self.assertEqual(original, {path.name: path.read_bytes() for path in cache.iterdir()})

    def test_http_redirect_and_turtle_served_as_plain_text(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.path, self.headers.get("Accept")))
                if self.path == "/release":
                    self.send_response(303)
                    self.send_header("Location", "/document")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.end_headers()
                    self.wfile.write(release_documents()[deps.ONTOLOGY_IRI])

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/release"
            with tempfile.TemporaryDirectory() as directory, patch.object(deps, "upstream_url", return_value=url), redirect_stdout(io.StringIO()):
                _, filename, metadata = deps.cache_import(deps.ONTOLOGY_IRI, Path(directory), False)
                self.assertEqual(filename, "honeystuff.ttl")
                self.assertEqual(metadata["resolved_url"], url.replace("/release", "/document"))
                self.assertEqual([entry[0] for entry in requests], ["/release", "/document"])
                self.assertTrue(all("text/turtle" in entry[1] for entry in requests))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_wrong_ontology_or_version_is_not_cached(self):
        valid = release_documents()[deps.ONTOLOGY_IRI]
        for data in [
            valid.replace(f"<{deps.HONEYSTUFF}>".encode(), b"<https://wrong.test/>"),
            valid.replace(f"<{deps.ONTOLOGY_IRI}>".encode(), b"<https://w3id.org/honeystuff/9.0.0>"),
            valid.replace(b'"0.1.0"', b'"9.0.0"'),
            b"",
        ]:
            with self.subTest(data=data), tempfile.TemporaryDirectory() as directory:
                cache = Path(directory)
                with acquisition({deps.ONTOLOGY_IRI: data}), self.assertRaises(ValueError):
                    deps.prepare_dependencies(cache)
                self.assertEqual(list(cache.iterdir()), [])

    def test_unpinned_import_is_rejected(self):
        documents = release_documents()
        documents[deps.ONTOLOGY_IRI] = documents[deps.ONTOLOGY_IRI].replace(
            (deps.HONEYSTUFF + "evidence/0.1.0").encode(), (deps.HONEYSTUFF + "evidence").encode())
        with tempfile.TemporaryDirectory() as directory, acquisition(documents):
            with self.assertRaisesRegex(ValueError, "Unpinned honeystuff imports"):
                deps.prepare_dependencies(directory)

    def test_missing_module_import_is_rejected(self):
        documents = release_documents()
        documents[deps.ONTOLOGY_IRI] = document(deps.HONEYSTUFF, deps.ONTOLOGY_IRI)
        with tempfile.TemporaryDirectory() as directory, acquisition(documents):
            with self.assertRaisesRegex(ValueError, "Missing honeystuff module imports"):
                deps.prepare_dependencies(directory)

    def test_html_and_invalid_rdf_are_rejected(self):
        for data, content_type in [(b"<html>documentation</html>", "text/html"), (b"broken", "text/plain")]:
            with self.subTest(content_type=content_type), tempfile.TemporaryDirectory() as directory:
                with patch.object(deps, "urlopen", return_value=Response(data, "https://raw.test/", content_type)), redirect_stdout(io.StringIO()):
                    with self.assertRaisesRegex(ValueError, "received HTML|Invalid RDF"):
                        deps.prepare_dependencies(directory)
                self.assertEqual(list(Path(directory).iterdir()), [])

    def test_missing_import_does_not_replace_previous_catalog_or_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            for name in ["catalog.xml", "manifest.json"]:
                (cache / name).write_bytes(b"previous artifacts")
            def fetch(request, timeout):
                if request.full_url == deps.ONTOLOGY_IRI:
                    return Response(release_documents()[deps.ONTOLOGY_IRI], "https://raw.test/root")
                raise OSError("Unavailable import")
            with patch.object(deps, "urlopen", side_effect=fetch), redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(OSError, "Unavailable import"):
                    deps.prepare_dependencies(cache)
            for name in ["catalog.xml", "manifest.json"]:
                self.assertEqual((cache / name).read_bytes(), b"previous artifacts")

    def test_missing_offline_dependency_does_not_use_network(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(deps, "urlopen") as calls:
            with self.assertRaisesRegex(ValueError, "Missing offline dependency"):
                deps.prepare_dependencies(directory, offline=True)
            calls.assert_not_called()
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_missing_transitive_document_fails_offline_without_repair(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            with acquisition():
                deps.prepare_dependencies(cache)
            filename = hashlib.sha256(EXTERNAL.encode()).hexdigest() + ".ttl"
            (cache / filename).unlink()
            original = {path.name: path.read_bytes() for path in cache.iterdir()}
            with patch.object(deps, "urlopen") as calls:
                with self.assertRaisesRegex(ValueError, "Missing offline dependency"):
                    deps.prepare_dependencies(cache, offline=True)
                calls.assert_not_called()
            self.assertEqual(original, {path.name: path.read_bytes() for path in cache.iterdir()})

    def test_cached_version_is_revalidated_even_with_matching_checksum(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            with acquisition():
                deps.prepare_dependencies(cache)
            iri = deps.HONEYSTUFF + "evidence/0.1.0"
            key = hashlib.sha256(iri.encode()).hexdigest()
            path = cache / f"{key}.ttl"
            data = path.read_bytes().replace(b"evidence/0.1.0", b"evidence/9.0.0")
            path.write_bytes(data)
            lock = cache / f"{key}.json"
            metadata = json.loads(lock.read_text())
            metadata["sha256"] = hashlib.sha256(data).hexdigest()
            lock.write_text(json.dumps(metadata))
            with patch.object(deps, "urlopen") as calls:
                with self.assertRaisesRegex(ValueError, "Unexpected ontology version"):
                    deps.prepare_dependencies(cache, offline=True)
                calls.assert_not_called()

    def test_rdfxml_dependency_is_cached_as_turtle(self):
        source = Graph().parse(data=document("https://dependency.test/vocabulary", EXTERNAL), format="turtle")
        data = source.serialize(format="xml", encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(deps, "urlopen", return_value=Response(data, EXTERNAL, "application/rdf+xml")), redirect_stdout(io.StringIO()):
                graph, filename, metadata = deps.cache_import(EXTERNAL, Path(directory), False)
            self.assertEqual(metadata["content_type"], "application/rdf+xml")
            self.assertEqual(set(graph), set(Graph().parse(Path(directory) / filename, format="turtle")))

    def test_corrupted_cache_is_not_silently_refetched(self):
        for artifact in ["honeystuff.ttl", "catalog.xml", "manifest.json"]:
            with self.subTest(artifact=artifact), tempfile.TemporaryDirectory() as directory:
                cache = Path(directory)
                with acquisition():
                    deps.prepare_dependencies(cache)
                (cache / artifact).write_bytes(b"corrupted")
                with patch.object(deps, "urlopen") as calls:
                    with self.assertRaisesRegex(ValueError, "integrity failure|inconsistent offline artifact"):
                        deps.prepare_dependencies(cache, offline=True)
                    if artifact == "honeystuff.ttl":
                        with self.assertRaisesRegex(ValueError, "integrity failure"):
                            deps.prepare_dependencies(cache)
                    calls.assert_not_called()

    def test_missing_or_legacy_metadata_is_rejected(self):
        for metadata in [None, {"iri": deps.ONTOLOGY_IRI}, []]:
            with self.subTest(metadata=metadata), tempfile.TemporaryDirectory() as directory:
                cache = Path(directory)
                (cache / "honeystuff.ttl").write_bytes(release_documents()[deps.ONTOLOGY_IRI])
                if metadata is not None:
                    key = hashlib.sha256(deps.ONTOLOGY_IRI.encode()).hexdigest()
                    (cache / f"{key}.json").write_text(json.dumps(metadata))
                with patch.object(deps, "urlopen") as calls:
                    with self.assertRaisesRegex(ValueError, "cache metadata"):
                        deps.prepare_dependencies(cache)
                    calls.assert_not_called()

    def test_upstream_pins_are_retained(self):
        self.assertEqual(deps.upstream_url(deps.ONTOLOGY_IRI), deps.ONTOLOGY_IRI)
        self.assertIn("UCO/1.5.0/ontology/uco/core/core.ttl", deps.upstream_url("https://ontology.unifiedcyberontology.org/uco/core/1.5.0"))
        self.assertEqual(deps.upstream_url("http://www.w3.org/ns/prov-o-20130430"), "https://www.w3.org/ns/prov-o-20130430.ttl")
        self.assertIn("619e7b02646321174635fd04be658e338bf7d1d7", deps.upstream_url("http://purl.org/co"))
        for iri in [deps.HONEYSTUFF, deps.HONEYSTUFF + "evidence/9.0.0", "https://ontology.unifiedcyberontology.org/uco/core/9.0.0"]:
            with self.assertRaises(ValueError):
                deps.upstream_url(iri)


if __name__ == "__main__":
    unittest.main()
