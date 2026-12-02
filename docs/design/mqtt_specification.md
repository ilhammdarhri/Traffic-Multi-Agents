# MQTT specification

Single source of truth in code: `sim/topics.py` (topics, QoS, retained) and `sim/message.py` (payload).
`tests/test_design_docs.py` fails if this page disagrees with them. Broker: Mosquitto on `localhost:1883`,
MQTT 3.1.1 through paho-mqtt, keep-alive 10 s, anonymous.

## Topic tree

```
traffic/{carrefour}/approach/{dir}/queue     {carrefour} = carrefour1..3   {dir} = avenue | side
traffic/{carrefour}/signal/plan | etat | preempt | shift
traffic/{carrefour}/offset/{agent_id}        {agent_id} = ia-carrefour1..3
traffic/priority/request
traffic/cnp/cfp | propose | award | inform
sma/agent/{agent_id}/statut
```

## Topics, QoS, retained

| Topic | Publisher | Subscriber | QoS | Retained | Why |
|---|---|---|---|---|---|
| `traffic/{c}/approach/{dir}/queue` | ApproachAgent (Sensor) | IntersectionAgent `{c}` (`approach/+/queue`) | 0 | no | a fresh measure comes every cycle; a loss is harmless |
| `traffic/{c}/signal/plan` | IntersectionAgent | Actuator `{c}` | 1 | yes | must arrive, idempotent; a late actuator needs the last plan |
| `traffic/{c}/signal/etat` | Actuator | monitoring (no agent of the loop) | 1 | yes | last known state of the light |
| `traffic/{c}/signal/preempt` | IntersectionAgent | Actuator `{c}` | 2 | no | an emergency command must be neither lost nor duplicated, and never replayed late |
| `traffic/{c}/signal/shift` | IntersectionAgent | Actuator `{c}` | 2 | no | a duplicated shift would move the cycle twice |
| `traffic/{c}/offset/{id}` | IntersectionAgent | neighbours (`traffic/{n}/offset/+`) | 1 | no | one consensus iteration; the next one replaces it |
| `traffic/priority/request` | Emergency / Bus agent | all IntersectionAgents | 2 | no | a priority request must not be duplicated |
| `traffic/cnp/cfp` | Emergency vehicle (manager) | all IntersectionAgents | 2 | no | Contract Net: call for proposals |
| `traffic/cnp/propose` | IntersectionAgent (contractor) | Emergency vehicle | 2 | no | bid or refusal |
| `traffic/cnp/award` | Emergency vehicle | all IntersectionAgents | 2 | no | accept / reject |
| `traffic/cnp/inform` | IntersectionAgent | Emergency vehicle | 2 | no | task scheduled |
| `sma/agent/{id}/statut` | every client (and the broker, Last Will) | IntersectionAgents (`sma/agent/+/statut`) | 1 | yes | current online / offline of each agent |

Rule used for the QoS: 0 when a loss is harmless, 1 when the message must arrive and a duplicate is
harmless, 2 when a duplicate or a loss changes the outcome. Retained only for state a late joiner needs
(plan, etat, status), never for commands (preempt, shift, priority, cnp).

## Wildcards used

| Pattern | Used by |
|---|---|
| `traffic/{c}/approach/+/queue` | IntersectionAgent: both approaches of its own intersection |
| `traffic/{n}/offset/+` | consensus: offsets announced by each neighbour `{n}` |
| `sma/agent/+/statut` | consensus: failure detection of any agent |
| `traffic/{c}/#` | monitoring of one whole intersection |

## Last Will and Testament

Every client connects with a will: topic `sma/agent/{id}/statut`, payload `offline`, QoS 1, retained.
On connection it publishes `online` (retained) on the same topic. A clean `disconnect()` publishes
`offline` itself, so the will is not sent. After a crash (socket dropped without DISCONNECT) the broker
publishes the will once the keep-alive expires, about 1.5 times 10 s. Neighbours then call
`mark_offline`: the last offset of a neighbour that had spoken stays as a fixed anchor, a neighbour
that never spoke is excluded. The actuator is a separate device and keeps cycling; after 3 cycles
without a plan it applies the fallback plan (50 s avenue / 30 s side). See
`sequence_agent_failure.puml`.

## Payload: one JSON schema for every topic

`message.schema.json` (generated from `sim/message.py`):

```json
{"ts": "2026-12-01T08:05:00Z", "source": "loop-carrefour2-avenue", "valeur": 14, "unite": "vehicules"}
```

`ts` is UTC ISO-8601 (`%Y-%m-%dT%H:%M:%SZ`), `source` a non-empty string, `unite` a string, `valeur` any
JSON value. No other key is allowed. An invalid payload is dropped by the receiver.

## `valeur` and `unite` per topic

| Topic | `valeur` | `unite` | Example |
|---|---|---|---|
| `queue` | integer, vehicles waiting | `vehicules` | `14` |
| `signal/plan` | `{"avenue": g1, "side": g2}`, seconds, `g1 + g2 = 80`, each at least 10 | `s` | `{"avenue": 48, "side": 32}` |
| `signal/etat` | phase displayed (string) | `phase` | `"avenue"` |
| `signal/preempt` | `{"phase", "delay_s", "duration_s"}` | `s` | `{"phase": "avenue", "delay_s": 3, "duration_s": 13}` |
| `signal/shift` | `{"shift_s": integer}`, within plus or minus 10 | `s` | `{"shift_s": -4}` |
| `offset/{id}` | `{"offset": seconds, "cycle": counter}` | `s` | `{"offset": 20, "cycle": 7}` |
| `priority/request` | `{"carrefour", "phase", "kind", "eta_s"}`, kind `emergency` or `bus` | `request` | `{"carrefour": "carrefour2", "phase": "avenue", "kind": "emergency", "eta_s": 21}` |
| `cnp/cfp` | `{"task_id", "carrefour", "phase", "kind", "eta_s"}` | `cfp` | `{"task_id": "ev1-s1", "carrefour": "carrefour2", "phase": "avenue", "kind": "emergency", "eta_s": 21}` |
| `cnp/propose` | `{"task_id", "bidder", "bid": "propose", "feasible", "cost", "eta_s"}` or `{"task_id", "bidder", "bid": "refuse", "reason"}` | `bid` | `{"task_id": "ev1-s1", "bidder": "carrefour2", "bid": "propose", "feasible": true, "cost": 78, "eta_s": 21}` |
| `cnp/award` | `{"task_id", "carrefour", "eta_s", "decision": "accept" or "reject"}` | `award` | `{"task_id": "ev1-s1", "carrefour": "carrefour2", "eta_s": 20, "decision": "accept"}` |
| `cnp/inform` | `{"task_id", "carrefour", "status": "scheduled"}` | `inform` | `{"task_id": "ev1-s1", "carrefour": "carrefour2", "status": "scheduled"}` |
| `sma/agent/{id}/statut` | `online` or `offline` | `status` | `"offline"` |

## Message flows

* One decision cycle: `sequence_decision_cycle.puml` (queue, plan, etat, offset, shift).
* Agent failure: `sequence_agent_failure.puml` (statut, Last Will, watchdog).
* Contract Net for an ambulance: `cfp`, then `propose` from each intersection, one tick later `award`, then `inform` and `signal/preempt`.
