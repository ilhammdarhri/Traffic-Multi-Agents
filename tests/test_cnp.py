"""Contract Net Protocol for the emergency vehicle (manager) and the intersections (contractors)."""
import pytest

from agents.vehicles import EmergencyVehicleAgent
from kb.knowledge_base import KnowledgeBase
from kb.ontology import build_ontology
from sim import config, topics
from sim.corridor import Corridor
from sim.studies import initial_offsets
from sim.traffic import AVENUE

NORMAL_RATES = config.ARRIVALS["normal"]
ROUTE = [("carrefour1", AVENUE), ("carrefour2", AVENUE), ("carrefour3", AVENUE)]


@pytest.fixture(scope="module")
def kb(tmp_path_factory):
    return KnowledgeBase(build_ontology(tmp_path_factory.mktemp("kb") / "traffic.owl"))


def run(kb, protocol, start=925, first_eta=40, demand="normal", seed=1, crash=None, **kw):
    cor = Corridor(rates=config.ARRIVALS[demand], offsets=initial_offsets("centralized", seed), seed=seed,
                   kb=kb, strategy="consensus")
    ev = EmergencyVehicleAgent("ev1", ROUTE, cor.broker.client("ev1"), first_eta=first_eta,
                               protocol=protocol, **kw)
    cor.add_vehicle(ev, start_t=start)
    if crash:
        cor.run(crash[1])
        cor.crash_agent(crash[0])
        cor.run(start + 250 - crash[1])
    else:
        cor.run(start + 250)
    return ev, cor


def test_one_task_per_stop_awarded_to_the_right_contractor(kb):
    ev, cor = run(kb, "cnp")
    assert [c["stop"] for c in ev.contracts] == ["carrefour1", "carrefour2", "carrefour3"]
    for c in ev.contracts:
        assert c["outcome"] == "awarded" and c["winner"] == c["stop"]
        assert c["replies"] == 3 and c["proposals"] == 1      # one bid, two refusals
    assert ev.total_delay == 0
    assert len(ev.informs) == 3


def test_message_flow_per_task(kb):
    ev, cor = run(kb, "cnp")
    log = [t for t, _ in cor.broker.log if t.startswith("traffic/cnp/")]
    assert log.count(topics.CNP_CFP) == 3
    assert log.count(topics.CNP_PROPOSE) == 9                  # every intersection answers each call
    assert log.count(topics.CNP_AWARD) == 3                    # only the bidder gets an award
    assert log.count(topics.CNP_INFORM) == 3
    assert all(k == "cnp" for t, k in cor.broker.log if t.startswith("traffic/cnp/"))


def test_cnp_gives_the_same_preemption_as_the_direct_request(kb):
    for demand in ("normal", "peak"):
        for start in (900, 925, 977):
            d, cd = run(kb, "direct", start=start, demand=demand)
            n, cn = run(kb, "cnp", start=start, demand=demand)
            assert (d.total_delay, d.passed_at) == (n.total_delay, n.passed_at)
            assert cd.mean_wait() == cn.mean_wait()


def test_crashed_contractor_makes_the_task_fail(kb):
    ev, cor = run(kb, "cnp", crash=("carrefour2", 930))
    by_stop = {c["stop"]: c for c in ev.contracts}
    assert by_stop["carrefour2"]["outcome"] == "no_bid"
    assert by_stop["carrefour2"]["winner"] is None
    assert by_stop["carrefour1"]["outcome"] == "awarded"       # the other contracts are unaffected


def test_infeasible_bid_is_rejected(kb):
    ev, cor = run(kb, "cnp", start=900, first_eta=3)           # too late to show green in time
    first = ev.contracts[0]
    assert first["outcome"] == "rejected" and first["winner"] is None
    assert cor.agents["carrefour1"].contracts[0]["decision"] == "reject"
    assert cor.agents["carrefour1"].preemptions == []


def test_cost_cap_rejects_expensive_bids(kb):
    ev, cor = run(kb, "cnp", max_cost=-1)                      # no bid can be cheap enough
    assert all(c["outcome"] == "rejected" for c in ev.contracts)


def test_without_priority_no_call_is_sent(kb):
    ev, cor = run(kb, "cnp", priority=False)
    assert ev.contracts == []
    assert not [t for t, _ in cor.broker.log if t == topics.CNP_CFP]


def test_unknown_protocol_is_refused():
    with pytest.raises(ValueError):
        EmergencyVehicleAgent("ev", ROUTE, None, first_eta=40, protocol="auction")


# --- the same protocol through a real broker (skipped without a broker on localhost:1883) -------
from tests.test_traffic_devices import broker_up  # noqa: E402


@pytest.mark.skipif(not broker_up(), reason="no MQTT broker on localhost:1883")
def test_cnp_through_a_real_broker_matches_the_in_process_broker(kb):
    from sim.real_broker import RealBroker
    ref, cref = run(kb, "cnp", start=60, first_eta=40)       # in-process reference
    broker = RealBroker()
    try:
        cor = Corridor(rates=NORMAL_RATES, offsets=initial_offsets("centralized", 1), seed=1, kb=kb,
                       strategy="consensus", broker=broker)
        ev = EmergencyVehicleAgent("ev1", ROUTE, broker.client("ev1"), first_eta=40, protocol="cnp")
        cor.add_vehicle(ev, start_t=60)
        cor.run(60 + 250)
    finally:
        broker.close()
    assert [c["outcome"] for c in ev.contracts] == [c["outcome"] for c in ref.contracts]
    assert [c["winner"] for c in ev.contracts] == [c["winner"] for c in ref.contracts]
    assert (ev.total_delay, ev.passed_at) == (ref.total_delay, ref.passed_at)
    assert cor.mean_wait() == cref.mean_wait()
