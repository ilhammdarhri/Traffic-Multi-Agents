# Design dossier

| File | Content |
|---|---|
| `class_diagram.puml` / `.png` | Full UML class diagram (all attributes and main methods) |
| `sequence_decision_cycle.puml` / `.png` | Sequence diagram of one full decision cycle: measure, state update, knowledge base query, utilities, Nash split, plan to the actuator, consensus `loop` with the `alt` convergence / timeout |
| `mqtt_specification.md` | MQTT specification: topic tree, QoS, retained, wildcards, Last Will, payload per topic |
| `message.schema.json` | JSON schema of every payload (generated from `sim/message.py`) |
| `sequence_agent_failure.puml` / `.png` | Error case: an agent disconnects during the consensus (Last Will, neighbours keep an anchor, actuator watchdog fallback, recovery) |

The diagrams are drawn from the code: `tests/test_design_docs.py` fails if a class or a method of the
full diagram does not exist in the repository, or if a topic, QoS or retained flag drawn in a sequence
diagram or written in the MQTT specification differs from `sim/topics.py`.

## Regenerate the images

PlantUML needs Java and Graphviz (`brew install graphviz`; Java is already needed by PlantUML).

```bash
curl -L -o plantuml.jar https://github.com/plantuml/plantuml/releases/download/v1.2024.7/plantuml-1.2024.7.jar
java -DPLANTUML_LIMIT_SIZE=16384 -jar plantuml.jar -tpng -Sdpi=110 docs/design/class_diagram.puml
java -DPLANTUML_LIMIT_SIZE=16384 -jar plantuml.jar -tpng -Sdpi=140 docs/design/sequence_decision_cycle.puml docs/design/sequence_agent_failure.puml
```

## What the subject asks for, and where it is drawn

| Required | Class(es) |
|---|---|
| Abstract class `Agent`, class `UtilityAgent` with the decision method `argmax U(a)` | `Agent`, `UtilityAgent.decide()` |
| Specialised agents by inheritance | `IntersectionAgent`, `ApproachAgent`, `EmergencyVehicleAgent`, `BusAgent` (the last two through `PriorityVehicleAgent`) |
| Utility function as a class, with its parameters | `UtilityFunction` (`weight`, `arrival_rate`, `q0`, `cycle`, `saturation`, `base`) |
| Knowledge base and how an agent queries it | `KnowledgeBase`, association `Agent` to `KnowledgeBase` (`weight()`, `priority_rule()`, `fallback_plan()`) |
| Sensors and actuators | `Sensor`, `Actuator` |
| Communication layer and message format | `MqttClient`, `Message`, brokers `RealBroker` and `LoopbackBroker` |
| Coordination algorithm, Strategy pattern | `CoordinationStrategy` with `SelfishStrategy`, `NashStrategy`, `CentralizedStrategy`, `ConsensusStrategy`; `GreenGame`; `OffsetConsensus` |

## Relations and multiplicities

| Relation | Type | Multiplicity |
|---|---|---|
| `UtilityAgent` extends `Agent`; `IntersectionAgent` extends `UtilityAgent` | inheritance | |
| `ApproachAgent`, `PriorityVehicleAgent` extend `Agent`; `EmergencyVehicleAgent`, `BusAgent` extend `PriorityVehicleAgent` | inheritance | |
| `IntersectionAgent` has its `UtilityFunction`s | composition | 1 to 2 (avenue, side) |
| `IntersectionAgent` has a `CoordinationStrategy` | aggregation (Strategy pattern) | 1 to 1 |
| `IntersectionAgent` and its neighbours | association | 1 to 0..2 |
| `IntersectionAgent` builds a `GreenGame` each cycle | dependency | 1 to 1 |
| `GreenGame` uses `UtilityFunction`s | aggregation | 1 to 2 |
| `ConsensusStrategy` owns an `OffsetConsensus` | composition | 1 to 1 |
| `ApproachAgent` owns a `Sensor` | composition | 1 to 1 |
| `Agent` uses `MqttClient` and `KnowledgeBase` | association | 1 to 0..1 |
| `Sensor`, `Actuator` publish and subscribe through `MqttClient` | association | 1 to 1 |
| `Actuator` applies plans to `IntersectionSim` (simulated light) | association | 1 to 1 |
| `MqttClient` creates and parses `Message` | dependency | |
| `RealBroker` creates `MqttClient`s; `LoopbackBroker` creates `LoopbackClient`s | composition | 1 to many |
