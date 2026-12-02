"""The UML class diagram in docs/design must describe classes and methods that really exist."""
import importlib
import re
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parents[1] / "docs"
DESIGN = DOCS / "design"
MODULES = ["agents.base", "agents.approach", "agents.intersection", "agents.vehicles", "agents.utility",
           "coordination.game", "coordination.strategies", "coordination.consensus",
           "kb.knowledge_base", "sim.devices", "sim.message", "sim.mqtt_client", "sim.loopback",
           "sim.real_broker", "sim.traffic"]


def find_class(name):
    for module in MODULES:
        cls = getattr(importlib.import_module(module), name, None)
        if isinstance(cls, type):
            return cls
    return None


def parse(path):
    """{class name: [method names]} from a PlantUML class diagram."""
    classes, current = {}, None
    for line in path.read_text().splitlines():
        m = re.match(r"\s*(?:abstract )?class (\w+)", line)
        if m:
            current = m.group(1)
            classes[current] = []
        elif current and re.match(r"\s*\+\s*(?:\{\w+\}\s*)?(\w+)\(", line):
            classes[current].append(re.match(r"\s*\+\s*(?:\{\w+\}\s*)?(\w+)\(", line).group(1))
        elif line.strip() == "}":
            current = None
    return classes


def test_every_class_of_the_diagram_exists():
    for cls_name in parse(DESIGN / "class_diagram.puml"):
        assert find_class(cls_name) is not None, f"{cls_name} is drawn but not in the code"


def test_every_method_of_the_full_diagram_exists():
    for cls_name, methods in parse(DESIGN / "class_diagram.puml").items():
        cls = find_class(cls_name)
        for method in methods:
            assert hasattr(cls, method), f"{cls_name}.{method}() is drawn but not in the code"


def test_the_classes_demanded_by_the_subject_are_drawn():
    drawn = set(parse(DESIGN / "class_diagram.puml"))
    required = {"Agent", "UtilityAgent", "IntersectionAgent", "ApproachAgent", "EmergencyVehicleAgent",
                "BusAgent", "UtilityFunction", "KnowledgeBase", "Sensor", "Actuator", "MqttClient",
                "Message", "OffsetConsensus", "GreenGame", "CoordinationStrategy"}
    assert required <= drawn


# --- sequence diagrams: topics, QoS and retained flags must be those of sim/topics.py ---------
KIND_OF = {"queue": "queue", "plan": "plan", "etat": "etat", "offset": "offset", "shift": "shift",
           "statut": "status"}
SEQUENCES = ["sequence_decision_cycle.puml", "sequence_agent_failure.puml"]


def published(path):
    """(kind, qos or None, retained) of every PUBLISH line that names a topic."""
    text = path.read_text().replace("\\n", " ")
    found = []
    for line in text.splitlines():
        m = re.search(r"PUBLISH\s+((?:traffic|sma)/\S+)(.*)", line)
        if not m:
            continue
        topic = m.group(1).rstrip(",")
        kind = KIND_OF.get(topic.split("/")[-1]) or KIND_OF.get(topic.split("/")[-2])
        q = re.search(r"QoS (\d)", m.group(2))
        found.append((topic, kind, int(q.group(1)) if q else None, "retained" in m.group(2)))
    return found


@pytest.mark.parametrize("name", SEQUENCES)
def test_sequence_diagram_matches_the_mqtt_contract(name):
    from sim import topics
    rows = published(DESIGN / name)
    assert rows, "no PUBLISH line found"
    for topic, kind, qos, retained in rows:
        assert kind in topics.QOS, f"{topic}: unknown kind"
        if qos is not None:
            assert qos == topics.QOS[kind], f"{topic}: QoS {qos} drawn, {topics.QOS[kind]} in the code"
            assert retained == topics.RETAINED[kind], f"{topic}: retained flag differs from the code"


# --- MQTT specification page ------------------------------------------------------------------
def test_mqtt_specification_matches_topics_py():
    from sim import topics
    text = (DESIGN / "mqtt_specification.md").read_text()
    rows = {}
    for line in text.splitlines():
        cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")]
        if len(cells) == 6 and cells[0].startswith(("traffic/", "sma/")):
            rows[cells[0]] = (int(cells[3]), cells[4] == "yes")
    expected = {
        "traffic/{c}/approach/{dir}/queue": "queue", "traffic/{c}/signal/plan": "plan",
        "traffic/{c}/signal/etat": "etat", "traffic/{c}/signal/preempt": "preempt",
        "traffic/{c}/signal/shift": "shift", "traffic/{c}/offset/{id}": "offset",
        "traffic/priority/request": "priority", "traffic/cnp/cfp": "cnp", "traffic/cnp/propose": "cnp",
        "traffic/cnp/award": "cnp", "traffic/cnp/inform": "cnp", "sma/agent/{id}/statut": "status"}
    assert set(rows) == set(expected)
    for topic, kind in expected.items():
        assert rows[topic] == (topics.QOS[kind], topics.RETAINED[kind]), topic


def test_message_schema_file_is_the_one_of_the_code():
    import json
    from sim.message import JSON_SCHEMA
    on_disk = json.loads((DESIGN / "message.schema.json").read_text())
    assert all(on_disk[k] == v for k, v in JSON_SCHEMA.items())
