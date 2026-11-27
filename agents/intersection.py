"""IntersectionAgent: chooses the green split of one intersection.

Every cycle it observes the queues published by the ApproachAgents, forecasts with
the utility model, and builds the green-sharing game of its two phases. A coordination
strategy (Strategy pattern, coordination/strategies.py) picks the split
(g_avenue, g_side) under the coupling constraint  g_avenue + g_side = GREEN_BUDGET,
g_k >= G_MIN. The default strategy is the social optimum (maximum summed utility).
The plan is published on traffic/{carrefour}/signal/plan (QoS 1, retained).

Knowledge base (optional) supplies:
  - the phase weights w_k                       kb.weight(...)
  - event forecasts (lambda_k x event factor)   kb.arrival_factor(...)
  - priority rules for requests on traffic/priority/request:
        "preempt"      (emergency vehicle) -> immediate command on signal/preempt
        "boost_weight" (bus)               -> heavier weight in the next decision only
Without a knowledge base, priority requests are ignored.

Contract Net Protocol (emergency vehicles in "cnp" mode): the intersection agent is a CONTRACTOR.
It answers a call for proposals on traffic/cnp/cfp with a bid (feasible, cost) or a refusal,
and performs the preemption when its bid is awarded on traffic/cnp/award.

Ties (the utility is flat when both queues stay positive) are broken in favour of
the split closest to proportional to the green each phase needs (GreenGame.ordered_splits).
"""
from agents.base import UtilityAgent
from agents.utility import UtilityFunction
from coordination.game import GreenGame
from coordination.strategies import resolve_strategy
from sim import config, topics
from sim.message import Message
from sim.traffic import AVENUE, SIDE

PHASES = (AVENUE, SIDE)
EMERGENCY_MARGIN_S = 2          # green is shown this long before the vehicle arrives
EMERGENCY_HOLD_S = 6            # and kept this long after its expected arrival


