"""Record an actual HTTP exchange with the local sandbox, without workspace headers."""

import argparse
import json
import secrets

import httpx


def demo(client, use_ai):
    def call(title, path, payload=None, expected=200):
        method = "GET" if payload is None else "POST"
        response = client.request(method, path, json=payload)
        body = response.json()
        print(
            json.dumps(
                {
                    "step": title,
                    "request": f"{method} {path}",
                    "input": payload,
                    "http": response.status_code,
                    "ms": round(response.elapsed.total_seconds() * 1000, 1),
                    "response": body,
                }
            ),
            flush=True,
        )
        if response.status_code != expected:
            raise RuntimeError(f"Unexpected status: {response.status_code}")
        return body

    call(
        "Policy blocks a late return",
        "/api/intake",
        {"message": "Please return my tote A102.", "use_ai": use_ai},
    )
    case = call(
        "An eligible return still needs approval",
        "/api/intake",
        {"message": "My bag arrived damaged. Please refund A108.", "use_ai": use_ai},
    )
    base = "/api/cases/" + case["case_id"]
    call("Processing before review is blocked", base + "/process", {}, 409)
    call(
        "Record a scripted reviewer decision",
        base + "/review",
        {"decision": "approve", "reviewer": "Sam"},
    )
    call("The simulator loses its reply after payment", base + "/process", {})
    call("Retry finds the existing receipt", base + "/process", {})
    call("Replaying the same request is safe", base + "/process", {})
    cases = call("One submission in the event history", "/api/cases")
    if (
        len(cases) != 1
        or not cases[0]["ref"]
        or sum(e["kind"] == "submitted" for e in cases[0]["events"]) != 1
    ):
        raise RuntimeError("Unexpected ledger state")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ai", action="store_true")
    args = parser.parse_args()
    with httpx.Client(
        base_url="http://127.0.0.1:8321",
        headers={"X-Workspace": secrets.token_hex(32)},
        timeout=30,
    ) as client:
        demo(client, args.ai)
