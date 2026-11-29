# support-agent

Assistente de suporte com IA para a **RubroRota**, um serviço fictício de caravanas e
associação para torcedores do Flamengo. O assistente responde dúvidas usando **apenas** a
FAQ da empresa. Quando não sabe a resposta, ou quando o cliente relata um problema que
precisa de uma pessoa, ele **abre um chamado de suporte chamando uma ferramenta**
(*tool calling*).

Funciona pelo terminal (chat interativo) e por uma **API HTTP** feita com FastAPI.

![Demonstração: o assistente responde pela FAQ, recusa uma pergunta fora do escopo e abre um chamado](docs/demo.gif)

*Conversa real com o Gemini pelo chat do terminal, reproduzida em animação.*

> Projeto fictício, criado para estudo. Sem nenhum vínculo com o Clube de Regatas do
> Flamengo. Planos, preços e regras da FAQ são inventados.

## O que ele faz

| O cliente diz… | O assistente… |
| --- | --- |
| "Quanto custa a caravana pro Maracanã?" | Responde com o preço que está na FAQ. |
| "Quem fez o gol ontem?" | Diz que isso está fora do que ele atende e explica com o que pode ajudar. |
| "O ônibus não apareceu no ponto." | Pede e-mail e descrição, confirma, abre o chamado e informa o número (`TCK-0001`). |
| "Qual o telefone de vocês?" | Explica que não há telefone e lista os canais que estão na FAQ. |
| "O ônibus tem Wi-Fi?" (não está na FAQ) | Não inventa: diz que não tem essa informação e oferece abrir um chamado. |

## Como funciona

```mermaid
flowchart LR
    U[Cliente] -->|mensagem| API[FastAPI<br/>POST /chat]
    API --> S[SessionStore<br/>um agente por conversa]
    S --> A[SupportAgent]
    A -->|prompt de sistema + FAQ<br/>+ histórico| G[Gemini]
    G -->|chama a ferramenta| T[create_ticket]
    T --> TS[TicketService]
    G -->|resposta| A
    A --> API
    API -->|reply + session_id| U
```

1. **Base de conhecimento (grounding):** a FAQ inteira ([faq.md](src/support_agent/data/faq.md))
   vai dentro do prompt de sistema, entre tags `<faq>`. As regras do prompt mandam o modelo
   responder só com o que está ali e nunca inventar preços, prazos ou contatos.
2. **Tool calling:** o método `create_ticket` é passado ao Gemini como ferramenta. O SDK lê o
   nome, os tipos e a docstring da função para descrevê-la ao modelo. Quando o modelo decide
   abrir um chamado, o SDK executa a função e devolve o resultado para ele. Há um limite de
   3 chamadas por mensagem, para o modelo não entrar em loop.
3. **Erros voltam para o modelo:** se o e-mail for inválido, a ferramenta retorna
   `{"error": ...}` em vez de lançar uma exceção. O modelo lê o erro e pede o dado correto
   ao cliente.
4. **Memória da conversa:** cada conversa tem um `session_id`. A API guarda um agente por
   sessão, e cada agente mantém seu próprio histórico de mensagens.

## Stack

- **Python 3.13**
- **Google Gemini** via [`google-genai`](https://pypi.org/project/google-genai/) (modelo
  padrão: `gemini-3.8-flash`)
- **FastAPI** + **Uvicorn** para a API HTTP
- **pytest** para os testes e **Ruff** para lint e formatação

## Estrutura

```
src/support_agent/
├── agent.py      # SupportAgent: prompt de sistema, chat com Gemini, ferramenta create_ticket
├── api.py        # API FastAPI: /chat, /tickets/{id}, /health
├── tickets.py    # Ticket e TicketService (validação + armazenamento em memória)
├── faq.py        # carrega a FAQ empacotada
├── config.py     # lê e valida as variáveis de ambiente (.env)
├── __main__.py   # chat no terminal (python -m support_agent)
└── data/faq.md   # a FAQ da RubroRota
tests/            # testes sem chamar a API do Gemini (usam mocks/fakes)
```

## Como rodar

Pré-requisitos: Python 3.13 e uma chave de API do Gemini
([Google AI Studio](https://aistudio.google.com/apikey)).

```powershell
git clone https://github.com/rondicunha/support-agent.git
cd support-agent

py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1          # Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"

copy .env.example .env              # Linux/macOS: cp .env.example .env
# edite o .env e preencha GEMINI_API_KEY
```

### Chat no terminal

```powershell
python -m support_agent
```

Digite `sair` para encerrar.

### API HTTP

```powershell
uvicorn support_agent.api:create_app --factory --reload
```

Abra http://127.0.0.1:8000/docs para testar pelo navegador (Swagger UI).

| Método | Rota | O que faz |
| --- | --- | --- |
| `POST` | `/chat` | Envia uma mensagem. Sem `session_id`, começa uma conversa nova; com ele, continua a mesma. |
| `GET` | `/tickets/{id}` | Consulta um chamado aberto pelo assistente. |
| `GET` | `/health` | Verifica se o servidor está no ar (não chama o Gemini). |

Exemplo:

```http
POST /chat
{"message": "O ônibus não apareceu. Quero abrir um chamado, meu email é torcedor@example.com"}

200 OK
{"session_id": "9628...", "reply": "Prontinho! Seu chamado foi aberto com o número TCK-0001..."}
```

Para continuar a conversa, envie o mesmo `session_id` na próxima mensagem.

Códigos de erro:

| Código | Quando |
| --- | --- |
| `404` | `session_id` ou ticket desconhecido. |
| `422` | Corpo inválido (mensagem vazia ou com mais de 2000 caracteres). |
| `502` | Falha no provedor de LLM (Gemini). |

## Testes

```powershell
pytest
ruff check .
```

Os testes **não chamam o Gemini**: um `MagicMock` ou um agente falso substitui o modelo.
Assim eles rodam rápido, sem chave de API e sem custo. Eles cobrem a validação dos
tickets, a configuração do agente (prompt e ferramenta), o tratamento de erros da
ferramenta e todos os endpoints da API, incluindo sessões e códigos de erro.

## Decisões de projeto

- **FAQ no prompt em vez de RAG:** a FAQ é pequena (15 perguntas) e cabe com folga no
  contexto do modelo. Busca vetorial só adicionaria complexidade sem ganho. Com uma base
  maior, o próximo passo seria RAG.
- **`TicketService` não conhece o LLM:** o agente e a API só chamam o serviço. Trocar a
  memória por um banco de dados não muda nenhum dos dois.
- **Injeção de dependências:** `SupportAgent` recebe o cliente do Gemini, e `create_app`
  recebe a fábrica de agentes. É isso que permite testar tudo com objetos falsos.
- **Endpoints síncronos (`def`):** a chamada ao Gemini é bloqueante. Com funções comuns,
  o FastAPI roda cada requisição numa thread separada, e uma resposta lenta não trava as
  outras.

## Limitações e próximos passos

- Sessões e tickets ficam **em memória** e somem quando o servidor reinicia. O próximo
  passo seria persistir em banco (por exemplo, SQLite ou PostgreSQL para tickets e Redis
  para sessões).
- Não há expiração nem limite de sessões, nem autenticação na API.
- O histórico da conversa cresce sem limite dentro de uma sessão.
- Avaliação automática das respostas do modelo (um conjunto de perguntas com respostas
  esperadas) ajudaria a detectar regressões ao mudar o prompt ou o modelo.