class IntersectionAgent(UtilityAgent):
    def __init__(self, carrefour, mqtt, arrival_rates=None, weights=None, kb=None, agent_id=None,
                 strategy=None, position=0, offset=0, neighbors=None):
        super().__init__(agent_id or f"ia-{carrefour}", mqtt=mqtt, kb=kb)
        self.carrefour = carrefour
        self.position = position                    # index along the avenue (0 = first)
        self.offset = offset % config.CYCLE         # own cycle offset (s), kept up to date
        self.neighbors = dict(neighbors or {})      # {carrefour name: position}
        self.cycles = 0                             # decision cycles performed
        self.strategy = resolve_strategy(strategy)  # name, instance or None (= social optimum)
        self.arrival_rates = dict(arrival_rates or config.ARRIVALS["normal"])
        self.weights = dict(weights or {})          # explicit overrides {phase: w}
        self.queues = {}                            # latest measure per direction
        self.now = 0                                # simulation time, for event forecasts
        self._boosts = {}                           # phase -> weight announced by a bus
        self.preemptions = []                       # log of preemption commands sent
        self.fallbacks = 0                          # fixed-time plans published (sensor loss)
        self._heard = set()                         # directions whose sensor has spoken at least once
        self._fresh = {p: False for p in PHASES}    # a measure arrived since the last decision
        self._missed = {p: 0 for p in PHASES}       # consecutive decisions without a new measure
        self.state = {"queues": {}, "functions": {}}
        mqtt.subscribe(topics.queue(carrefour, "+"), self._on_queue, kind="queue")
        mqtt.subscribe(topics.PRIORITY_REQUEST, self._on_priority, kind="priority")
        # Rules are read once here: the ontology (sqlite) must not be queried from the broker's
        # callback thread, which is a different thread from the one that built it.
        lookup = getattr(kb, "priority_rule", None)
        self._rules = {k: lookup(k) for k in ("emergency", "bus")} if lookup else {}
        self.contracts = []                         # Contract Net: awards received (accept / reject)
        self._bids = {}                             # task id -> phase of the bid we made
        mqtt.subscribe(topics.CNP_CFP, self._on_cfp, kind="cnp")
        mqtt.subscribe(topics.CNP_AWARD, self._on_award, kind="cnp")
        self.strategy.attach(self)                  # e.g. consensus subscribes to its neighbours

    # --- perception -------------------------------------------------------
    def _on_queue(self, topic, message):
        direction = topic.split("/")[3]
        if direction in PHASES:
            self.queues[direction] = message.valeur
            self._heard.add(direction)
            self._fresh[direction] = True

    def _on_priority(self, topic, message):
        v = message.valeur
        if self.kb is None or not isinstance(v, dict) or v.get("carrefour") != self.carrefour:
            return
        phase, rule = v.get("phase"), self._rules.get(v.get("kind"))
        if phase not in PHASES or rule is None:
            return
        if rule["action"] == "preempt":
            self._preempt(phase, v.get("eta_s", 0))
        elif rule["action"] == "boost_weight":
            self._boosts[phase] = max(self._boosts.get(phase, 1.0), rule["weight_factor"])

    # --- Contract Net Protocol: this agent is a contractor -----------------------------
    def _on_cfp(self, topic, message):
        """Call for proposals from an emergency vehicle (manager). Every intersection answers:
        the one concerned bids (feasibility + cost), the others refuse."""
        v = message.valeur
        if not isinstance(v, dict) or "task_id" not in v:
            return
        phase = v.get("phase")
        rule = self._rules.get(v.get("kind"))
        reply = {"task_id": v["task_id"], "bidder": self.carrefour}
        if (v.get("carrefour") != self.carrefour or phase not in PHASES
                or rule is None or rule["action"] != "preempt"):
            reply.update(bid="refuse", reason="task not for this intersection")
        else:
            lead = config.LOST_PER_PHASE + EMERGENCY_MARGIN_S
            duration = lead + EMERGENCY_HOLD_S
            other = SIDE if phase == AVENUE else AVENUE
            eta = v.get("eta_s", 0)
            reply.update(bid="propose", feasible=eta >= lead,       # green must be shown in time
                         cost=self.queues.get(other, 0) * duration,  # vehicle-seconds held for the others
                         eta_s=eta)
            self._bids[v["task_id"]] = phase
        self.mqtt.publish(topics.CNP_PROPOSE, Message(source=self.agent_id, valeur=reply, unite="bid"), "cnp")

    def _on_award(self, topic, message):
        """The manager accepts or rejects our bid; on accept we perform the task (preemption)."""
        v = message.valeur
        if not isinstance(v, dict) or v.get("carrefour") != self.carrefour or v.get("task_id") not in self._bids:
            return
        phase = self._bids.pop(v["task_id"])
        self.contracts.append({"task": v["task_id"], "decision": v.get("decision"), "at": self.now})
        if v.get("decision") == "accept":
            self._preempt(phase, v.get("eta_s", 0))
            done = {"task_id": v["task_id"], "carrefour": self.carrefour, "status": "scheduled"}
            self.mqtt.publish(topics.CNP_INFORM, Message(source=self.agent_id, valeur=done, unite="inform"), "cnp")

    def _preempt(self, phase, eta_s):
        """Rule: emergency vehicle approaching => priority green on its phase, timed so
        that green appears just before it arrives (disturbs the others as little as possible)."""
        lead = config.LOST_PER_PHASE + EMERGENCY_MARGIN_S
        command = {"phase": phase,
                   "delay_s": max(0, int(round(eta_s)) - lead),
                   "duration_s": lead + EMERGENCY_HOLD_S}
        self.preemptions.append(dict(command, at=self.now))
        msg = Message(source=self.agent_id, valeur=command, unite="s")
        self.mqtt.publish(topics.signal_preempt(self.carrefour), msg, "preempt")

    # --- model ------------------------------------------------------------
    def weight(self, phase):
        if phase in self.weights:
            base = self.weights[phase]
        elif self.kb is not None:
            base = self.kb.weight(self.carrefour, phase)
        else:
            base = config.WEIGHTS["default"]
        boost = self._boosts.get(phase)
        return max(base, boost) if boost else base

    def forecast(self, phase):
        """lambda_k: nominal rate times the factor of the events active now."""
        rate = self.arrival_rates[phase]
        if self.kb is not None:
            rate *= self.kb.arrival_factor(self.carrefour, phase, self.now)
        return rate

    def set_forecast(self, arrival_rates):
        self.arrival_rates = dict(arrival_rates)

    def update_state(self, observation):
        """S_t: measured queues and the utility function of each phase."""
        queues = {p: observation.get(p, 0) for p in PHASES}
        self.state = {
            "queues": queues,
            "functions": {p: UtilityFunction(weight=self.weight(p),
                                             arrival_rate=self.forecast(p),
                                             q0=queues[p]) for p in PHASES},
        }

    # --- decision ---------------------------------------------------------
    def game(self):
        """The green-sharing game of the current state (one utility function per phase)."""
        return GreenGame(self.state["functions"])

    def feasible_actions(self):
        return self.game().ordered_splits()

    def utility(self, action):
        return sum(self.state["functions"][p](g) for p, g in zip(PHASES, action))

    def decide(self):
        """A_t: the split chosen by the coordination strategy for the current game."""
        return self.strategy.choose_split(self.game())

    def act(self, action):
        plan = {AVENUE: action[0], SIDE: action[1]}
        msg = Message(source=self.agent_id, valeur=plan, unite="s")
        self.mqtt.publish(topics.signal_plan(self.carrefour), msg, "plan")

    # --- sensor loss -------------------------------------------------------
    @property
    def degraded(self):
        """A sensor that used to report has been silent for STALE_CYCLES decisions."""
        return any(self._missed[p] >= config.STALE_CYCLES for p in PHASES)

    def _track_sensors(self):
        for p in PHASES:
            if p in self._heard:                    # injected queues (no sensor yet) are never stale
                self._missed[p] = 0 if self._fresh[p] else self._missed[p] + 1
            self._fresh[p] = False

    def fallback_split(self):
        """Fixed-time plan from the knowledge base (rule: no data => fixed-time plan)."""
        plan = config.FALLBACK_PLAN
        if self.kb is not None:
            try:
                plan = self.kb.fallback_plan(self.carrefour)
            except KeyError:
                pass
        return (plan[AVENUE], plan[SIDE])

    def decide_cycle(self, t=None):
        """One decision cycle from the latest received queue measures."""
        if t is not None:
            self.now = t
        self._track_sensors()
        if self.degraded:                           # do not decide on stale measures
            action = self.fallback_split()
            self.fallbacks += 1
            self.last_action = action
            self.act(action)
        else:
            action = self.step(dict(self.queues))
        self._boosts.clear()                        # a bus announcement lasts one decision
        self.cycles += 1
        self.strategy.coordinate_offsets(self)      # one consensus iteration per cycle
        return action
