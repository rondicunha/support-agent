"""HTTP API for the support agent, built with FastAPI.

Run the server with:
    uvicorn support_agent.api:create_app --factory --reload
Then open http://127.0.0.1:8000/docs for the interactive documentation.

Endpoints:
    POST /chat               send a message; returns the reply and a session_id
    GET  /tickets/{id}       look up a ticket the assistant opened
    GET  /health             liveness check (does not call Gemini)
"""

import threading
import uuid
from collections.abc import Callable
from datetime import datetime

from fastapi import FastAPI, HTTPException
from google import genai
from google.genai import errors
from pydantic import BaseModel, Field

from support_agent.agent import SupportAgent
from support_agent.config import load_settings
from support_agent.faq import load_faq
from support_agent.tickets import Ticket, TicketService

# A function that builds a fresh agent (one per conversation). The real one calls
# Gemini; tests pass a fake one, so they never need an API key or network.
AgentFactory = Callable[[TicketService], SupportAgent]


# --- Request / response bodies ----------------------------------------------------
# Pydantic models describe the JSON shape. FastAPI uses them to validate incoming
# requests (wrong shape -> automatic 422 error) and to generate the /docs page.


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000, examples=["Quanto custa a caravana?"])
    # Omit it on the first message; send back the one you received to continue the
    # same conversation (the agent remembers earlier messages).
    session_id: str | None = None


class ChatResponse(BaseModel):
    session_id: str
    reply: str


class TicketResponse(BaseModel):
    id: str
    subject: str
    description: str
    customer_email: str
    status: str
    created_at: datetime

    @classmethod
    def from_ticket(cls, ticket: Ticket) -> "TicketResponse":
        return cls(
            id=ticket.id,
            subject=ticket.subject,
            description=ticket.description,
            customer_email=ticket.customer_email,
            status=ticket.status,
            created_at=ticket.created_at,
        )


# --- Conversation storage ---------------------------------------------------------


class SessionStore:
    """Keeps one SupportAgent per conversation, in memory (lost on restart)."""

    def __init__(self, agent_factory: AgentFactory, tickets: TicketService) -> None:
        self._agent_factory = agent_factory
        self._tickets = tickets
        self._agents: dict[str, SupportAgent] = {}
        # Requests run in parallel threads; the lock protects the dict.
        self._lock = threading.Lock()

    def start(self) -> tuple[str, SupportAgent]:
        """Create a new conversation and return its id and agent."""
        session_id = uuid.uuid4().hex  # random and hard to guess, e.g. "3f2a9c..."
        agent = self._agent_factory(self._tickets)
        with self._lock:
            self._agents[session_id] = agent
        return session_id, agent

    def get(self, session_id: str) -> SupportAgent | None:
        with self._lock:
            return self._agents.get(session_id)


# --- Application ------------------------------------------------------------------


def gemini_agent_factory() -> AgentFactory:
    """Read the settings once and return a factory that builds Gemini-backed agents."""
    settings = load_settings()  # raises ConfigError if GEMINI_API_KEY is missing
    client = genai.Client(api_key=settings.gemini_api_key)
    faq = load_faq()

    def make_agent(tickets: TicketService) -> SupportAgent:
        return SupportAgent(client=client, model=settings.gemini_model, faq=faq, tickets=tickets)

    return make_agent


def create_app(
    agent_factory: AgentFactory | None = None, tickets: TicketService | None = None
) -> FastAPI:
    """Build the FastAPI app. With no arguments it uses Gemini and a new ticket store."""
    tickets = tickets or TicketService()
    sessions = SessionStore(agent_factory or gemini_agent_factory(), tickets)

    app = FastAPI(
        title="RubroRota Support Agent",
        description="Answers from the FAQ and opens support tickets via tool calling.",
        version="0.1.0",
    )

    # Endpoints are plain `def` (not `async def`) on purpose: the Gemini SDK call is
    # blocking, and FastAPI runs plain functions in a thread pool, so one slow answer
    # does not freeze the other requests.

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/chat")
    def chat(request: ChatRequest) -> ChatResponse:
        if request.session_id is None:
            session_id, agent = sessions.start()
        else:
            session_id = request.session_id
            agent = sessions.get(session_id)
            if agent is None:
                # Unknown or expired (e.g. the server restarted). Tell the client to
                # start over instead of silently forgetting the conversation.
                raise HTTPException(status_code=404, detail="session not found")

        try:
            reply = agent.ask(request.message)
        except errors.APIError as exc:
            # 502 Bad Gateway = "a service I depend on failed", not a bug in our code.
            raise HTTPException(status_code=502, detail=f"LLM provider error: {exc.message}")

        return ChatResponse(session_id=session_id, reply=reply)

    @app.get("/tickets/{ticket_id}")
    def get_ticket(ticket_id: str) -> TicketResponse:
        ticket = tickets.get(ticket_id)
        if ticket is None:
            raise HTTPException(status_code=404, detail="ticket not found")
        return TicketResponse.from_ticket(ticket)

    return app
