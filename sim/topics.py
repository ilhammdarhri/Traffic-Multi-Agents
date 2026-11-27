"""MQTT topic tree, QoS and retained flags (single source of truth).

Topic tree:
    traffic/{carrefour}/approach/{dir}/queue    measured queue length
    traffic/{carrefour}/signal/plan             green times for the next cycle
    traffic/{carrefour}/signal/etat             phase actually displayed
    traffic/{carrefour}/signal/preempt          immediate priority-green command (emergency)
    traffic/{carrefour}/signal/shift            offset correction for the next cycle (consensus)
    traffic/{carrefour}/offset/{id}             offset proposed at a consensus iteration
    traffic/priority/request                    emergency vehicle / bus priority request
    traffic/cnp/cfp                             Contract Net: manager announces a task (call for proposals)
    traffic/cnp/propose                         Contract Net: contractor bids (or refuses)
    traffic/cnp/award                           Contract Net: manager accepts or rejects a bid
    traffic/cnp/inform                          Contract Net: contractor reports the task done
    sma/agent/{id}/statut                       online / offline (offline = Last Will)
"""

# --- Topic builders -------------------------------------------------------

def queue(carrefour, direction):
    return f"traffic/{carrefour}/approach/{direction}/queue"


def signal_plan(carrefour):
    return f"traffic/{carrefour}/signal/plan"


def signal_etat(carrefour):
    return f"traffic/{carrefour}/signal/etat"


def signal_preempt(carrefour):
    return f"traffic/{carrefour}/signal/preempt"


def signal_shift(carrefour):
    return f"traffic/{carrefour}/signal/shift"


def offset(carrefour, agent_id):
    return f"traffic/{carrefour}/offset/{agent_id}"


PRIORITY_REQUEST = "traffic/priority/request"

# Contract Net Protocol (emergency vehicle = manager, intersection agents = contractors)
CNP_CFP = "traffic/cnp/cfp"
CNP_PROPOSE = "traffic/cnp/propose"
CNP_AWARD = "traffic/cnp/award"
CNP_INFORM = "traffic/cnp/inform"


def agent_status(agent_id):
    return f"sma/agent/{agent_id}/statut"


# --- Subscription patterns (wildcards) ------------------------------------
ALL_QUEUES = "traffic/+/approach/+/queue"      # + = one level
ALL_OFFSETS = "traffic/+/offset/+"
ALL_STATUS = "sma/agent/+/statut"


def everything_of(carrefour):
    return f"traffic/{carrefour}/#"            # # = all levels below


# --- QoS and retained, per message kind -----------------------------------
# QoS 0: loss acceptable (a fresh measure arrives every second)
# QoS 1: must arrive, duplicates harmless (idempotent state)
# QoS 2: must arrive exactly once (a priority request must not be duplicated)
QOS = {
    "queue": 0,
    "plan": 1,
    "etat": 1,
    "offset": 1,
    "priority": 2,
    "preempt": 2,       # an emergency command must neither be lost nor duplicated
    "shift": 2,         # a duplicated shift would move the cycle twice
    "status": 1,
    "cnp": 2,           # a call, a bid or an award must neither be lost nor duplicated
}

RETAINED = {
    "queue": False,
    "plan": True,       # a late joiner needs the latest plan
    "etat": True,       # last known actuator state
    "offset": False,
    "priority": False,
    "preempt": False,   # a stale preemption must never be replayed to a late subscriber
    "shift": False,     # a stale shift must never be replayed after a reconnection
    "status": True,    # current online/offline of each agent
    "cnp": False,       # a stale call for proposals must never reach a late subscriber
}

STATUS_ONLINE = "online"
STATUS_OFFLINE = "offline"
