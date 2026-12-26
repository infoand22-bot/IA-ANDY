import json
import uuid
import hmac
import shutil
import subprocess
import threading
import time

import httpx
from fastapi import FastAPI, HTTPException, Depends, Header
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.config import MODEL, OLLAMA_URL, SYSTEM_PROMPT, ANDY_API_KEY
from app.database import (
    initialize, history, save, remember,
    list_memories, update_memory, forget
)

app = FastAPI(title="Andy IA", version="0.2.0")
ollama_lock = threading.Lock()
ollama_process = None

@app.on_event("startup")
def startup():
    initialize()

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=12000)
    conversation_id: str | None = None

class MemoryRequest(BaseModel):
    content: str = Field(min_length=1, max_length=2000)

def authenticated_user(
    authorization: str | None = Header(default=None),
    x_user_id: str = Header(default="local-dev")
):
    if not x_user_id or len(x_user_id) > 128:
        raise HTTPException(status_code=400, detail="Identificação inválida")

    if ANDY_API_KEY:
        expected = f"Bearer {ANDY_API_KEY}"
        if not authorization or not hmac.compare_digest(authorization, expected):
            raise HTTPException(status_code=401, detail="Não autorizado")

    return x_user_id

def _ollama_models():
    """Return installed model names, or None when the Ollama server is unreachable."""
    try:
        with httpx.Client(timeout=3) as client:
            response = client.get(f"{OLLAMA_URL}/api/tags")
            response.raise_for_status()
            return {
                item.get("name", "")
                for item in response.json().get("models", [])
            }
    except Exception:
        return None


def _model_is_installed(models):
    if not models:
        return False
    target = MODEL.strip()
    return target in models or (
        not target.endswith(":latest") and f"{target}:latest" in models
    )


def ensure_ollama():
    global ollama_process

    models = _ollama_models()
    if models is not None:
        # The server is already running. Never launch a second Ollama process
        # just because the requested model is missing.
        return _model_is_installed(models)

    with ollama_lock:
        models = _ollama_models()
        if models is not None:
            return _model_is_installed(models)

        # Only start a local daemon when OLLAMA_URL points to this machine.
        from urllib.parse import urlsplit
        if urlsplit(OLLAMA_URL).hostname not in {"127.0.0.1", "localhost", "::1"}:
            return False

        binary = shutil.which("ollama")
        if not binary:
            return False

        try:
            ollama_process = subprocess.Popen(
                [binary, "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
        except Exception:
            return False

        for _ in range(20):
            time.sleep(1)
            models = _ollama_models()
            if models is not None:
                return _model_is_installed(models)

    return False

def prepare_messages(user_id, conversation_id, message):
    previous = history(user_id, conversation_id)
    memories = list_memories(user_id)
    memory_text = "\n".join(f"- {item['content']}" for item in memories)

    system = SYSTEM_PROMPT
    if memory_text:
        system += "\n\nMemórias confirmadas deste usuário:\n" + memory_text

    return [
        {"role": "system", "content": system},
        *previous,
        {"role": "user", "content": message}
    ]

async def ask_model(messages, stream=False):
    payload = {
        "model": MODEL,
        "messages": messages,
        "stream": stream
    }
    async with httpx.AsyncClient(timeout=180) as client:
        response = await client.post(f"{OLLAMA_URL}/api/chat", json=payload)
        response.raise_for_status()
        return response

@app.get("/")
def root():
    return {
        "name": "Andy",
        "service": "InfoAND AI",
        "version": "0.2.0",
        "streaming": True
    }

@app.get("/health")
def health():
    available = ensure_ollama()
    return {
        "status": "ok" if available else "unavailable",
        "model": MODEL,
        "ollama": "connected" if available else "disconnected",
        "model_available": available
    }

@app.post("/chat")
async def chat(request: ChatRequest, user_id=Depends(authenticated_user)):
    if not ensure_ollama():
        raise HTTPException(status_code=503, detail="Motor de IA indisponível")

    conversation_id = request.conversation_id or str(uuid.uuid4())
    messages = prepare_messages(user_id, conversation_id, request.message)

    try:
        response = await ask_model(messages)
        answer = response.json()["message"]["content"]
    except Exception:
        raise HTTPException(status_code=503, detail="Falha ao consultar o modelo")

    save(user_id, conversation_id, "user", request.message)
    save(user_id, conversation_id, "assistant", answer)
    return {"conversation_id": conversation_id, "response": answer}

@app.post("/chat/stream")
async def chat_stream(
    request: ChatRequest,
    user_id=Depends(authenticated_user)
):
    if not ensure_ollama():
        raise HTTPException(status_code=503, detail="Motor de IA indisponível")

    conversation_id = request.conversation_id or str(uuid.uuid4())
    messages = prepare_messages(user_id, conversation_id, request.message)
    save(user_id, conversation_id, "user", request.message)

    async def generate():
        answer = ""
        yield "event: conversation\ndata: " + json.dumps({
            "conversation_id": conversation_id
        }) + "\n\n"

        try:
            payload = {"model": MODEL, "messages": messages, "stream": True}
            async with httpx.AsyncClient(timeout=None) as client:
                async with client.stream(
                    "POST", f"{OLLAMA_URL}/api/chat", json=payload
                ) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line:
                            continue
                        item = json.loads(line)
                        content = item.get("message", {}).get("content", "")
                        if content:
                            answer += content
                            yield "event: token\ndata: " + json.dumps({
                                "text": content
                            }, ensure_ascii=False) + "\n\n"
                        if item.get("done"):
                            break

            if answer:
                save(user_id, conversation_id, "assistant", answer)

            yield "event: done\ndata: " + json.dumps({
                "conversation_id": conversation_id
            }) + "\n\n"
        except Exception:
            yield "event: error\ndata: " + json.dumps({
                "message": "Falha na geração da resposta"
            }) + "\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )

@app.post("/memory")
def create_memory(
    request: MemoryRequest,
    user_id=Depends(authenticated_user)
):
    memory_id = remember(user_id, request.content)
    return {"status": "saved", "memory_id": memory_id}

@app.get("/memory")
def get_memories(user_id=Depends(authenticated_user)):
    return {"memories": list_memories(user_id)}

@app.patch("/memory/{memory_id}")
def edit_memory(
    memory_id: int,
    request: MemoryRequest,
    user_id=Depends(authenticated_user)
):
    if not update_memory(user_id, memory_id, request.content):
        raise HTTPException(status_code=404, detail="Memória não encontrada")
    return {"status": "updated", "memory_id": memory_id}

@app.delete("/memory/{memory_id}")
def delete_memory(memory_id: int, user_id=Depends(authenticated_user)):
    if not forget(user_id, memory_id):
        raise HTTPException(status_code=404, detail="Memória não encontrada")
    return {"status": "deleted", "memory_id": memory_id}

@app.post("/plan")
async def plan_task(
    request: ChatRequest,
    user_id=Depends(authenticated_user)
):
    if not ensure_ollama():
        raise HTTPException(status_code=503, detail="Motor de IA indisponível")

    messages = [
        {
            "role": "system",
            "content": (
                SYSTEM_PROMPT
                + "\nVocê é o planejador do Andy. "
                "Divida a solicitação em etapas claras e ordenadas. "
                "Não execute nenhuma etapa. Identifique riscos e "
                "indique quais ações exigiriam autorização."
            )
        },
        {"role": "user", "content": request.message}
    ]

    try:
        response = await ask_model(messages)
        return {"plan": response.json()["message"]["content"]}
    except Exception:
        raise HTTPException(status_code=503, detail="Falha ao planejar tarefa")
