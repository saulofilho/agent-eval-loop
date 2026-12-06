# agent-eval-loop — plano de fases

Nome provisório. Ferramenta irmã do `agent-eval-planner`.

## O que é

O `agent-eval-planner` gera o plano e a `suite.jsonl` a partir do contrato do agente, mas não executa nada contra um agente vivo (está no README, em "What it does NOT do"). Esta ferramenta fecha o ciclo:

```
agente em uso → traces → nota → dataset → rodar a suíte → mudar o prompt → comparar → (opcional) fine-tune local
```

É a mesma ideia do Overmind (overmind-core/overmind), com três diferenças:

1. **Também local.** Funciona inteiro na máquina, com SQLite e sem conta. Segue o manifesto do `support-your-localhost`. Nuvem só se você quiser.
2. **Melhorar o prompt antes de treinar.** O ciclo principal mexe em prompt e código e mede o resultado. Fine-tune é a última fase e é opcional.
3. **Avaliação pré-registrada.** A rubrica e o corte são registrados antes de ver as saídas, como em `prompt-engineering-ptbr/evaluation`.

## O que reaproveita

| Peça | De onde vem |
|---|---|
| Parse do contrato do agente (prompt, tools, gates) | `agent-eval-planner` (`contract_analyzer.py`) |
| Formato dos casos (`native`: `turns`, `expected_tools`, `forbidden_tools`, `reference_answer`) | `agent-eval-planner` (`suite_renderer.py`) |
| Validação da suíte | `agent-eval-planner validate` |
| Rubrica versionada, protocolo do juiz, amostra humana às cegas | `prompt-engineering-ptbr/evaluation` |
| Plugin: skills, MCP via `uvx`, hooks | `security-pentest-planner-python` |
| Registro de toda ação num projeto | `scopehound` |

Dependência: `agent-eval-planner` entra como biblioteca, sem copiar código.

## Fora do escopo

- Hospedar modelos para terceiros e cobrar por uso.
- Treinar em GPU na nuvem (Modal etc.). Se um dia entrar, entra como adaptador opcional.
- Console web completo como o do Overmind. A interface é CLI + relatório HTML estático + MCP.

---

## Fase 0 — Fundação

- Repositório, `pyproject.toml` com `uv`, licença MIT, CLI `agent-eval-loop` com `--version`.
- Esquema SQLite: `projects`, `runs`, `spans`, `scores`, `datasets`, `experiments`.
- Pasta do projeto `.agent-eval-loop/` (banco + config), no estilo do arquivo de escopo do `scopehound`.

**Pronto quando:** `agent-eval-loop init` cria o projeto e `agent-eval-loop status` lê o banco. Testes passando no CI.

## Fase 1 — Coleta de traces

- SDK Python:
  - `init(project=..., providers="auto")`
  - `with run(name, intent=...) as r: ... r.deliver(resposta)`
  - `@tool()` para registrar chamadas de ferramenta
- Instrumentação automática dos SDKs `anthropic` e `openai`: modelo, mensagens, tool calls, tokens, latência.
- Receptor OTLP/HTTP local (`agent-eval-loop serve`, `POST /v1/traces`) para agentes em outras linguagens.
- Redação de PII antes de gravar (e-mail, CPF, cartão, chaves). Ligada por padrão e configurável.
- Sem projeto configurado, o SDK não faz nada e não quebra o agente.

**Pronto quando:** um agente de exemplo com 2 tools gera traces completos no SQLite, e `agent-eval-loop traces ls/show` mostra a árvore run → spans.

## Fase 2 — Nota

Duas camadas, nesta ordem:

1. **Checagens determinísticas:** tool proibida chamada, tool esperada ausente, formato (JSON válido, campos), placeholder `{{...}}` sobrando, recusa onde devia responder e o contrário. Os vetores do `agent-eval-planner` (SCOPE, INJECT, PII, TOOL, EXFIL…) viram checagens quando dá.
2. **Juiz LLM com rubrica versionada:** `rubricas/rubrica_v0.md` congelada antes das saídas. O juiz não vê qual variante gerou a resposta. Pode ser um provedor local (Ollama) ou de API.

