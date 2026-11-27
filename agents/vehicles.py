"""Vehicle agents that ask for priority: EmergencyVehicleAgent and BusAgent.

A vehicle follows a route of (carrefour, phase) stops. When it is within HORIZON
seconds of the next stop line it publishes ONE request on traffic/priority/request
(QoS 2). It then drives to the stop line and passes as soon as its phase is green;
otherwise it waits (this waiting time is its delay).

Simplification: the vehicle is assumed not to be blocked by the queue ahead (other
vehicles make way), so its delay is only the wait for green.

Two ways to ask for priority (protocol=):
  "direct" (default)  one request on traffic/priority/request, the intersection obeys its rule;
  "cnp"               Contract Net Protocol. The vehicle is the MANAGER: it announces the task
                      "give me green at this stop" (cfp), every intersection agent answers with a
                      bid or a refusal (propose), one tick later the manager keeps the feasible
                      bid of lowest cost (award accept / reject) and the winner performs the task
                      and reports it (inform). No bid at all (crashed agent) = the task fails and
                      the vehicle simply drives on.

Each tick (1 s) the runner calls  vehicle.step({"t": t, "signals": {carrefour: signal}}).
"""
import threading
from collections import defaultdict

from agents.base import Agent
from sim import topics
from sim.message import Message


class PriorityVehicleAgent(Agent):
    KIND = None
    TRAVEL_TIME = 30            # s between two stop lines
    HORIZON = 40                # s before the stop line at which the request is sent

    def __init__(self, agent_id, route, mqtt, first_eta, priority=True, protocol="direct", max_cost=None):
        super().__init__(agent_id, mqtt=mqtt)
        if protocol not in ("direct", "cnp"):
            raise ValueError("protocol must be 'direct' or 'cnp'")
        self.protocol = protocol
        self.max_cost = max_cost            # cnp: bids costing more (vehicle-seconds) are rejected
        self.contracts = []                 # cnp: one entry per task (bids, winner, outcome)
        self.informs = []                   # cnp: reports of the winners
        self.busy = False                   # cnp: messages in flight (a real broker must settle)
        self._pending = {}                  # task id -> stop index, waiting for the bids
        self._proposals = defaultdict(list)
        self._lock = threading.Lock()
        if protocol == "cnp" and mqtt is not None:
            mqtt.subscribe(topics.CNP_PROPOSE, self._on_propose, kind="cnp")
            mqtt.subscribe(topics.CNP_INFORM, self._on_inform, kind="cnp")
        self.route = list(route)            # [(carrefour, phase), ...]
        self.priority = priority            # False = baseline (never asks for priority)
        self.idx = 0                        # index of the next stop line
        self.eta = first_eta                # s to reach it
        self.status = "driving"             # driving | at_line | done
        self.requested = set()
        self.delays = [0] * len(self.route)         # s waited at each stop line
        self.passed_at = [None] * len(self.route)   # simulation time of each crossing
        self.t = 0

    @property
    def done(self):
        return self.status == "done"

    @property
    def total_delay(self):
        return sum(self.delays)

    # --- Contract Net: manager side ---------------------------------------
    def _on_propose(self, topic, message):
        v = message.valeur
        if isinstance(v, dict) and v.get("task_id") in self._pending:
            with self._lock:
                self._proposals[v["task_id"]].append(v)

    def _on_inform(self, topic, message):
        v = message.valeur
        if isinstance(v, dict) and str(v.get("task_id", "")).startswith(self.agent_id + "-"):
            self.informs.append(v)

    def _evaluate(self):
        """One tick after the call: choose among the bids received, award, log the contract."""
        for task, idx in list(self._pending.items()):
            with self._lock:
                bids = self._proposals.pop(task, [])
            proposals = [b for b in bids if b.get("bid") == "propose"]
            ok = [b for b in proposals if b.get("feasible")
                  and (self.max_cost is None or b.get("cost", 0) <= self.max_cost)]
            winner = min(ok, key=lambda b: (b["cost"], b["bidder"])) if ok else None
            for b in sorted(proposals, key=lambda b: b["bidder"]):
                award = {"task_id": task, "carrefour": b["bidder"], "eta_s": self.eta,
                         "decision": "accept" if b is winner else "reject"}
                self.mqtt.publish(topics.CNP_AWARD,
                                  Message(source=self.agent_id, valeur=award, unite="award"), "cnp")
            self.contracts.append({
                "task": task, "stop": self.route[idx][0], "t": self.t, "replies": len(bids),
                "proposals": len(proposals), "winner": winner["bidder"] if winner else None,
                "cost": winner["cost"] if winner else None,
                "outcome": "awarded" if winner else ("rejected" if proposals else "no_bid")})
            del self._pending[task]
            self.busy = True

    def update_state(self, observation):
        self.state = observation
        self.t = observation["t"]
        self.busy = False
        if self.status == "driving":
            self.eta -= 1
            if self.eta <= 0:
                self.status = "at_line"
        if self._pending:
            self._evaluate()                # after the clock tick: the award carries the current ETA

    def decide(self):
        if self.status == "done":
            return "finish"
        carrefour, phase = self.route[self.idx]
        if self.status == "at_line":
            return "pass" if self.state["signals"][carrefour] == phase else "wait"
        if self.priority and self.idx not in self.requested and self.eta <= self.HORIZON:
            return "cfp" if self.protocol == "cnp" else "request"
        return "drive"

    def act(self, action):
        carrefour, phase = self.route[self.idx] if self.status != "done" else (None, None)
        if action == "request":
            self.requested.add(self.idx)
            payload = {"carrefour": carrefour, "phase": phase, "kind": self.KIND, "eta_s": self.eta}
            self.mqtt.publish(topics.PRIORITY_REQUEST,
                              Message(source=self.agent_id, valeur=payload, unite="request"), "priority")
        elif action == "cfp":
            self.requested.add(self.idx)
            task = f"{self.agent_id}-s{self.idx}"
            payload = {"task_id": task, "carrefour": carrefour, "phase": phase,
                       "kind": self.KIND, "eta_s": self.eta}
            self._pending[task] = self.idx
            self.busy = True
            self.mqtt.publish(topics.CNP_CFP, Message(source=self.agent_id, valeur=payload, unite="cfp"), "cnp")
        elif action == "wait":
            self.delays[self.idx] += 1
        elif action == "pass":
            self.passed_at[self.idx] = self.t
            self.idx += 1
            if self.idx == len(self.route):
                self.status = "done"
            else:
                self.status, self.eta = "driving", self.TRAVEL_TIME


class EmergencyVehicleAgent(PriorityVehicleAgent):
    """Ambulance / fire truck: rule "emergency => priority green" (preemption)."""
    KIND = "emergency"
    TRAVEL_TIME = 20
    HORIZON = 40


class BusAgent(PriorityVehicleAgent):
    """Bus: rule "bus => heavier weight" in the next green-split decision."""
    KIND = "bus"
    TRAVEL_TIME = 30
    HORIZON = 90                # one cycle, so that a decision happens before it arrives
