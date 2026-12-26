# Plano de Implementação — Gestão de Usuários e de Documentos da Base RAG (Aurora v1.2)

> **Status:** G0 concluída; G1 implementada, validada e commitada (`2c97a97`, enviada ao `origin`); G2 implementada, validada e commitada (`12cb5dc`, enviada ao `origin`); G3 implementada, validada e commitada (`232a553`, enviada ao `origin`); G4 implementada, validada e commitada (`e75a3fd`, enviada ao `origin`); G5 implementada, validada e commitada (`3114460`, enviada ao `origin`); **G6 em andamento** (na branch atual; deploy pelo **Run workflow** desta branch, disparado pela usuária). Branch `feature/v1.2-gestao-usuarios-documentos`, criada a partir da `develop` em `1af5478`.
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
| GU-09 | **Mongo + Chroma com `intfloat/multilingual-e5-small`** (resolve GD-02, 15/12/2026; **o Chroma foi trocado pelo Mongo na GU-10**). O MongoDB Community guarda usuários, permissões, documentos, trechos, versões e auditoria; o **ChromaDB** guarda os vetores. Os vetores são gerados **localmente, no backend**, sem API nem custo, e o texto da usuária não sai do servidor para a busca. A usuária sugeriu `sentence-transformers` + `chromadb` com `paraphrase-multilingual-MiniLM-L12-v2`; o modelo foi trocado pelo `multilingual-e5-small` porque o MiniLM lê só 128 tokens e cortaria os trechos da base. A usuária aprovou seguir com as otimizações da seção 5.8. |
| GU-10 | **Vetores no Mongo, sem ChromaDB** (26/12/2026; substitui a parte do Chroma na GU-09). Os vetores ficam em `chunk_vectors` e `vector_collections`, no mesmo banco `aurora`, e o backend calcula a semelhança (cosseno exato, `numpy`) com a matriz da coleção em memória. O modelo `multilingual-e5-small` e a busca híbrida não mudam. Motivo: um serviço a menos para subir, atualizar e copiar, e backup único. Não resolve a memória da EC2, que é quase toda do modelo. |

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
| GR-05 | **Área `/admin` com um único link discreto (“Equipe”) no rodapé da página inicial**, no mesmo estilo de “Privacidade” e “Contatos úteis”; nenhum outro link nas telas das usuárias. Os títulos da aba seguem neutros. Alterada a pedido da usuária em 15/12/2026 (antes: nenhum link), aceitando que quem olhar a tela veja que existe uma área da equipe | RF07 |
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
| V-01 | **Banco vetorial.** A busca vetorial do próprio Mongo (`$vectorSearch`) exige o processo `mongot` rodando ao lado do banco. **Correção (26/12/2026):** ele estava em prévia no Community quando a GU-09 foi decidida, segundo este plano, mas é estável (GA) desde 30/06/2026. | **Resolvido (GU-10):** MongoDB **Community** comum, sem `mongot`, para os dados e os vetores; a semelhança é calculada no backend. Os vetores são um **índice derivado**: podem ser refeitos a partir dos trechos (na subida, se faltarem, ou por `scripts/rebuild_vector_index.py`). O `mongot` foi dispensado porque seria mais um processo, com memória própria, para uma base de centenas de vetores. Reavaliar se passar de centenas de milhares. |
| V-02 | **Memória da EC2.** `mongod` + backend com o modelo + nginx. | Estimativa: Mongo 0,5–1 GB, backend com o `multilingual-e5-small` ~0,5–0,8 GB → **~2 GB no total** (medido no compose de produção local: ~1,2 GB); uma instância com 1 GB não comporta. **Confirmado em 26/12/2026:** a EC2 atual tem 913 MB (GD-01 reaberta). |
| V-03 | **Vetores (embeddings).** A Anthropic não oferece modelo de embeddings, e um provedor externo receberia o texto da usuária. | **Resolvido (GU-09):** modelo local **`intfloat/multilingual-e5-small`** (384 dimensões, 512 tokens, português, CPU), atrás de uma porta nova **`EmbeddingModel`** no mesmo padrão da `LanguageModel`. O modelo, a revisão e a dimensão ficam gravados na versão da base: trocar de modelo exige revetorizar e publicar uma versão nova. Otimizações na seção 5.8. |
| V-04 | **Qualidade da recuperação.** Trocar o BM25 por busca só vetorial pode piorar termos jurídicos exatos ("art. 147-B"). | **Busca híbrida:** busca vetorial + BM25 (o atual, sobre os trechos da versão ativa) unidos por *reciprocal rank fusion* → até 30 candidatos → o **seletor por LLM** que já existe (D-12) escolhe até 5 ou nenhum. As garantias de `no_source`, guardrail e citação ficam iguais. Medir com o dataset de `evals/v1_2` antes de ligar (G4). |
| V-05 | **Documentos fora do formato Aurora.** PDF, Word e TXT não têm front matter nem marcadores de trecho, e o RNF04 exige metadados de toda fonte. | O envio traz um **formulário de metadados** obrigatório (título, tipo, órgão/autoria, ano, URL ou referência, versão do documento). O Markdown no formato Aurora continua usando o parser atual (`ingestion.py`), com os metadados vindo do front matter. Para os demais, o texto é dividido por títulos ou páginas em trechos de ~1.000 caracteres com sobreposição. Extração: `pypdf` (PDF com texto; **PDF escaneado sem OCR fica fora**), `python-docx` (`.docx`; o `.doc` antigo fica fora), UTF-8 para TXT. |
| V-06 | **Citação do texto oficial (R-09).** | Trechos de PDF/Word/TXT são citáveis como "texto da fonte". O tipo informado no formulário define o `citable_kind`; `catalogo` e trechos marcados como internos não são pesquisáveis, como hoje. |
| V-07 | **Senha padrão `admin` (GU-04).** Enquanto não for trocada, qualquer pessoa que saiba o e-mail pode entrar primeiro e tomar a conta; na EC2 o site está aberto e só em HTTP. | Aceito pela usuária. Mitigações: a variável `AURORA_BOOTSTRAP_ADMIN_PASSWORD` substitui o padrão; a sessão com senha provisória só permite trocar a senha; recomenda-se entrar e trocar logo após o deploy. |
| V-08 | **HTTP na EC2.** Senhas da equipe e das relatoras passam pela rede em texto aberto. | **Risco aceito pela usuária para a demonstração (GD-03).** HTTPS (domínio + Elastic IP + certificado, por exemplo um container Caddy) volta a ser avaliado antes de dados reais. |
| V-09 | **Contas das relatoras passam a persistir.** Antes sumiam ao reiniciar. | Os registros continuam cifrados com a chave derivada da senha: o banco guarda só texto cifrado, sal e hash. As **sessões continuam em memória** do processo, porque a chave de cifra não pode ir para o banco; reiniciar o backend encerra as sessões. Isso exige uma instância única do backend, o que já é o caso. Revisão de LGPD antes de uso real (R-14). |
| V-10 | **Publicação sem interromper o chat (RNF05).** | Cada publicação cria uma `kb_version` imutável. O ponteiro `active` numa coleção é trocado de forma atômica, e o backend recarrega o índice BM25 em memória quando percebe a troca (consulta periódica de poucos segundos ou aviso na própria requisição de publicação). As consultas em andamento usam a versão anterior até o fim. Reverter = reativar uma versão anterior. |
| V-11 | **CI e avaliação.** A CI de testes unitários não tem Mongo e não deve baixar o modelo em todo teste. | Testes unitários usam adaptadores em memória pelas portas (R-12), inclusive um `EmbeddingModel` falso e determinístico. Testes de integração com Mongo e o modelo real ficam marcados e rodam com *service containers* da CI, com o modelo em cache (G1). O gate do snapshot e a avaliação `eval-v1-2.yml` continuam sobre a base do repositório. |
| V-12 | **Upload malicioso.** | Limite de tamanho (20 MB por arquivo), extensão e tipo conferidos pelo conteúdo (assinatura do PDF e do ZIP do `.docx`), sem executar macros, extração com tempo limite, nome do arquivo nunca usado como caminho. O arquivo original fica no GridFS só para auditoria e download por quem tem a flag. |

