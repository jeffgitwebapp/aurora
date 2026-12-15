# Plano de Implementação — Gestão de Usuários e de Documentos da Base RAG (Aurora v1.2)

> **Status:** G0 em andamento (plano aprovado pela usuária em 15/12/2026; branch `feature/v1.2-gestao-usuarios-documentos` criada a partir da `develop` em `1af5478`).
> **Fonte da verdade desta frente.** As regras do motor de chat continuam em [plano-implementacao-adicionando-agente-aurora.md](./plano-implementacao-adicionando-agente-aurora.md); o que este plano muda nelas está na seção 2.

---

## 0. Como retomar este trabalho em um novo contexto

1. Leia este arquivo inteiro: decisões (seção 1.1), restrições (seção 2), arquitetura (seções 4 e 5), o quadro de fases (seção 6.1) e o registro de execução (seção 9).
2. Leia a skill `.claude/skills/aurora-agente-rag/SKILL.md` para as regras do motor de chat que continuam valendo.
3. Antes de cada fase, **explique o que vai fazer e aguarde a confirmação da usuária**. Commit, push e qualquer mudança na EC2 só com pedido explícito; a publicação acontece só pelo PR `develop → release`, cujo merge é feito pela usuária.

Prompt sugerido para o Claude Code:

> Leia `docs/plano-implementacao-gestao-usuarios-documentos.md`. Estamos na branch `feature/v1.2-gestao-usuarios-documentos`. Continue a partir da próxima fase "Não iniciada" da seção 6.1, respeitando as restrições da seção 2. Antes de implementar, explique o que vai fazer e aguarde minha confirmação.

---

## 1. Pedido (resumo fiel, 15/12/2026)

- Implementar a **gestão de usuários** (área logada com permissões) e a **gestão dos documentos** da base de conhecimento do RAG.
- **Autenticação própria por usuário e senha**, sem login por terceiros. A ideia inicial de login pelo Google foi descartada pela usuária na mesma data.
- Uma **tabela de permissões** com o login e **uma flag por permissão**. Quem autentica acessa a área logada, mas só vê e opera o que suas flags permitem.
- **Curadoria:** envia os documentos, que ficam no banco vetorial, e pode editá-los e excluí-los. Tem acesso à **tela de publicação**.
- **Administrador:** pode tudo. Além das telas de documentos, **gerencia os acessos**: habilita qualquer usuário como administrador, curadoria ou qualquer outro perfil.
- **Front e back** aplicam as permissões e exigem o usuário autenticado.
- **Banco vetorial MongoDB** no mesmo `docker compose` do backend e do frontend. Os dados ficam guardados de forma que possam ser recuperados da EC2 e levados para outra máquina.
- O banco já nasce com a permissão de administrador do usuário **`jjs@cesar.school`**. Ela fica **pendente** até o primeiro acesso e é **ativada** quando ele entra.
- Nome do banco: **`aurora`**. Coleções e atributos **em inglês**.
- Formatos de documento: **PDF, Word, TXT e Markdown**.
- **Vítimas:** podem se cadastrar e recebem o perfil **relatora**, que dá acesso só às funcionalidades de relato e afins. Usam o cadastro por apelido e senha que já existe.
- Seguir os papéis propostos (admin, curadoria, revisão, relatora), registrar as observações da usuária no plano e considerar toda a viabilidade técnica.

### 1.1 Decisões da usuária (15/12/2026)

