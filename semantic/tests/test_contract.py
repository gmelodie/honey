"""Check template rendering, configuration consistency, and identity without an endpoint."""

from pathlib import Path
from contextlib import redirect_stdout
import configparser
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

from rdflib import BNode, Graph, RDF, URIRef
from rdflib.namespace import OWL
from rdflib.plugins.sparql.parser import parseQuery

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_config import CORE, EVIDENCE, INFRA, OBSERVABLE, RR, validate_configuration
from configure import DEPLOYMENT_ID, HOST, SEMANTIC, SOURCE_NAMESPACE, write_fixture
from dependencies import HONEYSTUFF, RELEASE, prepare_dependencies
from identity import infrastructure_uuids, render_templates, uuid_v8

class PublicationContract(unittest.TestCase):
    def test_startup_requires_persistent_identity_settings(self):
        environment = {
            key: value for key, value in os.environ.items()
            if key not in {"SEMANTIC_DEPLOYMENT_ID", "SEMANTIC_SOURCE_NAMESPACE_UUID", "TARGET_HOST"}
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "output"
            result = subprocess.run(
                [sys.executable, str(SEMANTIC / "scripts/identity.py"), "--render", "--host", HOST, "--output", str(output)],
                env=environment, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("existing deployment/source UUIDs", result.stderr)
            self.assertFalse(output.exists())

    def test_rendering_preserves_templates_and_reuses_identities(self):
        mapping = SEMANTIC / "mappings/mapping.ttl"
        facts = SEMANTIC / "mappings/facts.ttl"
        original = (mapping.read_bytes(), facts.read_bytes())
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            render_templates(HOST, DEPLOYMENT_ID, SOURCE_NAMESPACE, mapping, facts, output)
            first = ((output / "mapping.ttl").read_bytes(), (output / "facts.ttl").read_bytes())
            render_templates(HOST, DEPLOYMENT_ID, SOURCE_NAMESPACE, mapping, facts, output)
            second = ((output / "mapping.ttl").read_bytes(), (output / "facts.ttl").read_bytes())
            self.assertEqual(first, second)
            self.assertIn(b"{record_uuid}", first[0])
            self.assertIn(b"{observation_uuid}", first[0])
            self.assertIn(b"{session_uuid}", first[0])
            self.assertNotIn(b"__PUBLIC_HOST__", first[0])
            self.assertIn(b"75cacf34-febe-8c77-8c20-79f003c3add8", first[1])
        self.assertEqual(original, (mapping.read_bytes(), facts.read_bytes()))

    def test_renderer_rejects_unknown_markers_without_partial_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "output"
            write_fixture(output)
            original = (output / "mapping.ttl").read_bytes()
            facts = Path(directory) / "facts.example"
            facts.write_text((SEMANTIC / "mappings/facts.ttl").read_text() + "\n# __UNKNOWN_MARKER__\n")
            with self.assertRaisesRegex(ValueError, "Unfilled markers"):
                render_templates(HOST, DEPLOYMENT_ID, SOURCE_NAMESPACE, SEMANTIC / "mappings/mapping.ttl", facts, output)
            self.assertEqual(original, (output / "mapping.ttl").read_bytes())

    def test_renderer_rejects_invalid_inputs_and_template_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "output"
            mapping, facts = SEMANTIC / "mappings/mapping.ttl", SEMANTIC / "mappings/facts.ttl"
            for host, deployment in [("honey.test/other", DEPLOYMENT_ID), (HOST, "invalid-uuid")]:
                with self.assertRaises(ValueError):
                    render_templates(host, deployment, SOURCE_NAMESPACE, mapping, facts, output)
                self.assertFalse(output.exists())
            with self.assertRaisesRegex(ValueError, "overwrite"):
                render_templates(HOST, DEPLOYMENT_ID, SOURCE_NAMESPACE, mapping, facts, mapping.parent)

    def test_rfc9562_appendix_b2(self):
        self.assertEqual(uuid_v8(uuid.NAMESPACE_DNS, "www.example.com"), "5c146b14-3c52-8afd-938a-375d0df1fbf6")

    def test_identity_is_scoped_and_repeatable(self):
        self.assertEqual(uuid_v8(uuid.NAMESPACE_DNS, "record:1"), uuid_v8(uuid.NAMESPACE_DNS, "record:1"))
        self.assertNotEqual(uuid_v8(uuid.NAMESPACE_DNS, "record:1"), uuid_v8(uuid.NAMESPACE_DNS, "observation:1"))
        self.assertNotEqual(uuid_v8(uuid.NAMESPACE_DNS, "record:1"), uuid_v8(uuid.NAMESPACE_URL, "record:1"))

    def test_configuration_rejects_inconsistent_namespaces(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_fixture(output)
            args = [output / "mapping.ttl", output / "facts.ttl", output / "ontop.properties"]
            validate_configuration(*args, target_host="honey.test")
            mapping = args[0].read_text().replace(
                "80cead1350254eada92c9665ff343342", "00000000000000000000000000000001"
            )
            args[0].write_text(mapping)
            with self.assertRaisesRegex(ValueError, "namespace"):
                validate_configuration(*args)

    def test_unfilled_configuration_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_fixture(output)
            with self.assertRaisesRegex(ValueError, "Unfilled"):
                validate_configuration(
                    SEMANTIC / "mappings/mapping.ttl", output / "facts.ttl", output / "ontop.properties"
                )

    def test_infrastructure_identity_is_independent_of_sql_source_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory:
            first, second = Path(directory) / "first", Path(directory) / "second"
            for output, namespace in [(first, SOURCE_NAMESPACE), (second, str(uuid.NAMESPACE_DNS))]:
                render_templates(HOST, DEPLOYMENT_ID, namespace,
                    SEMANTIC / "mappings/mapping.ttl", SEMANTIC / "mappings/facts.ttl", output)
            a = Graph().parse(first / "facts.ttl")
            b = Graph().parse(second / "facts.ttl")
            deployment = next(a.subjects(RDF.type, INFRA.HoneypotDeployment))
            software = set(a.objects(deployment, INFRA.hasSoftware))
            self.assertEqual(len(software), 3)
            self.assertEqual(software, set(b.objects(deployment, INFRA.hasSoftware)))
            # Blank-node labels have no cross-document identity contract.
            for graph in [a, b]:
                facets = list(graph.objects(None, CORE.hasFacet))
                self.assertEqual(len(set(facets)), 3)
                self.assertTrue(all(isinstance(facet, BNode) for facet in facets))
                versions = {
                    (str(graph.value(owner, CORE.name)), str(graph.value(facet, OBSERVABLE.version)))
                    for owner, facet in graph.subject_objects(CORE.hasFacet)
                }
                self.assertEqual(versions, {("Cowrie", "3.1.2"), ("PostgreSQL", "17"), ("Ontop", "5.5.0")})
            self.assertEqual(set(a.objects(deployment, INFRA.presentsEnvironment)), set(b.objects(deployment, INFRA.presentsEnvironment)))
            self.assertNotEqual(set(a.subjects(RDF.type, EVIDENCE.SourceDataset)), set(b.subjects(RDF.type, EVIDENCE.SourceDataset)))
            other = infrastructure_uuids(str(uuid.NAMESPACE_URL))
            self.assertTrue(set(other.values()).isdisjoint(infrastructure_uuids(DEPLOYMENT_ID).values()))

    def test_configuration_rejects_changed_infrastructure_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_fixture(output)
            facts = output / "facts.ttl"
            component = infrastructure_uuids(DEPLOYMENT_ID)["COWRIE_SOFTWARE_UUID"]
            facts.write_text(facts.read_text().replace(component, str(uuid.NAMESPACE_DNS)))
            with self.assertRaisesRegex(ValueError, "infrastructure identity"):
                validate_configuration(output / "mapping.ttl", facts, output / "ontop.properties")

    def test_internal_facets_are_blank_nodes_with_matching_term_maps(self):
        mapping = Graph().parse(SEMANTIC / "mappings/mapping.ttl")
        columns = set()
        for pair in mapping.subjects(RR.predicate, CORE.hasFacet):
            term_map = mapping.value(pair, RR.objectMap)
            self.assertEqual(mapping.value(term_map, RR.termType), RR.BlankNode)
            column = mapping.value(term_map, RR.column)
            columns.add(column)
            subjects = [subject for subject in mapping.subjects(RR.column, column)
                        if (None, RR.subjectMap, subject) in mapping]
            self.assertTrue(subjects, column)
            self.assertTrue(all(mapping.value(subject, RR.termType) == RR.BlankNode for subject in subjects))
        self.assertEqual(len(columns), 6)
        self.assertNotIn("/facets/", (SEMANTIC / "mappings/mapping.ttl").read_text())
        self.assertNotRegex((SEMANTIC / "mappings/mapping.ttl").read_text(), r"_facet_(?:hash|uuid)\b")

    def test_configuration_rejects_a_named_internal_software_facet(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_fixture(output)
            path = output / "facts.ttl"
            facts = Graph().parse(path)
            owner, facet = next(facts.subject_objects(CORE.hasFacet))
            facts.remove((owner, CORE.hasFacet, facet))
            facts.add((owner, CORE.hasFacet, URIRef("https://honey.test/retired-facet")))
            facts.serialize(path, format="turtle")
            with self.assertRaisesRegex(ValueError, "blank-node SoftwareFacet"):
                validate_configuration(output / "mapping.ttl", path, output / "ontop.properties")

    def test_curated_infrastructure_matches_deployment_manifests(self):
        source = SEMANTIC.parent
        expected = {
            "Cowrie": re.search(r"FROM cowrie/cowrie:([^@\s]+)", (source / "cowrie/Dockerfile").read_text())[1],
            "Ontop": re.search(r"FROM ontop/ontop:([^@\s]+)", (SEMANTIC / "Dockerfile").read_text())[1],
            "PostgreSQL": re.search(r"image:\s*postgres:([^@\s]+)", (source / "docker-compose.yml").read_text())[1],
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_fixture(output)
            facts = Graph().parse(output / "facts.ttl")
            actual = {}
            for software in facts.subjects(RDF.type, OBSERVABLE.Software):
                facet = facts.value(software, CORE.hasFacet)
                actual[str(facts.value(software, CORE.name))] = str(facts.value(facet, OBSERVABLE.version))
            self.assertEqual(actual, expected)
            config = configparser.ConfigParser()
            config.read(source / "config/cowrie.cfg")
            environment = next(facts.subjects(RDF.type, INFRA.PresentedEnvironment))
            self.assertEqual(str(facts.value(environment, CORE.name)), config["honeypot"]["hostname"])


    def test_published_identity_matches_pre_migration_vectors(self):
        vectors = json.loads(Path(__file__).with_name("identity-vectors.json").read_text())
        self.assertEqual((HOST, DEPLOYMENT_ID, SOURCE_NAMESPACE), (
            vectors["host"], vectors["deployment_uuid"], vectors["source_namespace_uuid"]))
        for name, expected in vectors["source_uuid_vectors"].items():
            with self.subTest(name=name):
                self.assertEqual(uuid_v8(SOURCE_NAMESPACE, name), expected)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_fixture(output)
            mapping = Graph().parse(output / "mapping.ttl")
            facts = Graph().parse(output / "facts.ttl")
            templates = {str(value) for value in mapping.objects(None, RR.template)}
            self.assertEqual(templates, set(vectors["resource_templates"]))
            base = f"https://{HOST}/data/deployments/{DEPLOYMENT_ID}"
            instances = {str(value) for triple in facts for value in triple
                         if isinstance(value, URIRef) and str(value).startswith(base)}
            self.assertEqual(instances, set(vectors["fact_instance_iris"]))

    def test_publication_inputs_do_not_use_the_retired_vocabulary(self):
        paths = [SEMANTIC / name for name in ["mappings/mapping.ttl", "mappings/facts.ttl", "scripts/check_config.py", "scripts/dependencies.py"]]
        paths += sorted((SEMANTIC / "queries").glob("*.rq"))
        for path in paths:
            with self.subTest(path=path.name):
                # Match only the retired vocabulary; example publication hosts remain valid.
                self.assertNotRegex(path.read_text(), r"https?://example\.org/honeypot(?:[/\s\"'<>]|$)")
        # Endpoint tests also contain deliberate negative queries for the retired vocabulary.
        from test_endpoint import PREFIXES
        self.assertNotRegex(PREFIXES, r"https?://example\.org/honeypot(?:[/\s\"'<>]|$)")


class PublishedOntologyContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cache = SEMANTIC / "cache"
        # Missing/corrupted preparation is an error, never an implicit download or skip.
        with patch("dependencies.urlopen", side_effect=AssertionError("Contract tests must remain offline")):
            with redirect_stdout(io.StringIO()):
                try:
                    prepare_dependencies(cache, offline=True)
                except (OSError, ValueError) as exc:
                    raise AssertionError(f"Prepare the release cache with semantic/scripts/dependencies.py before testing: {exc}") from exc
        cls.ontology = Graph()
        manifest = json.loads((cache / "manifest.json").read_text())
        for item in manifest:
            if item["iri"] in RELEASE:
                cls.ontology.parse(cache / item["file"], format="turtle")
        cls.defined_terms = {str(subject) for subject in cls.ontology.subjects()}

    def assert_defined(self, terms):
        self.assertTrue(terms, "Expected application vocabulary references")
        self.assertEqual(set(terms) - self.defined_terms, set(), "Undefined honeystuff terms")

    def test_outcomes_are_defined_only_in_ontology(self):
        self.assertIn((EVIDENCE.authenticationOutcome, RDF.type, OWL.ObjectProperty), self.ontology)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_fixture(output)
            facts = Graph().parse(output / "facts.ttl")
            for outcome in [EVIDENCE.AuthenticationAccepted, EVIDENCE.AuthenticationRejected]:
                self.assertIn((outcome, RDF.type, EVIDENCE.AuthenticationOutcome), self.ontology)
                self.assertEqual(list(facts.triples((outcome, None, None))), [])

    def test_mapping_and_facts_reference_defined_application_terms(self):
        for name in ["mapping.ttl", "facts.ttl"]:
            with self.subTest(name=name):
                graph = Graph().parse(SEMANTIC / "mappings" / name)
                self.assert_defined({str(value) for triple in graph for value in triple
                                     if isinstance(value, URIRef) and str(value).startswith(HONEYSTUFF)})

    def test_sql_vocabulary_constants_are_defined(self):
        mapping = Graph().parse(SEMANTIC / "mappings/mapping.ttl")
        terms = {term for query in mapping.objects(None, RR.sqlQuery)
                 for term in re.findall(r"https://w3id\.org/honeystuff/[^\s'\"<>]+", str(query))}
        self.assert_defined(terms)
        self.assertTrue({str(EVIDENCE.AuthenticationAccepted), str(EVIDENCE.AuthenticationRejected)} <= terms)

    def test_example_queries_parse_and_reference_defined_application_terms(self):
        for path in sorted((SEMANTIC / "queries").glob("*.rq")):
            with self.subTest(query=path.name):
                text = path.read_text()
                parseQuery(text)
                prefixes = dict(re.findall(r"(?i)PREFIX\s+(\w+):\s*<([^>]+)>", text))
                terms = {prefixes[prefix] + local for prefix, local in re.findall(r"\b(\w+):([A-Za-z_][\w-]*)", text)
                         if prefix in prefixes and prefixes[prefix].startswith(HONEYSTUFF)}
                terms.update(term for term in re.findall(r"<([^>]+)>", text)
                             if term.startswith(HONEYSTUFF) and not term.endswith("/"))
                self.assert_defined(terms)


if __name__ == "__main__":
    unittest.main()