---

## 5. Arquitetura proposta

### 5.1 Contextos e portas (VSA + DDD, como o resto do backend)

```text
src/backend/src/aurora_backend/
  shared/persistence/mongo.py          # cliente assíncrono (PyMongo AsyncMongoClient), índices, carga inicial
  shared/persistence/vector_index/     # porta VectorIndex + adaptador Mongo (cosseno no backend) + versão em memória
  lifespan.py                          # subida/desligamento: Mongo (AURORA_MONGODB_URI) e, com ele, a busca vetorial
  shared/security/passwords.py         # scrypt e política de senha (equipe e relatora)
  contexts/access/                     # NOVO (G2): autenticação da equipe, perfis, permissões, auditoria
    features/staff_session/            # login, me, logout, troca de senha
    features/manage_access/            # usuários, perfis, flags, nova senha provisória
    features/audit_log/                # consulta da auditoria
    features/guards.py                 # require_session(), require_flag(Flag.MANAGE_DOCUMENTS, ...)
    features/dependencies.py           # serviço e token Bearer
    services/access/      (models, port, memory_repository, mongo_repository, bootstrap, service, administration)
    services/audit/       (models, port, memory, mongo, service)
  contexts/accounts/                   # relatora: mantém rotas e contrato; usuário no acesso + `reporter_records`
  contexts/knowledge_admin/            # NOVO: documentos e publicação
    features/manage_documents/         # envio, lista, detalhe, edição, remoção, reprocessar, download, revisão
    features/manage_versions/          # versões: listar, publicar, ativar
    features/dependencies.py           # serviços em app.state (503 sem busca vetorial)
    services/documents/   (models, port, memory_repository, mongo_repository com GridFS, management)
    services/extraction/  (files: conferência; extractors: PDF/Word/Markdown/TXT; chunking; runner: processo separado)
    services/processing/  (service: extração + vetores em kb_draft; queue: fila em segundo plano)
    services/versions/    (service: publicação e ativação; seed: importação inicial; rebuild: recriar os vetores)
  contexts/conversation/services/
    embedding_model/      # NOVO: port.py, local_e5.py (multilingual-e5-small), factory.py
    knowledge_base/       # ganha a fonte Mongo + busca híbrida, sem mudar a porta KnowledgeRetriever
```

O domínio não importa FastAPI, PyMongo nem bibliotecas de modelo: o acesso ao banco fica nos `mongo_repository.py`, atrás de portas, com versões em memória para os testes.

### 5.2 Banco `aurora` (coleções e atributos em inglês)

| Coleção | Atributos principais | Índices |
|---|---|---|
| `users` | `_id`, `login` (e-mail da equipe ou apelido da relatora, minúsculo), `kind` (`staff`/`reporter`), `password_hash`, `password_salt`, `encryption_salt` (relatora), `must_change_password`, `failed_attempts`, `locked_until`, `created_at`, `created_by` | `login` único |
| `permissions` | `_id`, `login`, `user_id`, `profile`, `status` (`pending`/`active`/`disabled`), `flags` {`manage_access`, `manage_documents`, `review_documents`, `publish_documents`, `view_audit_log`, `report`}, `activated_at`, `updated_at`, `updated_by` | `login` único |
| `profiles` | `_id` (`admin`, `curator`, `reviewer`, `reporter`, outros criados pelo admin), `name`, `flags`, `builtin` | — |
| `reporter_records` | `user_id`, `kind` (`conversation`/`journal`/`safety_plan`/`module_progress`), `record_id`, `nonce`, `ciphertext`, `saved_at`, `message_count` | `user_id` + `kind` |
| `documents` | `_id`, `source_id` (id estável, ex.: `lei-14188-2021`), `title`, `type` (os `kind` da base: `legislacao`, `jurisprudencia`, `guia-oficial`, `dados`, …), `publisher`, `year`, `url`, `document_version`, `internal`, `format` (`pdf`/`docx`/`txt`/`md`), `file_id` (GridFS), `file_name` (só exibição), `file_size`, `file_sha256`, `state` (`processing`/`draft`/`failed`/`removed`), `failure_reason`, `review_status` (`pending`/`approved`/`changes_requested`), `review_note`, `reviewed_by`, `reviewed_at`, `revision`, `created_by`, `created_at`, `updated_by`, `updated_at` | `source_id` único |
| `chunks` | `_id` (`<escopo>:<id do trecho>`), `kb_version` (`draft` ou o id da versão), `document_id`, `content_hash`, e **todos os campos do `KnowledgeChunk` do chat** (`chunk_id`, `doc_id`, `kind`, `title`, `section`, `locator`, `citable_text`, `citable_kind`, `plain_summary`, `scope_notes`, `topics`, `test_questions`, `url`, `version`, `publisher`, `status`, `internal`), para a G4 trocar a fonte sem mudar o chat | `kb_version`; `document_id`; `content_hash` |
| `kb_versions` | `_id` (`v0.04`, …), `parent`, `document_ids`, `chunk_count`, `embedding_model`, `embedding_revision`, `embedding_dimensions`, `vector_collection` (ex.: `kb_v0_04`), `source_hash`, `published_by`, `published_at`, `demo` | — |
| `kb_state` | um só documento `_id: "active"` com `version_id`, `activated_by`, `activated_at`: o **ponteiro da versão ativa**, trocado com uma escrita só (V-10). Substitui o índice parcial `active` da G1, porque o Mongo standalone não tem transação para trocar dois documentos | — |
| `audit_log` | `at`, `actor_id`, `action`, `target_type`, `target_id`, `outcome` | `at` |
| GridFS `document_files` | arquivo original do envio | — |