| # | Decisão |
|---|---|
| GU-01 | **Sem autenticação de terceiros.** Todos entram com login e senha próprios. A equipe usa o **e-mail** como login; a relatora usa o **apelido** (cadastro atual de `contexts/accounts`). |
| GU-02 | **Permissões por flags.** A coleção `permissions` guarda o login, o status e uma flag booleana por permissão (seção 5.2). Os perfis são **modelos de flags**; o admin pode criar outros perfis e ajustar as flags de cada usuário. |
| GU-03 | **Perfis iniciais:** `admin` (todas as flags), `curator` (documentos e publicação), `reviewer` (aprovação do status de revisão) e `reporter` (relatora: só relato e afins). |
| GU-04 | **Primeiro admin:** `jjs@cesar.school` é criado na carga inicial com o perfil `admin`, status `pending` e a **senha padrão `admin`**. No primeiro acesso ele só consegue **trocar a senha**; ao trocar, passa a `active`. A senha nova segue a regra atual (≥ 10 caracteres, com letras e números). A senha `admin` só é aceita nesse primeiro acesso. A variável `AURORA_BOOTSTRAP_ADMIN_PASSWORD` pode substituir o padrão (recomendado na EC2, seção 8). |
| GU-05 | **Novos usuários da equipe** são criados pelo admin (e-mail, perfil ou flags, senha provisória). Status `pending` até a troca obrigatória da senha no primeiro acesso. Não há envio de e-mail. |
| GU-06 | **Relatora:** o cadastro por apelido continua como é (sem e-mail, RNF01) e recebe o perfil `reporter` automaticamente. Diário, plano de segurança e conversas salvas continuam **cifrados com a chave derivada da senha**, agora guardados no Mongo em vez da memória do processo. |
| GU-07 | **MongoDB** no compose, banco `aurora`, nomes em inglês, dados em pasta do host (bind mount) com scripts de backup e restauração para levar a outra máquina. |
| GU-08 | **Documentos** em PDF, Word (`.docx`), TXT e Markdown, com texto extraído, dividido em trechos e transformado em vetores. A base atual de `docs/aurora-base-rag` é importada como carga inicial, mantendo os ids. |

---

## 2. Restrições

### 2.1 Mantidas do plano do agente (v1.2)

Continuam valendo sem mudança: **R-04** (triagem antes de conteúdo, determinística; o LLM não decide risco, escopo nem encaminhamento e não cria fontes), **R-05** (sem trecho acima do limiar → `no_source`, sem chamar o LLM), **R-06** (guardrail de saída *fail-closed*), **R-07** (sem PII nem conteúdo em logs, traces e telemetria; nenhuma persistência do relato do chat), **R-08** (escopo ético), **R-09** (cita-se o texto oficial; telefones e catálogo não vêm da base), **R-10** (`pendente` só em demonstração, com `demo: true`), **R-12** (serviços com nomes de produção, domínio sem FastAPI nem SDK, portas assíncronas) e **R-13** (fase concluída = implementação + testes + commit + publicação + teste humano na AWS). O LLM continua acessado só pela porta `services/language_model` (D-13).

### 2.2 Alteradas por esta frente

| # | Restrição | Origem |
|---|---|---|
| GR-01 | **Exceção a R-01 e R-02 do plano do agente:** esta frente pode criar e alterar o que for preciso no backend e no frontend para a autenticação, as permissões, a área `/admin`, a persistência das contas e a gestão dos documentos. O chat da usuária (`POST /api/chat/messages`) **mantém o contrato HTTP** e o comportamento. | Pedido de 15/12/2026 |
| GR-02 | **Exceção a R-11:** a base vigente deixa de ser só a maior pasta `vX.YY` do repositório. Com `AURORA_KB_SOURCE=mongo`, vale a **versão publicada ativa** no Mongo; com `snapshot` (padrão até a G4), tudo continua como hoje. A pasta `docs/aurora-base-rag` vira a **carga inicial** e a base da avaliação na CI. | Pedido; seção 5.5 |
| GR-03 | **O backend é a autoridade das permissões.** Toda rota protegida confere sessão e flags a cada requisição, lendo do banco; o front só esconde menus e protege rotas para a experiência. Sem flag → `403`; sem sessão → `401`. | Pedido |
| GR-04 | **O front só renderiza.** Textos de erro, avisos e a lista de telas permitidas vêm do backend (regra da usuária, mantida). | Memória do projeto; U-11/U-12 |
| GR-05 | **Área `/admin` sem link a partir da tela das usuárias**, para não prejudicar a camuflagem (RF07). Os títulos da aba seguem neutros. | RF07 |
| GR-06 | **Auditoria só com metadados:** quem, o quê, quando, em qual documento ou usuário, e o resultado. Nunca o conteúdo do documento, a senha ou o corpo da requisição. | RNF06, R-07 |
| GR-07 | **Nada na EC2 sem aprovação explícita.** Volume, variáveis, compose de produção e workflow só na G6, e a publicação só pelo PR `develop → release`. | Regra do projeto |

---

## 3. Estado atual (levantado em 15/12/2026)

