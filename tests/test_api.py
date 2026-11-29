"""Tests for the HTTP API, run without Gemini.

TestClient sends real HTTP requests to the app in memory (no server, no port), and a
fake agent replaces SupportAgent so no API key or network is needed.
"""

import pytest
from fastapi.testclient import TestClient
from google.genai import errors

from support_agent.api import create_app
from support_agent.tickets import TicketService


class FakeAgent:
    """Echoes the message and remembers how many messages it received."""

    def __init__(self, tickets: TicketService) -> None:
        self.tickets = tickets
        self.messages: list[str] = []

    def ask(self, message: str) -> str:
        self.messages.append(message)
        return f"reply #{len(self.messages)} to: {message}"


class FailingAgent(FakeAgent):
    def ask(self, message: str) -> str:
        raise errors.APIError(503, {"error": {"message": "model overloaded"}})


@pytest.fixture
def tickets() -> TicketService:
    return TicketService()


@pytest.fixture
def client(tickets) -> TestClient:
    return TestClient(create_app(agent_factory=FakeAgent, tickets=tickets))


def test_health(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_chat_without_session_starts_a_new_one(client):
    response = client.post("/chat", json={"message": "Oi"})

    assert response.status_code == 200
    body = response.json()
    assert body["reply"] == "reply #1 to: Oi"
    assert body["session_id"]


def test_chat_with_session_continues_the_same_conversation(client):
    first = client.post("/chat", json={"message": "Oi"}).json()

    second = client.post("/chat", json={"message": "Tudo bem?", "session_id": first["session_id"]})

    # "#2" proves the same agent (with its history) handled the second message.
    assert second.json() == {"session_id": first["session_id"], "reply": "reply #2 to: Tudo bem?"}


def test_each_new_chat_gets_its_own_session(client):
    a = client.post("/chat", json={"message": "Oi"}).json()
    b = client.post("/chat", json={"message": "Oi"}).json()

    assert a["session_id"] != b["session_id"]
    assert b["reply"] == "reply #1 to: Oi"


def test_chat_with_unknown_session_returns_404(client):
    response = client.post("/chat", json={"message": "Oi", "session_id": "does-not-exist"})

    assert response.status_code == 404


@pytest.mark.parametrize("body", [{}, {"message": ""}, {"message": "x" * 2001}])
def test_chat_rejects_invalid_body(client, body):
    assert client.post("/chat", json=body).status_code == 422


def test_chat_returns_502_when_llm_fails(tickets):
    client = TestClient(create_app(agent_factory=FailingAgent, tickets=tickets))

    response = client.post("/chat", json={"message": "Oi"})

    assert response.status_code == 502
    assert "model overloaded" in response.json()["detail"]


def test_get_ticket_returns_ticket(client, tickets):
    ticket = tickets.create("Bus late", "Waited 40 minutes.", "fan@example.com")

    response = client.get(f"/tickets/{ticket.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "TCK-0001"
    assert body["customer_email"] == "fan@example.com"
    assert body["status"] == "open"


def test_get_unknown_ticket_returns_404(client):
    assert client.get("/tickets/TCK-9999").status_code == 404