**Vetores (GU-10):** um grupo por versão publicada (`kb_v0_04`, …) e um do rascunho (`kb_draft`). `chunk_vectors` tem um registro por vetor (`collection`, `record_id`, `vector` binário `float32`, `metadata` mínimo); `vector_collections`, um por grupo (`dimensions`, `stamp`, trocado a cada escrita para o backend recarregar a matriz). O texto fica em `chunks`; os vetores não são fonte da verdade.

**Carga inicial (idempotente, na subida e por script):** perfis padrão; usuário e permissão de `jjs@cesar.school` (`admin`, `pending`, senha `admin` ou `AURORA_BOOTSTRAP_ADMIN_PASSWORD`, `must_change_password: true`); se não houver `kb_versions` (e nenhum documento enviado pela equipe), importa a base empacotada com o snapshot (`knowledge_base_sources.json`, os Markdown da maior pasta de `docs/aurora-base-rag`, hoje v0.03, gerado pelo mesmo `build_knowledge_snapshot.py` e conferido pela CI) como documentos do rascunho (revisão `pending`, `created_by` vazio, original no GridFS) e publica a `v0.03` como **demonstração** ativa, com os trechos `pendente` e os mesmos ids (GD-04). Roda uma vez; se a subida cair no meio, a próxima continua. `AURORA_KB_SEED=0` desliga. Na primeira subida leva ~32 s localmente (165 vetores), por isso o `start_period` do backend no compose subiu para 180 s. **Reconstrução:** `scripts/rebuild_vector_index.py` (copiado na imagem; `docker compose exec backend python scripts/rebuild_vector_index.py [--scope v0.03]`) recria `kb_draft` e as coleções das versões a partir dos trechos no Mongo, pulando versão feita com outro modelo.

### 5.3 Perfis e flags

| Flag | Libera | admin | curator | reviewer | reporter |
|---|---|:-:|:-:|:-:|:-:|
| `manage_access` | usuários, perfis e flags | ✓ | | | |
| `manage_documents` | enviar, editar e remover documentos em rascunho | ✓ | ✓ | | |
| `review_documents` | mudar `review_status` para `approved` | ✓ | | ✓ | |
| `publish_documents` | tela de publicação: publicar versão (só com todos os documentos `approved`, GD-04), reativar versão anterior | ✓ | ✓ | | |
| `view_audit_log` | consultar a auditoria | ✓ | | | |
| `report` | diário, plano de segurança, conversas salvas, progresso nos módulos | | | | ✓ |

O admin pode criar perfis novos e mudar as flags de qualquer usuário, inclusive tornar outro usuário admin. Proteção: **o último admin ativo não pode perder `manage_access`** nem ser desativado. O chat, o questionário, os módulos e o guia continuam **abertos sem login**, como hoje.

### 5.4 Rotas (resumo)

| Rota | Permissão |
|---|---|
| `POST /api/access/login`, `POST /api/access/logout`, `GET /api/access/me` (login, perfil, flags, telas permitidas e textos) | sessão (exceto login) |
| `POST /api/access/password` (troca obrigatória ou voluntária) | sessão, inclusive a provisória |
| `GET/POST/PATCH /api/access/users`, `POST /api/access/users/{id}/reset-password`, `GET/POST/PATCH /api/access/profiles` | `manage_access` |
| `GET /api/access/audit-log` | `view_audit_log` |
| `GET/POST /api/knowledge/documents` (envio multipart), `GET/PATCH/DELETE /api/knowledge/documents/{id}` (detalhe com os trechos do rascunho; PATCH multipart com metadados e/ou arquivo novo), `POST /api/knowledge/documents/{id}/reprocess` (só com falha), `GET /api/knowledge/documents/{id}/file` (original, como anexo) | `manage_documents` (leitura, detalhe e download também para `review_documents` e `publish_documents`). Sem busca vetorial ligada → `503`. O nginx do front aceita até 21 MB só nessas rotas |
| `POST /api/knowledge/documents/{id}/review` (`{decision, revision, note}`, com `decision` = `approved` ou `changes_requested`: só documento em `draft` e na `revision` aberta; pedir alterações exige observação, que não vai para a auditoria; quem enviou pode aprovar, marcado como `self_review`) | `review_documents` |
| `GET /api/knowledge/versions` (versões, a ativa e se o rascunho pode ser publicado, com o que falta), `POST /api/knowledge/versions` (publicar: todos processados e aprovados, senão `409` com `{message, blockers}`; vetores copiados do rascunho, sem vetorizar de novo; desfeita se algo falha ou se um documento muda no meio; depois, ficam a ativa e as 3 mais recentes), `POST /api/knowledge/versions/{v}/activate` (só com o mesmo modelo de vetores e a coleção no índice) | `publish_documents` |
| Rotas atuais de `/api/accounts/*` (relatora) | mantêm o contrato; passam a exigir a flag `report` |

Sessão: token opaco em `Authorization: Bearer`, guardado no front só em memória, como hoje; expiração de 30 min; sessões em memória do processo (V-09). Mudança de flag ou desativação vale **na próxima requisição**, porque as flags são lidas do banco a cada chamada.

### 5.5 Recuperação com a base no Mongo

- `AURORA_KB_SOURCE=snapshot|mongo` (padrão `snapshot` até a G4): o motor `base`/`llm` lê o snapshot do repositório ou a versão ativa do Mongo. Os motores `fixtures`, `base` e `llm` (U-07) continuam.
- Fluxo com `mongo`: triagem → limite de escopo → vetor da mensagem (modelo local) → busca nos vetores da versão ativa + BM25 em memória da mesma versão → fusão por *reciprocal rank fusion* → até 30 candidatos → `LanguageModelChunkSelector` → `GroundedAnswerService` → `AnswerGuardrailService`. Sem candidato escolhido → `no_source` sem gerar texto.
- A mensagem da usuária é vetorizada **no próprio backend**: nada sai do servidor para a busca. Falha do modelo local ou dos vetores → `503` (*fail-closed*). O LLM continua externo, pela porta `LanguageModel` (D-13).

### 5.6 Frontend

- Área **`/admin`** (React, mesma aplicação): `/admin/entrar`, `/admin/trocar-senha`, `/admin/documentos`, `/admin/publicacao`, `/admin/acessos`, `/admin/auditoria`.
- O menu e as rotas vêm de `GET /api/access/me`; rota sem permissão mostra o texto devolvido pelo backend. Nenhuma regra de permissão vive só no front (GR-03).
- A relatora continua entrando pela tela de conta atual; nada muda na experiência dela além de os dados sobreviverem ao reinício.
- Só o link discreto “Equipe” no rodapé da página inicial leva a `/admin` (GR-05, alterada em 15/12/2026).