- **Contas (`contexts/accounts`):** cadastro e login das relatoras por apelido e senha (scrypt, bloqueio após 5 erros por 60 s, sessão Bearer de 30 min), com diário, plano de segurança, conversas salvas e progresso nos módulos. Conversas, diário e plano são cifrados com AES-GCM, com a chave derivada da senha, que só existe enquanto a sessão está aberta. **Tudo fica em memória** e some quando o processo reinicia. Não há papéis nem administrador.
- **Base de conhecimento:** Markdown com front matter (`id`, `titulo`, `tipo`, `status: pendente|aprovado`, URLs, revisão) e marcadores `<!-- chunk: … -->` em `docs/aurora-base-rag/vX.YY` (hoje `v0.03`, 81 trechos). `scripts/build_knowledge_snapshot.py` gera `knowledge_base/data/knowledge_base.json`, que fica no git e vai na imagem. `engine.py` carrega o snapshot **uma vez, na subida**. A CI falha se o snapshot estiver desatualizado. A busca é BM25 (30 candidatos) com escolha de até 5 trechos pelo LLM (D-12).
- **Infra:** não há banco nem volume. O `docker-compose.prod.yml` tem `backend` e `frontend` (nginx faz o proxy de `/api/`) e um `backend.env` opcional. A EC2 responde só em **HTTP**, no hostname `ec2-3-137-205-13.us-east-2.compute.amazonaws.com`.
- **Dependências do backend:** `anthropic`, `cryptography`, `fastapi`, `google-genai`, `snowballstemmer`, `uvicorn`.
- **Requisitos atendidos por esta frente:** RF05 (admin autenticado com perfil, versionamento, publicação sem interrupção), RF08 (registro do diário no modo logado), RNF04 (metadados de toda fonte), RNF05 (reindexação sem interromper consultas, "alias swap"), RNF06 (auditoria), E11 (painel administrativo) e E13-US2/US5/US6 (versionar a base, atualizá-la sem engenharia, revisão por especialista).

---

## 4. Viabilidade técnica

| # | Ponto | Conclusão |
|---|---|---|
| V-01 | **Busca vetorial no Mongo instalado na própria máquina.** O `$vectorSearch` depende do processo `mongot`, que não vem no `mongod` comum. | Duas opções: (a) imagem **`mongodb/mongodb-atlas-local`**, que já traz `mongod` + `mongot` num container; a MongoDB a indica para desenvolvimento e teste, o que atende a fase de demonstração; (b) **Community Edition 8.2+** com `mongot` em container separado (era prévia pública no fim de 2025; conferir o estado atual na G1). Recomendação: (a) agora, com a troca para (b) registrada como ponto de atenção antes de uso real. **Decisão aberta GD-02.** |
| V-02 | **Memória da EC2.** `mongod` + `mongot` + backend + nginx. | Estimar ~4 GB de RAM no total; uma instância com 1 GB não comporta. **Decisão aberta GD-01** (tipo da instância). |
| V-03 | **Vetores (embeddings).** A Anthropic não oferece modelo de embeddings. | Porta nova **`EmbeddingModel`**, no mesmo padrão da `LanguageModel`, com o adaptador **Gemini `gemini-embedding-001`** como padrão (já há `google-genai`; os textos da base são públicos, compatíveis com o plano gratuito) e **Voyage AI** como opção futura. O modelo e a dimensão ficam gravados na versão da base: trocar de modelo exige revetorizar e publicar uma versão nova. **Decisão aberta GD-02.** |
| V-04 | **Qualidade da recuperação.** Trocar o BM25 por busca só vetorial pode piorar termos jurídicos exatos ("art. 147-B"). | **Busca híbrida:** `$vectorSearch` + BM25 (o atual, sobre os trechos da versão ativa) unidos por *reciprocal rank fusion* → até 30 candidatos → o **seletor por LLM** que já existe (D-12) escolhe até 5 ou nenhum. As garantias de `no_source`, guardrail e citação ficam iguais. Medir com o dataset de `evals/v1_2` antes de ligar (G4). |
| V-05 | **Documentos fora do formato Aurora.** PDF, Word e TXT não têm front matter nem marcadores de trecho, e o RNF04 exige metadados de toda fonte. | O envio traz um **formulário de metadados** obrigatório (título, tipo, órgão/autoria, ano, URL ou referência, versão do documento). O Markdown no formato Aurora continua usando o parser atual (`ingestion.py`), com os metadados vindo do front matter. Para os demais, o texto é dividido por títulos ou páginas em trechos de ~1.000 caracteres com sobreposição. Extração: `pypdf` (PDF com texto; **PDF escaneado sem OCR fica fora**), `python-docx` (`.docx`; o `.doc` antigo fica fora), UTF-8 para TXT. |
| V-06 | **Citação do texto oficial (R-09).** | Trechos de PDF/Word/TXT são citáveis como "texto da fonte". O tipo informado no formulário define o `citable_kind`; `catalogo` e trechos marcados como internos não são pesquisáveis, como hoje. |
| V-07 | **Senha padrão `admin` (GU-04).** Enquanto não for trocada, qualquer pessoa que saiba o e-mail pode entrar primeiro e tomar a conta; na EC2 o site está aberto e só em HTTP. | Aceito pela usuária. Mitigações: a variável `AURORA_BOOTSTRAP_ADMIN_PASSWORD` substitui o padrão; a sessão com senha provisória só permite trocar a senha; recomenda-se entrar e trocar logo após o deploy. |
| V-08 | **HTTP na EC2.** Senhas da equipe e das relatoras passariam pela rede em texto aberto. | Não bloqueia a entrega, mas é **recomendado HTTPS** antes de dados reais (domínio + Elastic IP + certificado, por exemplo um container Caddy). Registrado na G6 como recomendação. |
| V-09 | **Contas das relatoras passam a persistir.** Antes sumiam ao reiniciar. | Os registros continuam cifrados com a chave derivada da senha: o banco guarda só texto cifrado, sal e hash. As **sessões continuam em memória** do processo, porque a chave de cifra não pode ir para o banco; reiniciar o backend encerra as sessões. Isso exige uma instância única do backend, o que já é o caso. Revisão de LGPD antes de uso real (R-14). |
| V-10 | **Publicação sem interromper o chat (RNF05).** | Cada publicação cria uma `kb_version` imutável. O ponteiro `active` numa coleção é trocado de forma atômica, e o backend recarrega o índice BM25 em memória quando percebe a troca (consulta periódica de poucos segundos ou aviso na própria requisição de publicação). As consultas em andamento usam a versão anterior até o fim. Reverter = reativar uma versão anterior. |
| V-11 | **CI e avaliação.** A CI não tem Mongo nem chave de embeddings. | Testes unitários usam adaptadores em memória pelas portas (R-12). Testes de integração com Mongo real ficam marcados e rodam num *service container* da CI (G1). O gate do snapshot e a avaliação `eval-v1-2.yml` continuam sobre a base do repositório. |
| V-12 | **Upload malicioso.** | Limite de tamanho (20 MB por arquivo), extensão e tipo conferidos pelo conteúdo (assinatura do PDF e do ZIP do `.docx`), sem executar macros, extração com tempo limite, nome do arquivo nunca usado como caminho. O arquivo original fica no GridFS só para auditoria e download por quem tem a flag. |

