# AgriNegotiator 🌾🤖

AgriNegotiator is a state-of-the-art, AI-powered multi-agent agricultural negotiation platform. It enables farmers and buyers to negotiate naturally using conversational AI agents, while seamlessly integrating real-world constraints like live APMC mandi prices, weather conditions, spoilage risks, and supply chain fallbacks (warehouse, transport, processing, and compost).

---

## 🌟 Key Features

- **Multi-Agent Orchestration (LangGraph):** Employs distinct LangChain agents for Farmers, Buyers, Warehouses, Transporters, Processors, and Compost plants.
- **RAG-Driven Market Intelligence:** Agents consult ChromaDB vector stores containing real-time government Minimum Support Prices (MSP), daily mandi arrivals, and official crop cultivation guidelines to prevent LLM hallucination.
- **Explainable AI (XAI) & Reflection:** Every negotiation outcome is analyzed by a Reflection Agent and logged into a continuous-learning PostgreSQL memory store to improve future strategies.
- **Live Websocket Streams:** Built on Redis Pub/Sub to push real-time negotiation messages directly to the frontend.
- **Premium User Interface:** A modern, TypeScript-based React frontend utilizing Tailwind CSS with mesh gradients, glassmorphism, and Framer Motion micro-animations.

---

## 🛠️ Technology Stack

### Frontend
- **React 18** (Vite + TypeScript)
- **Tailwind CSS** (Custom dark mesh gradient branding)
- **Axios** (API Client)
- **Native WebSockets** (Real-time updates)

- **Backend**
  - **FastAPI** (Python 3.10, Dependency Injection pattern, Prometheus `/metrics`)
  - **LangGraph & LangChain** (Durable `AsyncPostgresSaver` HITL state machine + Redis Streams worker)
  - **ChromaDB** (6 canonical vector collections for RAG)
  - **Ollama** (Local `qwen2.5:0.5b` default) with **Gemini API** & **Groq** Fallback support

### Data Layer
- **PostgreSQL 16** (Primary Relational Database via SQLAlchemy + `asyncpg` + Alembic + `AsyncPostgresSaver`)
- **Redis 7** (Streams queue `agri:negotiation:jobs` with `XAUTOCLAIM` recovery + `agri:negotiation:dlq` + Pub/Sub `agri:telemetry:updates`)

### DevOps & Observability
- **Docker** & **Docker Compose** (9-service stack including `agent-worker`, `prometheus`, `grafana`)
- **Prometheus & Grafana** (Provisioned datasource & overview dashboard at `:9090` / `:3001`)
- **GitHub Actions** (CI/CD Pipeline)

---

## 📁 Project Structure

```
├── backend/
│   ├── agents/          # LangGraph Workflows (master_graph, graph_orchestrator, buyer_graph, transport_agent, warehouse_agent, processor_agent)
│   ├── api/v1/          # Auth & P2P API Endpoints
│   ├── core/            # Security, HMAC Signing, Redis, Prometheus Metrics, Constants
│   ├── dataset/         # CSVs & Knowledge Base (Mandi Prices, Schemes)
│   ├── db/              # SQLAlchemy Models, Async Session, Alembic Migrations
│   ├── repositories/    # Database Repositories
│   ├── routes/          # FastAPI Route Handlers
│   ├── services/        # RAG Service, Buyer/Negotiation Orchestrators, External APIs
│   └── workers/         # Redis Streams Consumer Worker (agent_worker.py)
├── frontend/            # React 18 + TypeScript Web Application (Vite + Nginx)
├── monitoring/          # Grafana Provisioning & Overview Dashboard JSON
├── scripts/             # Data Seeders & Ingestion Scripts
├── tests/               # Pytest Unit, Security, Durability & Integration Suites
└── .github/workflows/   # Automated CI Pipeline Configurations
```

---

## 🚀 Local Setup & Development

### 1. Environment Variables
Create a `.env` file in the root directory:
```env
# Database Connections
DATABASE_URL=postgresql+asyncpg://user:password@localhost:5432/agrinegotiator
REDIS_URL=redis://localhost:6379/0

# AI Configuration
LLM_PROVIDER=ollama
GEMINI_API_KEY=your_gemini_key_here
EMBEDDING_MODEL=all-MiniLM-L6-v2

# APIs
DATA_GOV_IN_API_KEY=your_agmarknet_key_here
```

### 2. Docker Quickstart
The easiest way to boot the entire stack (PostgreSQL, Redis, ChromaDB, FastAPI Backend, and React Frontend) is via Docker Compose:

```bash
docker compose up -d --build
```
- **Frontend Dashboard:** `http://localhost:8080`
- **Backend API Docs (Swagger):** `http://localhost:8000/docs`
- **Prometheus & Grafana:** `http://localhost:9090` / `http://localhost:3001`

### 3. Seeding & Testing
Once containers are running, execute migrations/seeding or run verification suites inside `farmgenai-backend` and `frontend/`:
```bash
docker exec -e TESTING=1 farmgenai-backend pytest -q --tb=short
cd frontend && ./node_modules/.bin/tsc.cmd --noEmit && npm run build
```

---

## 🧪 CI/CD & Testing
Automated regression suites under `tests/` and `backend/tests/` cover RBAC & contract signing security, worker `XAUTOCLAIM`/DLQ durability, PostgreSQL `AsyncPostgresSaver` HITL checkpoints, 8-factor matching, moisture/cold-chain business rules, RAG collection alignment, and Prometheus metrics.