### 5.7 Docker Compose e portabilidade dos dados

- Serviço `mongo` (MongoDB Community, versão fixada) com usuário root por variável (`MONGODB_INITDB_ROOT_USERNAME`/`PASSWORD`) e um usuário da aplicação só com acesso ao banco `aurora`. **Sem porta exposta** em produção; o backend conecta por `AURORA_MONGODB_URI` na rede interna do compose.
- Dados: na EC2, **bind mount** em `/opt/aurora/data/mongo` (G6). No ambiente local, **volume do Docker** (`aurora-mongo-data`), porque o Mongo não funciona numa pasta do Windows montada pelo WSL (`/mnt/c`, erro do WiredTiger constatado na G1/T6). `AURORA_MONGO_DATA` no `.env` da raiz troca por uma pasta Linux. A portabilidade local é pelo backup da T7.
- Senhas no `.env` da raiz (ignorado pelo git; modelo em `.env.example`): root do Mongo só para administração e `aurora_app` (criado por `infra/mongo/init/01-create-app-user.js` na primeira subida) com `readWrite` só no banco `aurora`. Localmente, o Mongo fica em `127.0.0.1` (27017) para ferramentas e testes; em produção, sem porta exposta.
- Scripts `infra/mongo/backup.sh` (`mongodump --archive --gzip` + `.sha256`, só o banco `aurora`) e `infra/mongo/restore.sh` (confere o checksum, exige `--confirmar`, apaga o banco e restaura). Rodam pelo `docker compose exec` com a senha root do ambiente do container; `AURORA_COMPOSE` escolhe o compose (produção: `-f docker-compose.prod.yml`). Para migrar de máquina: backup → copiar o arquivo e o `.sha256` → restore. O usuário `aurora_app` não vai no backup: cada máquina o cria com a senha do próprio `.env`.
- `backend` com `depends_on: mongo (service_healthy)`.

### 5.8 Otimizações do modelo e do índice vetorial (aprovadas em 15/12/2026)

| # | Otimização | Por quê |
|---|---|---|
| O-01 | **Rodar o modelo em ONNX** (`fastembed` ou `onnxruntime` direto) em vez de `sentence-transformers` + PyTorch. Se o `fastembed` não trouxer o `multilingual-e5-small` pronto, registrar o modelo como customizado a partir de uma exportação ONNX publicada (ex.: `Xenova/multilingual-e5-small`) ou exportar com `optimum`. Conferir na G1; se nenhuma opção funcionar, `sentence-transformers` com a roda **só CPU** do PyTorch. | Imagem ~1 GB menor e menos memória; a qualidade do vetor é a mesma. |
| O-02 | **Modelo embutido na imagem no build**, com a revisão fixada; sem download na subida (`HF_HUB_OFFLINE=1`). | Subida previsível, sem depender da internet nem do Hugging Face em produção. |
| O-03 | **Prefixos do e5:** `query: ` na mensagem e `passage: ` nos trechos; vetores normalizados e semelhança de cosseno. | É como o modelo foi treinado; sem os prefixos a qualidade cai. |
| O-04 | **Trechos de até ~1.500 caracteres** (≈ 400 tokens) para caber nos 512 tokens; trechos maiores são divididos com sobreposição, mantendo o id de origem. | Evita o corte silencioso do final do texto. |
| O-05 | **Inferência fora do laço assíncrono** (`asyncio.to_thread`) e **número de threads limitado** (`AURORA_EMBEDDING_THREADS`). | O chat não trava enquanto um documento é vetorizado. |
| O-06 | **Vetorização dos documentos em lotes e em segundo plano**: o envio responde na hora com `processing` e o documento passa a `draft` quando os vetores ficam prontos (ou `failed`, com o motivo). | Envio de PDF grande não segura a requisição. |
| O-07 | **Reaproveitar vetores na publicação:** trechos com o mesmo `content_hash` e o mesmo modelo não são revetorizados; a coleção da nova versão copia os vetores do rascunho. | Publicação rápida mesmo com a base crescendo. |
| O-08 | **Aquecimento na subida:** o backend carrega o modelo e gera um vetor de teste antes de ficar saudável (o `healthcheck` só passa depois). | A primeira mensagem da usuária não paga o carregamento. |
| O-09 | **Limpeza de coleções antigas:** manter só os vetores da versão ativa e as N anteriores (padrão 3), para permitir reverter. | O banco não cresce sem limite. |
| O-10 | **Sem cache das mensagens da usuária** (nem do texto nem do vetor). | R-07: nada do relato persiste, nem em memória além da requisição. |

---

## 6. Fases

### 6.1 Quadro

| Ordem | ID | Fase | Depende de | Status |
|---:|---|---|---|---|
| 0 | G0 | Plano e branch | — | **Concluída** (branch criada; plano aprovado e commitado em `61980f9` e `8e02247`) |
| 1 | G1 | Mongo e Chroma (removido na GU-10) no compose local, volumes, cliente e índices, porta `EmbeddingModel` com o `multilingual-e5-small` em ONNX (O-01 a O-03, O-05, O-08), porta `VectorIndex`, backup/restauração, testes de integração na CI. A reconstrução do índice (`scripts/rebuild_vector_index.py`) passou para a G3, porque depende dos trechos | G0 | **Implementada e validada (15/12/2026)**, commit `2c97a97` enviado ao `origin`. Não muda nada na EC2; o workflow `integration.yml` roda em push na `develop` e em PR para `develop`/`release` |
| 2 | G2 | Acesso: login da equipe, troca obrigatória da senha, `permissions`/`profiles`, guardas por flag, gestão de usuários, auditoria; relatora no Mongo com a flag `report` | G1 | **Implementada e validada (15/12/2026)**, commit `12cb5dc` enviado ao `origin`. Não muda nada na EC2 |
| 3 | G3 | Documentos: envio nos 4 formatos com metadados, extração, divisão em trechos, vetores em lotes e em segundo plano (O-04 a O-07, O-09), edição, remoção, revisão, publicação de versão com troca atômica, reativação, importação da base atual | G2 | **Implementada, validada e commitada (`232a553`).** Não muda nada na EC2 |
| 4 | G4 | Chat lendo a versão ativa do Mongo (busca híbrida + seletor), `AURORA_KB_SOURCE`, medição com o dataset de `evals/v1_2` comparada ao BM25 atual | G3 | **Implementada, validada e commitada (`e75a3fd`).** Compose com `AURORA_KB_SOURCE=mongo`; a EC2 (`docker-compose.prod.yml`) não muda |
| 5 | G5 | Front: área `/admin` (entrar, trocar senha, documentos, publicação, acessos, auditoria) com rotas protegidas | G2 (telas de acesso), G3 (telas de documentos) | **Implementada, validada e commitada (`3114460`).** Só front: nenhuma rota do backend mudou |
| 6 | G6 | AWS: compose de produção com `mongo` (o `chroma` saiu na GU-10), `/opt/aurora/data`, variáveis no `backend.env`, workflow, medição da memória (GD-01); sem HTTPS por enquanto (GD-03). **Só com aprovação explícita**; teste humano na AWS | G4, G5 | **Implementada, validada localmente e commitada (`f8fe147`)** (compose de produção testado no WSL); deploy **bloqueado** pelo tamanho da EC2 (GD-01); depois dele, o teste humano na AWS |