---

## 5. Arquitetura proposta

### 5.1 Contextos e portas (VSA + DDD, como o resto do backend)

```text
src/backend/src/aurora_backend/
  shared/persistence/mongo.py          # cliente assíncrono (PyMongo AsyncMongoClient), índices, carga inicial
  contexts/access/                     # NOVO: autenticação da equipe, perfis, permissões, auditoria
    features/login/ logout/ me/ change_password/
    features/manage_users/ manage_profiles/ audit_log/
    services/access/      (port.py, service.py, models.py, mongo_repository.py, memory_repository.py)
    services/audit/       (port.py, service.py)
    guards.py             # dependência FastAPI: require_session(), require_flag("manage_documents")
  contexts/accounts/                   # relatora: mantém rotas e contrato; repositório passa a Mongo
  contexts/knowledge_admin/            # NOVO: documentos e publicação
    features/upload_document/ list_documents/ edit_document/ delete_document/
    features/review_document/ publish_version/ list_versions/ activate_version/
    services/extraction/  (pdf.py, docx.py, txt.py, markdown_aurora.py)
    services/chunking/
    services/documents/   (port.py, service.py, mongo_repository.py)
  contexts/conversation/services/
    embedding_model/      # NOVO: port.py, gemini.py, factory.py (mesmo padrão da language_model)
    knowledge_base/       # ganha a fonte Mongo + busca híbrida, sem mudar a porta KnowledgeRetriever
```

O domínio não importa FastAPI, PyMongo nem SDKs: o acesso ao banco fica nos `mongo_repository.py`, atrás de portas, com versões em memória para os testes.

### 5.2 Banco `aurora` (coleções e atributos em inglês)

