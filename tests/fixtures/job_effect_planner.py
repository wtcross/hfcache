"""Exercise a native planning offer and refresh from the same original worker session."""

import json
import os
import sys
from pathlib import Path

from hfcache.job_effect_protocol import EffectPlanningTicket, EffectPlanReply, WorkerEffectPlan
from hfcache.job_ipc import JobClient
from hfcache.job_process import observed_identity
from hfcache.job_protocol import JobProtocolError


def main() -> None:
    fields = json.loads(sys.stdin.buffer.read())
    frame = WorkerEffectPlan.model_validate_json(
        json.dumps(
            fields
            | {
                "action": "plan_effect",
                "schema_version": 4,
                "role": "verifier",
                "worker": observed_identity("4" * 32).model_dump(mode="json"),
            }
        )
    )
    client = JobClient(Path(sys.argv[1]), role="verifier", expected_uid=os.geteuid())
    ticket = client.exchange_with_peer(frame, EffectPlanReply)
    assert isinstance(ticket, EffectPlanningTicket)
    refresh = frame.model_copy(update={"expected_ticket_id": ticket.ticket_id})
    assert client.exchange_with_peer(refresh, EffectPlanReply) == ticket
    for _ in range(2):
        try:
            client.exchange_with_peer(
                frame.model_copy(update={"expected_ticket_id": "f" * 32}), EffectPlanReply
            )
        except JobProtocolError:
            continue
        message = "server returned a substituted planning ticket"
        raise AssertionError(message)


if __name__ == "__main__":
    main()