### 6.2 Critério de conclusão

O mesmo do plano do agente (R-13): implementação + testes + commit + publicação + teste humano na AWS. Ao fim de cada fase que mexe em código, rodar a validação da skill (`pytest`, `ruff check`, `ruff format --check`, `compileall`; `npm run check` e `npm run build` quando tocar o front) e registrar na seção 9.

### 6.3 Testes previstos por fase

- **G1:** carga inicial idempotente; índices criados; backup e restauração de um banco de teste; reconstrução dos vetores a partir dos trechos; o modelo local gera vetores de 384 dimensões normalizados, com os prefixos do e5, sem acesso à internet.
- **G2:** login, bloqueio, senha provisória só permite trocar a senha, `pending → active`; `401`/`403` por rota e por flag; mudança de flag vale na requisição seguinte; último admin protegido; auditoria sem conteúdo; relatora com dados cifrados no banco (o banco não tem texto em claro).
- **G3:** publicação recusada com qualquer documento não `approved`, com a lista dos pendentes; cada formato com arquivo de exemplo sintético; arquivo inválido ou falso recusado; metadados obrigatórios; documento Aurora mantém os ids; publicação cria versão imutável; troca atômica sob consultas concorrentes; reativação de versão anterior.
- **G4:** a resposta do chat não muda de contrato; `no_source` sem chamada ao LLM; falha do modelo local ou dos vetores → `503`; recall comparado ao BM25 no dataset; latência da vetorização da mensagem medida na EC2.
- **G5:** navegação por perfil (admin, curadoria, revisão, relatora, sem permissão), em 320 px e com teclado.

---

## 7. Decisões abertas

| ID | Decisão | Recomendação | Bloqueia | Status |
|---|---|---|---|---|
| GD-01 | Tipo e memória da instância EC2 | **Reaberta em 26/12/2026.** Em 15/12/2026 a usuária havia confirmado que a EC2 atendia (≥ 3 GB de RAM), sem medição. Medido na instância: **913 MB de RAM, sem swap, e 584 MB de disco livre** (8 GB, 93% em uso). A aplicação usou ~1,2 GB no teste local. Opções: aumentar para 4 GB de RAM e 30 GB de disco (recomendada), 2 GB (apertado, pico não medido) ou manter a EC2 sem a G6 | Deploy da G6 | **Aberta** |
| GD-02 | Banco vetorial e modelo de embeddings | **Resolvida em 15/12/2026 (GU-09) e revista em 26/12/2026 (GU-10):** MongoDB Community para dados e vetores, com o `intfloat/multilingual-e5-small` rodando localmente no backend e as otimizações da seção 5.8 | — | Resolvida |
| GD-03 | HTTPS na EC2 (domínio, Elastic IP, certificado) | **Resolvida em 15/12/2026:** sem HTTPS por enquanto, por decisão da usuária. O risco das senhas em HTTP (V-08) fica aceito para a demonstração e volta a ser avaliado antes de dados reais | — | Resolvida (risco aceito) |
| GD-04 | Exigir `approved` para publicar | **Resolvida em 15/12/2026: publicar exige `approved`.** Uma versão nova só é publicada se **todos** os documentos que ela contém estiverem com `review_status: approved`; senão a publicação é recusada com a lista dos pendentes. Consequência: a base importada do repositório (31 documentos: 29 `pendente`, 1 `rascunho`, 1 `validada`) vira a **versão inicial ativa como está**, em modo demonstração (`demo: true`, R-10), e a primeira publicação pelo painel só passa depois que a revisão aprovar esses documentos ou que eles sejam removidos da nova versão | — | Resolvida |

---

## 8. Riscos

| Risco | Mitigação |
|---|---|
| Conta admin tomada antes da troca da senha padrão (V-07) | `AURORA_BOOTSTRAP_ADMIN_PASSWORD` na EC2; trocar a senha logo após o deploy; sessão provisória restrita |
| Senhas em HTTP na EC2 (V-08) | Risco aceito na demonstração (GD-03); HTTPS antes de dados reais |
| Primeira publicação bloqueada pelos documentos importados ainda pendentes (GD-04) | A versão importada segue ativa em demonstração; a tela de publicação lista o que falta aprovar |
| Trechos e vetores fora de sincronia (por exemplo, falha no meio de uma publicação) | A versão só fica ativa depois que os vetores dela estão completos; na subida, o backend gera os que faltarem |
| `fastembed` sem suporte pronto ao `multilingual-e5-small` (O-01) | Modelo customizado a partir do ONNX publicado ou exportado; última opção, PyTorch só CPU |
| Imagem do backend maior e subida mais lenta por causa do modelo | Modelo em ONNX embutido no build (O-01, O-02) e aquecimento antes do `healthcheck` (O-08) |
| Busca vetorial pior que o BM25 em termos jurídicos (V-04) | Busca híbrida e medição no dataset antes de ligar (G4) |
| Memória e disco insuficientes na EC2 (V-02): **confirmado em 26/12/2026** | Não fazer o deploy da G6 antes de resolver a GD-01; medir com `free -h` e `df -h /` |
| Dados das relatoras agora persistem (V-09) | Cifra com chave derivada da senha (G2/T7: nada em claro no banco, conferido); revisão de LGPD antes de uso real (R-14) |
| Relatora esquece a senha | Sem e-mail não há recuperação, e a administração não troca a senha dela (a senha cifra os dados); o aviso da tela `/conta` diz isso |
| Perda de dados do Mongo | Bind mount na EC2 + `infra/mongo/backup.sh` agendável; ida e volta e restauração em máquina nova testadas na G1 |
| PDF ou Word malicioso (travar o leitor, bomba de ZIP, macro, caminho no nome) | Tipo conferido pelo conteúdo, 20 MB, Word sem macro e com limites de descompactação, nome só para exibir, leitura em processo separado com 120 s de limite (G3/T2) |
| Primeira subida mais lenta com a importação da base (G3/T7) | ~32 s local e 52 s até o container ficar saudável; `start_period` do backend em 180 s; uma vez só; `AURORA_KB_SEED=0` desliga |
| Documento enviado com conteúdo não confiável que tenta instruir o LLM | O conteúdo só entra como trecho citável, já tratado pelo prompt versionado e pelo guardrail de saída; revisão humana (`review_documents`) antes de uso real |

---

## 9. Registro de execução