| Coleção | Atributos principais | Índices |
|---|---|---|
| `users` | `_id`, `login` (e-mail da equipe ou apelido da relatora, minúsculo), `kind` (`staff`/`reporter`), `password_hash`, `password_salt`, `encryption_salt` (relatora), `must_change_password`, `failed_attempts`, `locked_until`, `created_at`, `created_by` | `login` único |
| `permissions` | `_id`, `login`, `user_id`, `profile`, `status` (`pending`/`active`/`disabled`), `flags` {`manage_access`, `manage_documents`, `review_documents`, `publish_documents`, `view_audit_log`, `report`}, `activated_at`, `updated_at`, `updated_by` | `login` único |
| `profiles` | `_id` (`admin`, `curator`, `reviewer`, `reporter`, outros criados pelo admin), `name`, `flags`, `builtin` | — |
| `reporter_records` | `user_id`, `kind` (`conversation`/`journal`/`safety_plan`/`module_progress`), `record_id`, `nonce`, `ciphertext`, `saved_at`, `message_count` | `user_id` + `kind` |
| `documents` | `_id`, `source_id` (id estável, ex.: `lei-14188-2021`), `title`, `type`, `publisher`, `year`, `url`, `document_version`, `format` (`pdf`/`docx`/`txt`/`md`), `file_id` (GridFS), `review_status` (`pending`/`approved`), `reviewed_by`, `reviewed_at`, `state` (`draft`/`published`/`removed`), `created_by`, `updated_at` | `source_id` |
| `chunks` | `_id` (id do trecho, ex.: `lei-14188-2021#sinal-vermelho`), `document_id`, `kb_version`, `heading`, `locator`, `text`, `citable_kind`, `internal`, `embedding` (vetor), `embedding_model` | `kb_version`; índice vetorial `chunks_vector` (filtro por `kb_version`) |
| `kb_versions` | `_id` (`v0.04`, …), `parent`, `document_ids`, `chunk_count`, `embedding_model`, `embedding_dimensions`, `source_hash`, `published_by`, `published_at`, `active` | `active` (um só `true`) |
| `audit_log` | `at`, `actor_id`, `action`, `target_type`, `target_id`, `outcome` | `at` |
| GridFS `document_files` | arquivo original do envio | — |

**Carga inicial (idempotente, na subida e por script):** perfis padrão; usuário e permissão de `jjs@cesar.school` (`admin`, `pending`, senha `admin` ou `AURORA_BOOTSTRAP_ADMIN_PASSWORD`, `must_change_password: true`); se não houver `kb_versions`, importa a maior pasta de `docs/aurora-base-rag` como primeira versão ativa, mantendo os ids dos trechos.

### 5.3 Perfis e flags

| Flag | Libera | admin | curator | reviewer | reporter |
|---|---|:-:|:-:|:-:|:-:|
| `manage_access` | usuários, perfis e flags | ✓ | | | |
| `manage_documents` | enviar, editar e remover documentos em rascunho | ✓ | ✓ | | |
| `review_documents` | mudar `review_status` para `approved` | ✓ | | ✓ | |
| `publish_documents` | tela de publicação: publicar versão, reativar versão anterior | ✓ | ✓ | | |
| `view_audit_log` | consultar a auditoria | ✓ | | | |
| `report` | diário, plano de segurança, conversas salvas, progresso nos módulos | | | | ✓ |

O admin pode criar perfis novos e mudar as flags de qualquer usuário, inclusive tornar outro usuário admin. Proteção: **o último admin ativo não pode perder `manage_access`** nem ser desativado. O chat, o questionário, os módulos e o guia continuam **abertos sem login**, como hoje.

### 5.4 Rotas (resumo)

| Rota | Permissão |
|---|---|
| `POST /api/access/login`, `POST /api/access/logout`, `GET /api/access/me` (login, perfil, flags, telas permitidas e textos) | sessão (exceto login) |
| `POST /api/access/password` (troca obrigatória ou voluntária) | sessão, inclusive a provisória |
| `GET/POST/PATCH /api/access/users`, `GET/POST/PATCH /api/access/profiles` | `manage_access` |
| `GET /api/access/audit-log` | `view_audit_log` |
| `GET/POST /api/knowledge/documents` (envio multipart), `GET/PATCH/DELETE /api/knowledge/documents/{id}` | `manage_documents` (leitura também para `review_documents` e `publish_documents`) |
| `POST /api/knowledge/documents/{id}/review` | `review_documents` |
| `GET /api/knowledge/versions`, `POST /api/knowledge/versions` (publicar), `POST /api/knowledge/versions/{v}/activate` | `publish_documents` |
| Rotas atuais de `/api/accounts/*` (relatora) | mantêm o contrato; passam a exigir a flag `report` |

