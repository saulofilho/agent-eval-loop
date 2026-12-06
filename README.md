# agent-eval-loop

> Nome provisório. Fase 0 de 7: só a fundação existe. Plano completo em [PLANO.md](PLANO.md).

Ciclo para melhorar agentes de LLM **na sua máquina**: coletar traces → dar nota → montar datasets → rodar a suíte → mudar o prompt → comparar.

Irmã do [`agent-eval-planner`](https://github.com/saulofilho/agent-eval-planner-python), que gera a suíte de avaliação a partir do contrato do agente, mas não a executa. Esta ferramenta faz a execução.

## Também local

Tudo fica numa pasta `.agent-eval-loop/` dentro do projeto: um `config.json` e um banco SQLite. Não precisa de conta nem de serviço externo. A pasta inteira fica fora do git, porque traces podem ter dados pessoais.

## Instalação (desenvolvimento)

```bash
uv sync
uv run agent-eval-loop --version
```

## Uso

```bash
agent-eval-loop init            # cria .agent-eval-loop/ na pasta atual
agent-eval-loop init -n suporte # com nome
agent-eval-loop status          # procura o projeto aqui ou nas pastas acima
```

## O que o banco guarda

| Tabela | O que é |
|---|---|
| `projects` | o projeto |
| `runs` | uma execução do agente, do pedido à resposta entregue |
| `spans` | passos da execução: chamada ao LLM, tool ou passo genérico |
| `scores` | notas por avaliador (checagem determinística, juiz, humano) |
| `datasets`, `dataset_cases` | datasets versionados pelo hash do conteúdo |
| `experiments` | variante de prompt/modelo rodada N vezes num dataset |

A versão do esquema fica em `PRAGMA user_version`. As migrações estão em `src/agent_eval_loop/schema/`. Um banco mais novo que a instalação é recusado.

## Testes

```bash
uv run pytest
```

## Licença

MIT.