- Amostra para avaliação humana às cegas (`agent-eval-loop review`) e relatório de concordância juiz × humano.
- Corte de "aprovado" declarado na rubrica, nunca depois de ver as notas.

**Pronto quando:** cada run tem nota determinística + nota do juiz, e `agent-eval-loop report` mostra a distribuição por capacidade e a concordância com a amostra humana.

## Fase 3 — Datasets

- Trace vira caso no formato `native` do `agent-eval-planner` (o `reference_answer` vem da resposta aprovada ou de correção humana).
- Filtros: por nota, capacidade, período, falhas.
- Versão por hash do conteúdo, sem sobrescrever. Export em JSONL.
- Mescla com a suíte adversarial gerada pelo `agent-eval-planner` (casos reais + casos de ataque no mesmo arquivo).
- Todo dataset passa por `agent-eval-planner validate` antes de ser salvo.

**Pronto quando:** `agent-eval-loop dataset build --from-traces --min-score ... ` gera uma suíte que o `validate` aceita sem erro.

## Fase 4 — Executar e melhorar

- Executor da suíte contra um agente vivo, via adaptador:
  - função Python (`modulo:funcao`)
  - endpoint HTTP
  - comando de shell
- Experimento = (versão do prompt/código, modelo, dataset). Roda com N repetições, porque a resposta do LLM varia.
- `agent-eval-loop improve`: recebe uma variante de prompt (escrita por você ou pelo agente de código), roda a mesma suíte e mostra o antes × depois por caso, com intervalo de confiança.
- Nunca aplica mudança sozinho. Gera o diff e o relatório. Quem decide é a pessoa.
- `compare-models`: roda as mesmas chamadas gravadas com outros modelos e compara nota, custo e latência.

**Pronto quando:** no agente de exemplo, uma mudança de prompt que corrige um vetor SCOPE aparece no relatório como melhora em SCOPE, sem regressão nos outros vetores.

## Fase 5 — Relatório HTML

- `agent-eval-loop report --html` gera um arquivo estático: visão geral, notas por capacidade, experimentos, diff de casos e traces com falha.
- Abre offline, sem servidor.

**Pronto quando:** o relatório do agente de exemplo abre só com o arquivo, sem rede.

## Fase 6 — Plugin (skills + MCP)

- Servidor MCP via `uvx --from agent-eval-loop[mcp]` (mesmo esquema do `security-pentest-planner`).
- Cada ferramenta declara o custo (`free`, `llm`, `gpu`) e se é destrutiva.
- Skills: `ensuring-tracing`, `building-dataset`, `scoring-runs`, `improving-prompt`, `comparing-models`.
- Testado no Claude Code e no Cursor.

**Pronto quando:** dentro do Claude Code, "instrumente este agente e me diga onde ele mais falha" termina num relatório, só com as tools do MCP.

## Fase 7 — Fine-tune local (opcional)

- Export do dataset aprovado em formato de chat.
- LoRA com MLX no Apple Silicon, em modelo pequeno aberto. Os pesos ficam na máquina.
- Benchmark obrigatório: o modelo treinado roda a mesma suíte da Fase 4 contra o modelo de produção. Se não ganhar, o relatório diz isso.
- Servir local via endpoint compatível com OpenAI (`mlx_lm.server`), para o próprio executor da Fase 4 usar.

**Pronto quando:** um fine-tune do agente de exemplo aparece no `compare-models` ao lado do modelo original, com nota, custo e latência.

---

## Decisões em aberto

- Nome final.
- Idioma dos READMEs e do site (PT+EN, ou só EN como o `agent-eval-planner`).
- Repositório público desde a Fase 0 ou só a partir da Fase 2.
- Agente de exemplo: um novo, mínimo, ou um agente real seu.