Sessão: token opaco em `Authorization: Bearer`, guardado no front só em memória, como hoje; expiração de 30 min; sessões em memória do processo (V-09). Mudança de flag ou desativação vale **na próxima requisição**, porque as flags são lidas do banco a cada chamada.

### 5.5 Recuperação com a base no Mongo

- `AURORA_KB_SOURCE=snapshot|mongo` (padrão `snapshot` até a G4): o motor `base`/`llm` lê o snapshot do repositório ou a versão ativa do Mongo. Os motores `fixtures`, `base` e `llm` (U-07) continuam.
- Fluxo com `mongo`: triagem → limite de escopo → `$vectorSearch` (filtrado pela versão ativa) + BM25 em memória da mesma versão → fusão → até 30 candidatos → `LanguageModelChunkSelector` → `GroundedAnswerService` → `AnswerGuardrailService`. Sem candidato escolhido → `no_source` sem gerar texto.
- O texto da mensagem da usuária é vetorizado para a busca (chamada ao provedor de embeddings). Isso entra na mesma regra do LLM: plano gratuito → só dados sintéticos (D-13); falha do provedor → `503` (*fail-closed*).

### 5.6 Frontend

- Área **`/admin`** (React, mesma aplicação): `/admin/entrar`, `/admin/trocar-senha`, `/admin/documentos`, `/admin/publicacao`, `/admin/acessos`, `/admin/auditoria`.
- O menu e as rotas vêm de `GET /api/access/me`; rota sem permissão mostra o texto devolvido pelo backend. Nenhuma regra de permissão vive só no front (GR-03).
- A relatora continua entrando pela tela de conta atual; nada muda na experiência dela além de os dados sobreviverem ao reinício.
- Sem link para `/admin` nas telas das usuárias (GR-05).

### 5.7 Docker Compose e portabilidade dos dados

- Serviço `mongo` (imagem conforme GD-02) com usuário root por variável (`MONGODB_INITDB_ROOT_USERNAME`/`PASSWORD`) e um usuário da aplicação só com acesso ao banco `aurora`. **Sem porta exposta** em produção; o backend conecta por `AURORA_MONGODB_URI` na rede interna do compose.
- Dados em **bind mount**: `./data/mongo` no ambiente local (no `.gitignore`) e `/opt/aurora/data/mongo` na EC2.
- Scripts `scripts/mongo-backup.sh` (`mongodump --archive --gzip` para `/opt/aurora/backups`) e `scripts/mongo-restore.sh`. Para migrar de máquina: backup → copiar o arquivo → restore. Também é possível copiar a pasta com o container parado.
- `backend` com `depends_on: mongo (service_healthy)`.

---

## 6. Fases

### 6.1 Quadro

| Ordem | ID | Fase | Depende de | Status |
|---:|---|---|---|---|
| 0 | G0 | Plano e branch | — | **Em andamento** (branch criada; plano escrito, sem commit) |
| 1 | G1 | Mongo no compose local, volume, cliente e índices, carga inicial, backup/restauração, testes de integração na CI | G0, GD-02 | Não iniciada |
| 2 | G2 | Acesso: login da equipe, troca obrigatória da senha, `permissions`/`profiles`, guardas por flag, gestão de usuários, auditoria; relatora no Mongo com a flag `report` | G1 | Não iniciada |
| 3 | G3 | Documentos: envio nos 4 formatos com metadados, extração, divisão em trechos, vetores (porta `EmbeddingModel`), edição, remoção, revisão, publicação de versão com troca atômica, reativação, importação da base atual | G2 | Não iniciada |
| 4 | G4 | Chat lendo a versão ativa do Mongo (busca híbrida + seletor), `AURORA_KB_SOURCE`, medição com o dataset de `evals/v1_2` comparada ao BM25 atual | G3 | Não iniciada |
| 5 | G5 | Front: área `/admin` (entrar, trocar senha, documentos, publicação, acessos, auditoria) com rotas protegidas | G2 (telas de acesso), G3 (telas de documentos) | Não iniciada |
| 6 | G6 | AWS: compose de produção com `mongo`, `/opt/aurora/data`, variáveis no `backend.env`, workflow; recomendação de HTTPS. **Só com aprovação explícita**, pelo PR `develop → release`; teste humano na AWS | G4, G5, GD-01 | Não iniciada |

