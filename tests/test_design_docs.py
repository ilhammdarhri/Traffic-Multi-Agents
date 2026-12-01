"""The UML class diagram in docs/design must describe classes and methods that really exist."""
import importlib
import re
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parents[1] / "docs"
DESIGN = DOCS / "design"
ARTICLE = DOCS / "article" / "figures"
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


@pytest.mark.parametrize("path", [DESIGN / "class_diagram.puml", ARTICLE / "class_diagram_article.puml"])
def test_every_class_of_the_diagram_exists(path):
    for cls_name in parse(path):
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
