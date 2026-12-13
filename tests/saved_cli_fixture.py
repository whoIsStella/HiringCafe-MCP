"""Exercise the pinned CLI offline. Replace only its two outbound HTTP calls."""

import io
import json
import sys
from urllib.error import HTTPError
from urllib.parse import parse_qs

from hiringcafe_cli import main
from hiringcafe_cli.firebase import FirebaseClient
from hiringcafe_cli.saved_jobs_list import FirestoreClient


def reply(data):
    return io.BytesIO(json.dumps(data).encode())


def refresh(request, timeout):
    saved = parse_qs(request.data.decode())["refresh_token"][0]
    if saved == "expired":
        raise HTTPError(request.full_url, 400, "Rejected", {}, None)
    return reply({"id_token": saved + "-access", "refresh_token": saved, "user_id": "fixture"})


def board(request, timeout):
    data = json.loads(request.data)
    if "fixture" not in str(data) or data["structuredQuery"]["limit"] != 20:
        raise ValueError("Bad board request")
    if request.get_header("Authorization") != "Bearer synthetic-access":
        raise ValueError("Unexpected session")
    return reply(
        [
            {
                "document": {
                    "name": "savedJobs/test",
                    "fields": {
                        "objectID": {"stringValue": "job-1"},
                        "stage": {"stringValue": "interviewing"},
                        "owner": {"stringValue": "fixture"},
                        "dateSaved": {"stringValue": "2026-01-01"},
                    },
                }
            }
        ]
    )


if __name__ == "__main__":
    FirebaseClient.post = staticmethod(refresh)
    FirestoreClient.urlopen = staticmethod(board)
    sys.exit(main())