### 6.2 Critério de conclusão

O mesmo do plano do agente (R-13): implementação + testes + commit + publicação + teste humano na AWS. Ao fim de cada fase que mexe em código, rodar a validação da skill (`pytest`, `ruff check`, `ruff format --check`, `compileall`; `npm run check` e `npm run build` quando tocar o front) e registrar na seção 9.

### 6.3 Testes previstos por fase

- **G1:** carga inicial idempotente; índices criados; backup e restauração de um banco de teste.
- **G2:** login, bloqueio, senha provisória só permite trocar a senha, `pending → active`; `401`/`403` por rota e por flag; mudança de flag vale na requisição seguinte; último admin protegido; auditoria sem conteúdo; relatora com dados cifrados no banco (o banco não tem texto em claro).
- **G3:** cada formato com arquivo de exemplo sintético; arquivo inválido ou falso recusado; metadados obrigatórios; documento Aurora mantém os ids; publicação cria versão imutável; troca atômica sob consultas concorrentes; reativação de versão anterior.
- **G4:** a resposta do chat não muda de contrato; `no_source` sem chamada ao LLM; falha de embeddings → `503`; recall comparado ao BM25 no dataset.
- **G5:** navegação por perfil (admin, curadoria, revisão, relatora, sem permissão), em 320 px e com teclado.

---

## 7. Decisões abertas

| ID | Decisão | Recomendação | Bloqueia | Status |
|---|---|---|---|---|
| GD-01 | Tipo e memória da instância EC2 | ≥ 4 GB de RAM para `mongod` + `mongot` + backend + nginx | G6 | Aberta |
| GD-02 | Imagem do Mongo com busca vetorial e provedor de embeddings | `mongodb/mongodb-atlas-local` na demonstração; `gemini-embedding-001` pela porta `EmbeddingModel` | G1, G3 | Aberta |
| GD-03 | HTTPS na EC2 (domínio, Elastic IP, certificado) | Recomendado antes de dados reais; não bloqueia a demonstração | — | Aberta |
| GD-04 | Exigir `approved` para publicar ou só para uso real | Em demonstração, publicar com `pending` marcado como `demo: true` (R-10); exigir `approved` antes de uso real | G3 | Aberta |

---

## 8. Riscos

| Risco | Mitigação |
|---|---|
| Conta admin tomada antes da troca da senha padrão (V-07) | `AURORA_BOOTSTRAP_ADMIN_PASSWORD` na EC2; trocar a senha logo após o deploy; sessão provisória restrita |
| Senhas em HTTP na EC2 (V-08) | HTTPS antes de dados reais (GD-03) |
| Imagem `atlas-local` não indicada para produção (V-01) | Ponto de atenção registrado; migrar para Community + `mongot` antes de uso real |
| Busca vetorial pior que o BM25 em termos jurídicos (V-04) | Busca híbrida e medição no dataset antes de ligar (G4) |
| Memória insuficiente na EC2 (V-02) | Confirmar GD-01 antes da G6 |
| Dados das relatoras agora persistem (V-09) | Cifra com chave derivada da senha; revisão de LGPD antes de uso real (R-14) |
| Perda de dados do Mongo | Bind mount + `mongodump` agendável; restauração testada na G1 |
| Documento enviado com conteúdo não confiável que tenta instruir o LLM | O conteúdo só entra como trecho citável, já tratado pelo prompt versionado e pelo guardrail de saída; revisão humana (`review_documents`) antes de uso real |

---

## 9. Registro de execução

| Data | Fase | O que foi feito | Evidência | Responsável |
|---|---|---|---|---|
| 15/12/2026 | G0 | Levantamento do estado atual (backend, frontend, base, plano do agente, requisitos, skill). Proposta de escopo apresentada e ajustada pela usuária: login pelo Google descartado (GU-01), perfis e flags (GU-02/GU-03), admin `jjs@cesar.school` com senha padrão `admin` e troca obrigatória (GU-04), MongoDB vetorial no compose com dados portáveis (GU-07), quatro formatos de documento (GU-08), relatora com o cadastro atual (GU-06). Branch `feature/v1.2-gestao-usuarios-documentos` criada a partir da `develop` (`1af5478`); este plano escrito | Este arquivo (sem commit) | Claude Code + usuária |