| Data | Fase | O que foi feito | Evidência | Responsável |
|---|---|---|---|---|
| 15/12/2026 | G0 | Levantamento do estado atual (backend, frontend, base, plano do agente, requisitos, skill). Proposta de escopo apresentada e ajustada pela usuária: login pelo Google descartado (GU-01), perfis e flags (GU-02/GU-03), admin `jjs@cesar.school` com senha padrão `admin` e troca obrigatória (GU-04), MongoDB vetorial no compose com dados portáveis (GU-07), quatro formatos de documento (GU-08), relatora com o cadastro atual (GU-06). Branch `feature/v1.2-gestao-usuarios-documentos` criada a partir da `develop` (`1af5478`); este plano escrito | Commit `61980f9` | Claude Code + usuária |
| 15/12/2026 | G0 | GD-02 resolvida (GU-09): a usuária sugeriu `sentence-transformers` + `chromadb` com `paraphrase-multilingual-MiniLM-L12-v2`; ficou **Mongo + Chroma com `multilingual-e5-small`** (o MiniLM lê só 128 tokens). Busca vetorial do Mongo (`mongot`/`atlas-local`) e embeddings do Gemini descartados. Otimizações O-01 a O-10 aprovadas | Este arquivo | Claude Code + usuária |
| 15/12/2026 | G0 | GD-01 (a EC2 atende), GD-03 (sem HTTPS por enquanto, risco aceito) e GD-04 (publicar exige `approved` em todos os documentos da versão; a base importada fica como versão inicial em demonstração) resolvidas pela usuária. Nenhuma decisão aberta bloqueia as fases | Este arquivo | Claude Code + usuária |
| 15/12/2026 | G1 | **Implementada, validada e commitada** em 9 tarefas, cada uma aprovada pela usuária. **T1:** o `fastembed` 0.10 não traz o `multilingual-e5-small` pronto; funciona como modelo customizado com o ONNX oficial `intfloat/multilingual-e5-small` `onnx/model.onnx` (fp32, escolhido pela usuária; o int8 do `Xenova` ficou como alternativa: 530 MB contra 940 MB de memória). **T2:** `fastembed>=0.10,<0.11`; porta `EmbeddingModel` (`services/embedding_model/`: `port`, `local_e5` com prefixos e5, vetor conferido e falha fechada, `factory` por `AURORA_EMBEDDING_MODEL_DIR`/`AURORA_EMBEDDING_THREADS`); `scripts/download_embedding_model.py` (revisão `614241f6`). **T3:** `chromadb-client` 1.5.9 e imagem `chromadb/chroma:1.5.9`; porta `VectorIndex` (`shared/persistence/vector_index/`: `port`, `memory`, `chroma`). Achados: o Chroma 1.x **não tem autenticação** (isolamento pela rede do compose) e o upsert dele mescla metadados (o adaptador apaga e regrava); o `httpx` virou dependência de produção. **T4:** `pymongo` 4.20 e imagem `mongo:9.0.9`; `shared/persistence/mongo.py` (configuração, `ping`, 11 índices de nome fixo, versão ativa única por índice parcial, URI nunca em log). **T5:** Dockerfile com etapa `embedding-model` (download na revisão fixada, em cache) e `HF_HUB_OFFLINE=1`; `aurora_backend/lifespan.py` abre Mongo e busca vetorial (modelo + aquecimento + Chroma) só com as variáveis; sem elas, o app sobe como antes. Imagem: ~0,55 GB comprimida; pronta em 10 s sem internet, como `nobody`; 832 MiB com a busca vetorial, 68 MiB sem. **T6:** `docker-compose.yml` local com `mongo` e `chroma`, `infra/mongo/init/01-create-app-user.js` (`aurora_app` com `readWrite` só no `aurora`), `.env.example`, `.gitignore` da raiz e `.env` local (ignorado). O Mongo **não funciona** em pasta do Windows (`/mnt/c`): local usa volumes do Docker. O Chroma não tem ferramenta de `healthcheck`: o backend tenta por ~30 s. Stack completo saudável, chat respondendo pelo front, ~1,2 GB de memória. **T7:** `infra/mongo/backup.sh` e `restore.sh`; ida e volta e restauração em Mongo novo testadas. **T8:** `.gitattributes` (`*.sh` em LF), `tests/conftest.py` (`AURORA_REQUIRE_INTEGRATION=1`) e `.github/workflows/integration.yml` (Mongo e Chroma como serviços, modelo em cache). **T9:** 447 testes passando e 7 de integração pulados sem serviços; com Mongo, Chroma e o modelo reais, os 7 de integração passam; `ruff check`, `ruff format --check` e `compileall` ok; nenhum arquivo de `src/frontend` mudou | Commit `2c97a97` (enviado ao `origin`) | Claude Code + usuária |
| 15/12/2026 | G2 | **Implementada e validada localmente** em 9 tarefas, cada uma aprovada pela usuária. **T1:** contexto `access` (`Flag`, `User`, `Permission`, `Profile`, perfis padrão da seção 5.3), porta e repositórios Mongo e memória; `shared/security/passwords.py`. **T2:** carga inicial a cada subida (`bootstrap.py`): perfis padrão e `jjs@cesar.school` `pending`, senha `admin` ou `AURORA_BOOTSTRAP_ADMIN_PASSWORD`, troca obrigatória; nunca desfaz o que o admin mudou. **T3:** `POST /api/access/login`, `GET /me` (perfil, flags efetivas, telas e aviso do backend), `POST /logout`, `POST /password`; bloqueio 5 erros/60 s gravado no usuário; sessão de 30 min; senha provisória → sem flags; a troca ativa `pending` e encerra as outras sessões. **T4:** `guards.py`: `401` sem sessão ou com senha provisória, `403` sem a flag, lidas a cada requisição. **T5:** gestão de usuários e perfis (`manage_access`): senha provisória gerada e mostrada uma vez, perfil/flags/status, nova senha provisória (só equipe: a da relatora cifra os dados dela), perfis personalizados (os padrão não mudam), último admin ativo protegido (`409`). **T6:** auditoria em `audit_log` só com metadados (chaves de segredo recusadas, valores curtos), `at` sempre crescente; eventos de login, logout, troca de senha, `403`, gestão de usuários e perfis; `GET /api/access/audit-log` (`view_audit_log`). A atividade da relatora **não** é auditada, para não criar rastro de vítimas. **T7:** relatora como usuário `reporter` (login minúsculo + `display_name`) com o perfil `reporter`; conversas, diário, plano e progresso nos módulos em `reporter_records`, todos cifrados (AES-GCM, chave da senha, AAD `usuário:tipo:id`); o bloqueio da relatora segue em memória, por apelido, para não revelar cadastros. **T8:** rotas da relatora exigem a flag `report` (`403` com texto do backend, inclusive no login); os 4 avisos de "memória do servidor de demonstração" no front reescritos; o login mostra o texto do `403`. **T9:** 565 testes passando com Mongo, Chroma e o modelo reais (20 de integração); `ruff check`, `ruff format --check`, `compileall`, `npm run build` ok. Stack do compose em projeto isolado, pelo nginx do front: primeiro acesso do admin, curadora criada e ativada (`403` em `/users`), relatora com diário, reinício completo com os dados intactos, último admin protegido (`409`), relatora desativada recebe `403` (conferido também na tela `/conta`), 11 eventos na auditoria; o banco não tem texto da relatora nem senhas em claro. Coleção `postman/aurora-acesso-g2.postman_collection.json` (21 requisições) | Commit `12cb5dc` (enviado ao `origin`) | Claude Code + usuária |
| 15/12/2026 | G3 | **Implementada e validada localmente** em 8 tarefas, cada uma aprovada pela usuária; decisões da G3 aprovadas: PyYAML em produção, importação automática única, remoção como `removed` (original guardado), quem enviou pode aprovar (auditado). **T1:** contexto `knowledge_admin` (`Document`, `StoredChunk` com todos os campos do `KnowledgeChunk`, `KbVersion`, `ActivePointer`), portas, memória e Mongo (`documents`, `chunks`, `kb_versions`, `kb_state`, GridFS `document_files`); a versão ativa virou um **ponteiro único** trocado com uma escrita (o Mongo standalone não tem transação), no lugar do índice parcial da G1; `documents_source_id_unique`. **T2:** `pypdf` 7.4, `python-docx` 1.2; conferência pelo conteúdo, PDF por página, Word por título e tabelas, Markdown comum por título, Markdown Aurora com os ids curados (`ingestion.parse_markdown_text`), PDF escaneado recusado com explicação, trechos até 1.500 caracteres, processo separado com tempo limite; os 81 trechos da v0.03 saem idênticos ao snapshot. **T3:** `DocumentProcessor` e `ProcessingQueue` (um trabalhador, retoma `processing` na subida); vetores em lotes de 32 em `kb_draft`, partes `<trecho>::<n>`, reaproveitamento por `content_hash`, resultado descartado se o documento mudou. **T4:** `DocumentManagement` e rotas `/api/knowledge/documents` (envio multipart, lista, detalhe com trechos, PATCH, DELETE, reprocessar, download); `python-multipart`; nginx com 21 MB só nessas rotas. **T5:** `POST /documents/{id}/review` com `revision` obrigatória e observação para pedir alterações. **T6:** `VersionPublisher` e rotas `/api/knowledge/versions`: bloqueio com lista, cópia de vetores e trechos (aprovados), desfaz em falha, retenção ativa + 3, ativar versão anterior. **T7:** `knowledge_base_sources.json` gerado com o snapshot e conferido pela CI; importação inicial da v0.03 como demonstração ativa (trechos `pendente`); `scripts/rebuild_vector_index.py` (na imagem); `start_period` 180 s. **T8:** 668 testes passando com Mongo, Chroma e e5 reais (0 pulados); `ruff check`, `ruff format --check` e `compileall` ok; stack do compose em projeto isolado (`aurora-g3t8`) pelo nginx: importação na primeira subida (29 documentos, 81 trechos, 165 vetores; saudável em 52 s), PDF de 6 MB aceito e 22 MB recusado (413), Word, revisão de 31 documentos, publicação da v0.04 (94 trechos em 3,6 s), volta para a v0.03 e de novo para a v0.04, download idêntico, auditoria sem texto de documento, reinício sem nova importação, reconstrução do Chroma dentro do container; logs da gestão passaram a sair pelo logger do uvicorn. Coleção `postman/aurora-base-g3.postman_collection.json` (13 pedidos). Projeto, volumes e imagens de teste removidos; volumes da usuária intactos. O chat continua lendo o snapshot até a G4 | Árvore de trabalho (sem commit) | Claude Code + usuária |
| 15/12/2026 | G4 | **Implementada e validada localmente** em 6 tarefas, cada uma aprovada pela usuária; decisões: RRF k=60 com 30 candidatos, ponteiro lido a cada mensagem, 503 sem versão ativa, padrão `snapshot` no código e `mongo` no compose (decidido com os números da T4), avaliação com LLM fora da G4. **T1:** porta `KnowledgeBaseSource` (`SnapshotSource`; `PublishedVersionSource` lê o ponteiro a cada mensagem e recarrega os trechos só na troca; sem versão, versão incompleta ou Mongo fora → `KnowledgeUnavailableError`, 503); índice BM25 por versão; os trechos levam resumo, avisos e `kb_version`, e a redação deixou de ler o snapshot (busca e redação na mesma versão). **T2:** `VectorChunkSearch` (e5 → coleção da versão, partes juntadas por trecho, internos fora) e RRF no `KnowledgeBaseService`, também nas buscas extras do modo agêntico; modo sem LLM aceita BM25 ≥ 2,0 ou similaridade ≥ 0,86. **T3:** `AURORA_KB_SOURCE=snapshot|mongo`; com `mongo`, a subida liga a fonte e a busca vetorial ou não sobe; nas fixtures a variável é ignorada (o log avisa). **T4:** `evals/v1_2/run_hybrid_eval.py` (e5 real, sem LLM). recall@1/@5/@30 nas perguntas: BM25 35,9/71,8/92,3%, vetores 46,2/84,6/96,2%, **híbrida 46,2/88,5/100%**; variantes: BM25 35,9/71,8/92,3%, **híbrida 43,6/82,7/98,7%**. Motor `base`: fonte esperada 70,5% → 83,8%; fora da base com fonte 27/30 nos dois (vem do BM25 ≥ 2,0, já existia); maior similaridade fora da base 0,8514 → limite 0,86. Busca híbrida: mediana 23 ms por mensagem. **T5:** `docker-compose.yml` com `AURORA_KB_SOURCE: ${AURORA_KB_SOURCE:-mongo}`. **T6:** 658 testes passando; integração com Mongo, Chroma e e5 reais nas partes novas; compose isolado (`aurora-g4t6`, motor `base` por override para não gastar cota): primeira subida importa a v0.03 e o chat lê do Mongo; documento novo enviado, aprovado e publicado (v0.04) passa a ser citado; ativar a v0.03 tira o trecho e reativar a v0.04 o traz de volta, com o log mostrando cada troca. Projeto de teste removido; volumes da usuária intactos. Observação: a rota do chat sempre devolve `demo: true` (protótipo); o status por trecho não chega ao front | Árvore de trabalho (sem commit) | Claude Code + usuária |
| 15/12/2026 | G5 | **Implementada e validada localmente** em 7 tarefas, cada uma aprovada pela usuária; decisões: sem biblioteca de rotas (History API + evento próprio), token só na memória (recarregar a página pede entrar de novo), menu a partir de `screens` do backend, telas fora do menu ainda abrem e mostram o 403 do backend, textos de erro sempre do backend. **T1:** `src/frontend/src/features/admin/` com cliente da API (token só no cabeçalho), sessão (`AdminSessionProvider`; 401 expira e volta para Entrar guardando a tela pedida; Sair não guarda), Entrar, troca de senha (obrigatória no primeiro acesso), layout com menu por perfil, `noindex`; `main.tsx` escolhe `/admin` ou o chat. **T2:** Documentos: lista com contagens e removidos, envio multipart, detalhe em `/admin/documentos/<id>` com trechos, editar (texto novo volta para revisão), processar de novo, remover com confirmação, baixar original por blob; atualiza a cada 3 s enquanto processa. **T3:** revisão no detalhe (`review_documents`): aprovar ou pedir alterações com observação, enviando a `revision` aberta; 409 mostra o texto do backend e recarrega a versão atual. **T4:** Publicação: versão ativa, pendências do rascunho com links, publicar e ativar versão anterior com confirmação; o 409 mostra as pendências devolvidas. **T5:** Acessos: criar pessoa (senha provisória mostrada uma vez), perfil e flags uma a uma, desativar/reativar, nova senha provisória; perfis personalizados. **T6:** Auditoria: filtros por ação e por pessoa vista nos eventos, “Carregar mais” com `before`. **T7:** nginx serve todos os links diretos de `/admin`; 320 px sem rolagem lateral, foco no título de cada tela, todos os controles com nome; revisão feita só pelo teclado. Observações (não corrigidas, regra do backend): com o rascunho igual à versão ativa, o backend ainda permite publicar (versão idêntica); a nova senha provisória não encerra a sessão antiga, mas o guarda de troca obrigatória a bloqueia (401). A relatora (conta do tipo `reporter`) não entra no `/admin`: o login da equipe recusa com a mensagem padrão de login inválido (regra da G2); uma conta da equipe só com a flag `report` cai no aviso “nenhuma tela liberada”, como o perfil sem telas testado | Projeto isolado `aurora-g5` (motor `base`): admin, curadoria, revisão e perfil sem telas no navegador embutido; v0.04 publicada e v0.03 reativada com o chat seguindo (log `chat usando a versão v0.03`); paginação da auditoria igual à lista única (102/102); `npm run check` e `npm run build` OK | Claude Code + usuária |
| 15/12/2026 | G5 | GR-05 alterada a pedido da usuária: link discreto “Equipe” para `/admin` no fim do rodapé da página inicial (mesmo estilo de “Privacidade”). Risco aceito: quem olhar a tela vê que existe uma área da equipe | `WelcomePage.tsx`; `npm run check` e `npm run build` OK; conferido no navegador | Claude Code + usuária |
| 16/12/2026 | G6 | **Implementada e validada localmente** em 4 tarefas, cada uma aprovada pela usuária. Decisões da usuária: tudo na branch `feature/v1.2-gestao-usuarios-documentos` (sem PR para `develop`/`release` agora), deploy pelo **Run workflow** desta branch, disparado por ela; Mongo **sem porta** na EC2 (consulta por `docker exec`); senha inicial `admin` mantida (risco registrado no `DEPLOY-EC2.md`, com a opção `AURORA_BOOTSTRAP_ADMIN_PASSWORD`); cache do WiredTiger em 0,25 GB. **T1:** `docker-compose.prod.yml` com `mongo` 9.0.9 (`mongo.env` obrigatório, script `mongo-init`, dados em `/opt/aurora/data/mongo`) e `chroma` 1.5.9 (`/opt/aurora/data/chroma`), sem portas; backend com `AURORA_KB_SOURCE=mongo`, `AURORA_CHROMA_URL`, `depends_on` e `start_period` de 300 s; a URI do Mongo vem do `backend.env`. **T2:** `deploy.yml` com o job `compose-check` (valida o compose de produção; `publish-images` depende dele) e o passo `Prepare Mongo and Chroma on EC2` (confere `mongo.env` e `AURORA_MONGODB_URI` sem ler o conteúdo, instala o script do Mongo, cria as pastas de dados). **T3:** compose de produção no WSL numa pasta igual a `/opt/aurora`: primeira subida em 77 s (Mongo ajusta o dono da pasta, `aurora_app` criado, base v0.03 importada, chat com fontes, admin com troca obrigatória); reinício em 25 s sem reimportar; sem `mongo.env` o compose falha com mensagem clara. **Memória (GD-01/V-02):** backend ~993 MiB, Mongo ~172 MiB, Chroma ~31 MiB, front ~11 MiB, **~1,2 GB**. **T4:** `DEPLOY-EC2.md` (arquivos de segredos, primeira subida, troca da senha `admin`, consulta por `mongosh`, backup e restauração com `mongodump`/`mongorestore` testados num Mongo descartável, recriação dos vetores, problemas novos, segurança) e `README.md` | Projetos isolados `aurora-g6` e `aurora-g6bkp` no WSL, derrubados; `bash -n` do script remoto e `compose-check` no WSL OK; volumes da usuária intactos | Claude Code + usuária |
| 26/12/2026 | G6 | **Deploy pausado pela usuária; foco nos testes locais.** Medição na EC2 (`free -h`, `df -h /`): 913 MB de RAM, sem swap, 584 MB de disco livre; não comporta a G6. GD-01 reaberta. Nada foi alterado na EC2: o site segue na versão anterior. Criado o `BASE-VETORIAL.md` (Mongo, Chroma, montagem do zero, backup), com montagem e restauração testadas em ambiente isolado | `BASE-VETORIAL.md`, `DEPLOY-EC2.md`, `README.md`, este arquivo | Claude Code + usuária |
| 26/12/2026 | GU-10 | **ChromaDB removido; vetores no Mongo. Implementado e validado localmente** em 5 tarefas aprovadas uma a uma pela usuária. **T1:** `MongoVectorIndex`; 20 de 20 perguntas com os mesmos resultados e a mesma ordem do Chroma (diferença máxima 3,6e-7), mediana de 1,4 ms contra 10 ms. **T2:** a subida usa o Mongo e gera os vetores que faltarem (`rebuild_missing_vectors`); banco da versão antiga migrado sozinho em 46 s. **T3:** Chroma fora do código, das dependências (`chromadb-client` e 17 transitivas), dos composes e dos workflows; 686 testes com Mongo e modelo reais; os dois composes sobem com 3 contêineres; restauração em volume vazio traz os vetores. **T4:** ambiente local atualizado, com backup antes e as 11 coleções existentes idênticas depois. **T5:** documentação. Workflows ainda não executados no GitHub; EC2 não tocada | Backend (`vector_index/mongo.py`, `rebuild.py`, `lifespan.py`), composes, workflows, `BASE-VETORIAL.md`, `DEPLOY-EC2.md`, `README.md`, este arquivo | Claude Code + usuária |
