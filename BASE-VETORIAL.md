# Banco de dados e base vetorial da Aurora

Como a Aurora guarda e busca informação: o MongoDB, os vetores, o serviço
que os gera, e como remontar tudo do zero.

| | |
|---|---|
| **Conferido em** | 26/12/2026, no código da branch `feature/v1.2-gestao-usuarios-documentos` e nos ambientes local e da EC2; a versão ativa em produção, em 27/12/2026 |
| **Vale para** | ambiente local (`docker-compose.yml`) e produção (`docker-compose.prod.yml`) |
| **Produção hoje** | no ar na EC2 desde 26/12/2026, versão `600d685`. A base ativa é a **`v0.02`**, publicada em 27/12/2026 com 29 documentos e 81 trechos. A `v0.01` (5 documentos, 8 trechos) continua guardada e pode ser reativada. A revisão jurídica e psicológica do conteúdo ainda está pendente |

**Procurando algo específico?**

| Quero… | Vá para |
|---|---|
| Entender em 2 minutos | [1. Visão geral](#1-visão-geral) |
| Saber o que há em cada coleção | [4. Modelo de dados](#4-modelo-de-dados-no-mongo) |
| Montar o ambiente do zero | [8. Montar o ambiente](#8-montar-o-ambiente-do-zero) |
| Abrir o banco no NoSQLBooster | [9. Consultar o banco](#9-consultar-o-banco) |
| Fazer backup ou mudar de máquina | [10. Backup e migração](#10-backup-restauração-e-migração) |
| Resolver um erro | [12. Problemas comuns](#12-problemas-comuns) |

---

## 1. Visão geral

A Aurora usa **um banco só, o MongoDB**. Ele guarda dois tipos de informação:

- **A fonte da verdade:** documentos, arquivos originais, trechos de texto, versões,
  usuários, permissões e auditoria.
- **Os vetores**, para a busca por significado. São um **índice derivado**: podem ser
  apagados e refeitos a partir dos trechos.

São três papéis: a API do **Gemini gera** os vetores, o **Mongo guarda** e o **backend
compara**, em memória. Veja [por que é assim](#por-que-a-comparação-é-feita-no-backend).

> Em 26/12/2026 saíram duas peças antigas: o banco ChromaDB, que guardava os vetores, e o
> modelo local `multilingual-e5-small`, que os gerava. A Aurora não usa mais nenhum dos dois.

```mermaid
flowchart LR
    U["Navegador"] -->|"porta 5173 local<br/>porta 80 produção"| F["frontend<br/>React + nginx"]
    F -->|"/api"| B["backend<br/>FastAPI"]
    B -->|"textos, versões,<br/>usuários, auditoria"| M[("MongoDB 9.0.9<br/>banco aurora")]
    B <-->|"vetores"| M
    B -->|"gerar vetores"| G["API do Gemini<br/>gemini-embedding-2"]
    B -.->|"só no motor llm"| L["LLM externo<br/>Gemini ou Claude"]
```

| Se perder… | O que acontece | Como recuperar |
|---|---|---|
| Só os vetores | O chat passa a buscar só por palavras; nenhum dado se perde | [Reiniciar o backend](#reconstruir-os-vetores): ele refaz os que faltam |
| O acesso ao Gemini | O chat busca só por palavras. Documentos novos falham e podem ser reprocessados. No motor `llm` com o Gemini, a resposta também falha (`503`) | Volta sozinho; veja [se o Gemini falhar](#se-o-gemini-falhar) |
| O banco inteiro | Perdem-se documentos, versões, acessos, auditoria e dados das relatoras | Só com [backup](#10-backup-restauração-e-migração) |

### Vocabulário

| Termo | Significado |
|---|---|
| **Documento** | Um arquivo da base (PDF, Word, TXT ou Markdown) com seus metadados |
| **Trecho** (*chunk*) | Parte de um documento, a unidade que o chat cita |
| **Vetor** (*embedding*) | Lista de 768 números que representa o significado de um texto. Textos parecidos têm vetores próximos |
| **Rascunho** (`draft`) | Área de trabalho da equipe; o chat não a lê |
| **Versão** (`v0.03`) | Cópia publicada e imutável da base |
| **Versão ativa** | A versão que o chat usa agora |

---

## 2. Componentes e versões

### Serviços

| Componente | Versão | Onde está definido |
|---|---|---|
| MongoDB Community | `9.0.9` | imagem `mongo:9.0.9` nos dois composes |
| Python | `3.12` | `src/backend/Dockerfile` |
| Modelo de vetores | `gemini-embedding-2`, 768 dimensões, pela API do Gemini | `embedding_model/gemini.py` |

### Ferramentas do Mongo (já vêm na imagem)

| Ferramenta | Versão | Para que a Aurora usa |
|---|---|---|
| `mongod` | 9.0.9 | O servidor. Motor de armazenamento: WiredTiger |
| `mongosh` | 2.14.3 | Consultas, verificação de saúde e criação do `aurora_app` |
| `mongodump` | 100.20.1 | Backup (`infra/mongo/backup.sh`) |
| `mongorestore` | 100.20.1 | Restauração (`infra/mongo/restore.sh`) |

Não é preciso instalar nada disso no computador: rode por `docker compose exec mongo …`.

### Bibliotecas do backend

As versões exatas ficam em `src/backend/uv.lock`; os limites, em `pyproject.toml`.

| Biblioteca | Versão | Papel |
|---|---|---|
| `pymongo` | 4.20.3 | Cliente assíncrono do Mongo, GridFS e vetores em formato binário |
| `numpy` | 2.5.5 | Compara a pergunta com os vetores, em memória |
| `google-genai` | 3.0.0 | Chama a API do Gemini, para os vetores e para o LLM |
| `pypdf` | 7.4.0 | Extrai texto de PDF |
| `python-docx` | 1.2.0 | Extrai texto de Word |
| `snowballstemmer` | 3.1.1 | Reduz palavras ao radical na busca por palavras |
| `cryptography` | 50.0.2 | Cifra os dados das relatoras (AES-GCM) |

### Requisitos de máquina

| Recurso | Necessário | Base da estimativa |
|---|---|---|
| Memória | **1 GB**, de preferência 2 GB | medido: ~300 MB no total (Mongo ~200, backend ~90, frontend ~10); o resto é do sistema e folga |
| Disco | **pelo menos 4 GB livres** | Mongo 1,57 GB, backend 0,53 GB, frontend 0,07 GB e dados iniciais 0,2 GB; mais folga para atualizações e backups |
| Internet | saída para a API do Gemini | gera os vetores dos documentos e das perguntas |
| Processador | com instruções **AVX** (em x86) | exigência do MongoDB desde a versão 5.0 |
| Software | Docker com Compose v2 | testado com Docker 29.4.0 e Compose 5.1.3 |

> **A aplicação cabe na EC2 atual, com folga pequena.** Medido em 26/12/2026, com pouco
> uso: 913 MB de memória, com 339 MB disponíveis, 500 MB de swap e 3,2 GB de disco livre.
> Falta medir durante o processamento de documentos: envie **um por vez**. Detalhes no
> [DEPLOY-EC2.md](./DEPLOY-EC2.md#tamanho-da-instância).

---

## 3. Como os serviços se conectam

| Serviço | Endereço dentro do compose | Porta no computador (local) | Porta na EC2 |
|---|---|---|---|
| `mongo` | `mongo:27017` | `127.0.0.1:27017` | nenhuma |
| `backend` | `backend:8000` | `127.0.0.1:8000` | nenhuma |
| `frontend` | `frontend:80` | `127.0.0.1:5173` | `80` |

O `127.0.0.1` faz com que as portas locais só abram no próprio computador.

### Ordem de subida

```mermaid
sequenceDiagram
    participant M as mongo
    participant B as backend
    participant F as frontend
    Note over M: Só com a pasta vazia:<br/>cria o usuário aurora_app
    M->>B: saudável (ping)
    B->>M: conecta e confere os índices
    B->>M: cria perfis e admin, se faltarem
    B->>M: confere se faltam vetores e avisa no log
    B->>M: retoma documentos em processamento
    B->>F: saudável
```

**A subida não cadastra documentos nem gera vetores que faltam.** Os documentos entram
[pela tela da equipe](#cadastrar-os-documentos). A única exceção é um envio interrompido
por um reinício: ele é retomado e usa o Gemini.

| Situação na subida | O que acontece |
|---|---|
| Mongo fora do ar | O backend **não sobe** |
| Falta a `GEMINI_API_KEY` | O backend **não sobe**, e o log diz o motivo |
| Gemini fora do ar | Sobe normalmente |
| Nenhuma versão publicada | Sobe, e o chat responde que não encontrou uma fonte confiável |
| Faltam vetores, ou são de outro modelo | Sobe, avisa no log e busca só por palavras até alguém [reconstruir os vetores](#reconstruir-os-vetores) |

---

## 4. Modelo de dados no Mongo

Banco: **`aurora`**. São 13 coleções, contando as duas do GridFS.

O Mongo não tem chaves estrangeiras: as ligações abaixo são mantidas pelo backend. É
mais um motivo para não editar o banco à mão.

```mermaid
erDiagram
    users ||--|| permissions : "tem"
    profiles ||--o{ permissions : "é o modelo de"
    users ||--o{ reporter_records : "possui"
    documents ||--|| document_files : "arquivo original"
    documents ||--o{ chunks : "vira"
    kb_versions ||--o{ chunks : "congela"
    kb_state ||--|| kb_versions : "aponta a ativa"
    chunks ||--o{ chunk_vectors : "gera"
    vector_collections ||--o{ chunk_vectors : "agrupa"
    kb_versions ||--|| vector_collections : "usa"
    users ||--o{ audit_log : "gera"

    users {
        string _id PK
        string login UK
        string kind
        binary password_hash
        binary password_salt
    }
    permissions {
        string _id PK
        string user_id
        string profile
        string status
        array flags
    }
    profiles {
        string _id PK
        string name
        array flags
    }
    reporter_records {
        string _id PK
        string user_id
        string kind
        binary ciphertext
    }
    documents {
        string _id PK
        string source_id UK
        string file_id
        string state
        string review_status
        int revision
    }
    chunks {
        string _id PK
        string kb_version
        string document_id
        string content_hash
        string citable_text
    }
    kb_versions {
        string _id PK
        string vector_collection
        int chunk_count
        string embedding_model
    }
    kb_state {
        string _id PK
        string version_id
    }
    chunk_vectors {
        string _id PK
        string collection
        string record_id
        binary vector
        object metadata
    }
    vector_collections {
        string _id PK
        int dimensions
        string stamp
    }
    document_files {
        string _id PK
        string filename
        binary data
    }
    audit_log {
        string _id PK
        date at
        string action
        string actor_id
    }
```

As datas são gravadas em **UTC**: 18:35 no banco é 15:35 em Brasília.

### Base de conhecimento

#### `documents`: um registro por arquivo da base

| Campo | Conteúdo |
|---|---|
| `_id` | Identificador interno |
| `source_id` | Identificador estável e **único** da fonte, como `lei-14188-2021` |
| `title`, `type`, `publisher`, `year`, `url`, `document_version` | Metadados obrigatórios |
| `internal` | `true` = nunca é usado como fonte no chat |
| `format` | `pdf`, `docx`, `txt` ou `md` |
| `file_id`, `file_name`, `file_size`, `file_sha256` | Ligação com o original no GridFS |
| `state` | `processing`, `draft`, `failed` ou `removed` |
| `failure_reason` | Motivo, quando `failed` |
| `review_status` | `pending`, `approved` ou `changes_requested` |
| `review_note`, `reviewed_by`, `reviewed_at` | Dados da revisão |
| `revision` | Controla edição simultânea: aprovar uma revisão antiga é recusado |
| `created_by`, `created_at`, `updated_by`, `updated_at` | Autoria. `created_by` vazio = veio da importação automática, que existiu até 26/12/2026 |

Valores de `type`: `legislacao`, `jurisprudencia`, `guia-oficial`,
`guia-sociedade-civil`, `dados`, `literatura-cientifica`,
`referencia-tecnica-profissional` e `norma-tecnica-profissional`.

```mermaid
stateDiagram-v2
    [*] --> processing : envio
    processing --> draft : pronto
    processing --> failed : erro
    failed --> processing : tentar de novo
    draft --> processing : editar
    draft --> removed : remover
    failed --> removed : remover
    processing --> removed : remover
```

Editar inclui trocar o arquivo. A revisão fica em outro campo, `review_status`, e volta
para `pending` a cada edição.

#### `chunks`: os trechos que o chat cita

| Campo | Conteúdo |
|---|---|
| `_id` | `<escopo>:<trecho>`, como `v0.03:cf-1988-art226#par8` |
| `kb_version` | O escopo: `draft` ou o id da versão |
| `document_id`, `doc_id` | `_id` e `source_id` do documento |
| `chunk_id` | Id do trecho, igual em todas as versões |
| `content_hash` | SHA-256 do texto; se não mudou, o vetor é reaproveitado |
| `title`, `section`, `locator` | Onde o trecho está na fonte |
| `citable_text` | O texto citável |
| `citable_kind` | Natureza do texto, como `official_text` |
| `plain_summary` | Resumo em linguagem simples, se houver |
| `scope_notes`, `topics`, `test_questions` | Dados da curadoria |
| `url`, `version`, `publisher`, `kind` | Dados da fonte, copiados do documento |
| `status` | `pendente` ou `aprovado` |
| `internal` | Trecho interno, fora do chat |

**Por que há 162 trechos para uma base de 81?** Cada escopo tem a sua cópia: 81 do
rascunho e 81 da `v0.03`. É isso que deixa a equipe editar sem afetar o chat.

#### `kb_versions` e `kb_state`: versões e a versão ativa

| Campo de `kb_versions` | Conteúdo |
|---|---|
| `_id` | `v0.03`, `v0.04`… |
| `parent` | Versão que estava ativa antes |
| `document_ids`, `chunk_count` | O que a versão contém |
| `embedding_model`, `embedding_revision`, `embedding_dimensions` | Modelo que gerou os vetores |
| `vector_collection` | Grupo de vetores da versão, como `kb_v0_03` |
| `source_hash` | Impressão digital do conteúdo |
| `published_by`, `published_at` | Autoria |
| `demo` | `true` = importada automaticamente, sem revisão da equipe (só em bancos criados até 26/12/2026) |

`kb_state` tem **um só registro**, `_id: "active"`, com `version_id`, `activated_by` e
`activated_at`. Trocar a base do chat é trocar esse registro. Como é uma escrita só,
o chat vê a versão antiga ou a nova, nunca uma mistura.

#### `chunk_vectors` e `vector_collections`: os vetores

Explicadas na [seção 5](#5-a-base-vetorial).

#### `document_files.files` e `document_files.chunks`: arquivos originais

É o **GridFS**, o recurso do Mongo para guardar arquivos em partes. O `.files` tem nome,
tamanho e metadados; o `.chunks` tem o conteúdo.

> Apesar do nome, `document_files.chunks` **não** tem relação com a coleção `chunks`.
> Um guarda pedaços binários de arquivo; o outro, trechos de texto.

### Acesso e auditoria

| Coleção | Conteúdo | Observações |
|---|---|---|
| `users` | Equipe (`staff`) e relatoras (`reporter`) | A senha nunca é guardada: só hash scrypt e sal. Também há `must_change_password`, `failed_attempts` e `locked_until` |
| `permissions` | Perfil, situação e permissões de cada usuário | `status`: `pending`, `active` ou `disabled`. São lidas a cada requisição |
| `profiles` | `admin`, `curator`, `reviewer`, `reporter` e os criados pela equipe | Modelo de permissões |
| `reporter_records` | Conversas, diário, plano de segurança e progresso das relatoras | **Cifrado** (AES-GCM) |
| `audit_log` | Quem fez o quê e quando | Nunca guarda senha nem texto de documento ou relato |

| Permissão (`flags`) | admin | curator | reviewer | reporter |
|---|:-:|:-:|:-:|:-:|
| `manage_access` | ✓ | | | |
| `manage_documents` | ✓ | ✓ | | |
| `review_documents` | ✓ | | ✓ | |
| `publish_documents` | ✓ | ✓ | | |
| `view_audit_log` | ✓ | | | |
| `report` | | | | ✓ |

> **Os dados da relatora só abrem com a senha dela.** A chave é derivada da senha e
> nunca é gravada. Nem o administrador do banco lê o conteúdo e, se ela esquecer a
> senha, **não há recuperação**.

### Índices

O backend cria os que faltam a cada subida (`shared/persistence/mongo.py`).

| Coleção | Índice | Campos | Único |
|---|---|---|:-:|
| `users` | `users_login_unique` | `login` | ✓ |
| `permissions` | `permissions_login_unique` | `login` | ✓ |
| `permissions` | `permissions_user_id` | `user_id` | |
| `reporter_records` | `reporter_records_user_kind` | `user_id`, `kind` | |
| `documents` | `documents_source_id_unique` | `source_id` | ✓ |
| `documents` | `documents_state` | `state` | |
| `chunks` | `chunks_kb_version` | `kb_version` | |
| `chunks` | `chunks_document_id` | `document_id` | |
| `chunks` | `chunks_content_hash` | `content_hash` | |
| `chunk_vectors` | `chunk_vectors_collection_record` | `collection`, `record_id` | |
| `audit_log` | `audit_log_at` | `at` (decrescente) | |

Bancos criados durante o desenvolvimento podem ter dois índices antigos,
`documents_source_id` e `kb_versions_single_active`. O código não os usa mais e eles
não atrapalham.

---

## 5. A base vetorial

### Grupos de vetores

Cada escopo da base tem o seu grupo de vetores:

| Grupo | Conteúdo |
|---|---|
| `kb_draft` | Vetores do rascunho |
| `kb_v0_03`, `kb_v0_04`… | Vetores de cada versão publicada |

**`chunk_vectors`** tem um registro por vetor:

| Campo | Exemplo ou conteúdo |
|---|---|
| `_id` | `kb_v0_03:datasenado-2025-pnvcm#psicologica::0` |
| `collection` | O grupo: `kb_v0_03` |
| `record_id` | `<trecho>::<número da parte>` |
| `vector` | 768 números em formato binário (`float32`), que ocupa menos espaço que uma lista |
| `metadata` | `chunk_id`, `document_id`, `doc_id`, `passage`, `content_hash`, `internal` |

**`vector_collections`** tem um registro por grupo:

| Campo | Conteúdo |
|---|---|
| `_id` | Nome do grupo |
| `dimensions` | 768 |
| `stamp` | Código que muda a cada gravação. É por ele que o backend sabe que precisa recarregar os vetores |

O texto não é repetido aqui: fica em `chunks`.

**Por que 165 vetores para 81 trechos?** Um trecho pode ter vários vetores: textos com
mais de 1.500 caracteres são divididos em partes, e o resumo simples ganha um vetor
próprio.

### Como a busca funciona

```mermaid
flowchart LR
    Q["Pergunta"] --> V["API do Gemini<br/>gera o vetor"]
    V --> S{"O stamp mudou?"}
    S -->|"sim"| L["Lê os vetores do grupo<br/>em chunk_vectors"]
    S -->|"não"| K["Usa os que já estão<br/>em memória"]
    L --> K
    K --> C["Compara com todos<br/>(cosseno)"]
    C --> R["Mais parecidos primeiro"]
```

A comparação é **exata**: a pergunta é comparada com todos os vetores do grupo. Ficam em
memória os dois últimos grupos usados.

| Etapa, por pergunta | Tempo |
|---|--:|
| Gerar o vetor da pergunta no Gemini | 0,5 a 0,8 s |
| Comparar com os vetores guardados | poucos milissegundos |

A memória cresce com a base: cerca de 3 KB por vetor. Os 165 de hoje ocupam 0,5 MB;
100 mil ocupariam uns 300 MB.

### Por que a comparação é feita no backend

O MongoDB também sabe buscar por semelhança, com o `$vectorSearch`. Mas, fora do Atlas,
isso exige outro processo rodando ao lado do banco, o `mongot`, com memória e manutenção
próprias. Para uma base deste tamanho, comparar no backend é rápido, exato e não precisa
de mais nenhum serviço.

Na troca do ChromaDB pelo Mongo, 20 perguntas foram feitas aos dois: os resultados
vieram iguais e na mesma ordem.

Se um dia a base passar de centenas de milhares de vetores, vale reavaliar. A busca fica
atrás de uma porta (`VectorIndex`), então a troca não afeta o resto do código.

### O modelo

| Característica | Valor |
|---|---|
| Modelo | `gemini-embedding-2`, do Google |
| Dimensões | 768 |
| Onde roda | nos servidores do Google: **o texto sai do nosso servidor** para gerar o vetor |
| Chave | `GEMINI_API_KEY`, a mesma do LLM. É necessária mesmo se o LLM for o Claude |
| Prefixos | `task: search result \| query: ` na pergunta e `title: none \| text: ` nos trechos |
| Limite do plano gratuito | 100 textos por minuto e **1.000 por dia**, somando tudo o que usa o mesmo projeto do Google, inclusive outro computador. A base curada inteira gasta 165. A cota diária se renova por volta das 5h de Brasília |

**Por que o Gemini, e não um modelo no servidor?** O modelo local exigia uma EC2 maior.
O Gemini usa menos memória e acertou mais nas perguntas de teste:

| | Modelo local (e5) | Gemini |
|---|--:|--:|
| Memória do backend | 823 MB | ~90 MB |
| Imagem do backend | 1,89 GB | 531 MB |
| Trecho certo entre os 5 primeiros | 88,5% | 93,6% |
| Funciona sem internet | sim | não: passa a buscar por palavras |
| O texto sai do servidor | não | **sim** |

> **Atenção à privacidade.** No plano gratuito, o Google pode usar os textos para melhorar
> produtos, e revisores podem lê-los. **Ative o faturamento da chave antes de receber
> relatos reais.** Até lá, use só dados de teste.

**Vetores de modelos diferentes não são comparáveis.** Por isso, ao mudar o modelo, é
preciso [reconstruir os vetores](#reconstruir-os-vetores). Até lá, a busca é só por
palavras. Os textos publicados não mudam.

### Se o Gemini falhar

A busca passa a usar só as palavras da pergunta (BM25), e o log avisa, sem mostrar o texto
da usuária:

```
aurora.knowledge: sem vetores, busca só por palavras (…)
```

Ela acerta menos: 71,8% contra 93,6% nas mesmas perguntas. Quando o Gemini volta, a
mensagem seguinte já usa os vetores.

---

## 6. Do arquivo à resposta

### 6.1 Entrada de um documento

```mermaid
flowchart TD
    A["Curadoria envia<br/>o arquivo"] --> B["Original salvo no GridFS<br/>documents: processing"]
    B --> C["Fila: um<br/>por vez"]
    C --> D["Extrai o texto<br/>em outro processo"]
    D --> E["Divide em trechos"]
    E --> F{"O texto mudou?"}
    F -->|"não"| G["Reaproveita o vetor"]
    F -->|"sim"| H["Gera o vetor no Gemini"]
    G --> I["Vetores em kb_draft<br/>trechos em chunks<br/>(escopo draft)"]
    H --> I
    I --> J["documents: draft<br/>aguardando revisão"]
    D -.->|"erro"| K["documents: failed<br/>com o motivo"]
```

| Limite | Valor |
|---|---|
| Tamanho do arquivo | 20 MB |
| Páginas de PDF | 2.000 |
| Trechos por documento | 5.000 |
| Tempo de extração | 120 s |
| Tamanho do trecho | alvo de 1.200 caracteres, máximo de 1.500 |

Arquivos Markdown no **formato Aurora** mantêm os trechos definidos pela curadoria, que
podem ser maiores.

### 6.2 Publicação de uma versão

```mermaid
sequenceDiagram
    actor E as Equipe
    participant B as backend
    participant M as Mongo
    E->>B: publicar
    B->>M: todos os documentos processados e aprovados?
    alt falta algum
        B-->>E: 409 com a lista do que falta
    else tudo certo
        B->>M: cria kb_v0_04 e copia os vetores do rascunho
        B->>M: copia os trechos para o escopo v0.04
        B->>M: confere se nada mudou durante a cópia
        B->>M: registra em kb_versions
        B->>M: troca o ponteiro em kb_state
        B-->>E: v0.04 ativa
        B->>B: apaga versões excedentes
    end
```

- Se algo falha antes da troca do ponteiro, tudo é desfeito e o chat segue na versão
  anterior.
- Ficam guardadas a versão ativa e as **3 mais recentes** além dela.
- **Voltar para uma versão anterior** só troca o ponteiro. Vale na mensagem seguinte,
  sem reiniciar nada.

### 6.3 Busca feita pelo chat

```mermaid
flowchart TD
    A["Mensagem"] --> B{"Triagem de risco<br/>e limite de escopo"}
    B -->|"caso especial"| X["Resposta definida<br/>em código"]
    B -->|"segue"| C["Lê a versão ativa<br/>em kb_state"]
    C --> E["Busca por significado<br/>vetores"]
    E -->|"funcionou"| F["Até 30 candidatos"]
    E -.->|"falhou"| D["Busca por palavras<br/>BM25"]
    D --> F
    F --> G{"Algum trecho responde?"}
    G -->|"não"| N["Diz que não encontrou<br/>fonte confiável"]
    G -->|"sim"| R["Resposta com fontes"]
```

Os **vetores** acertam o sentido, mesmo com palavras diferentes. A busca por palavras é só
a **reserva**: nos testes, juntar as duas piorou o resultado do Gemini, de 93,6% para 88,5%.

| Parâmetro | Valor |
|---|---|
| Candidatos | 30 |
| Trechos usados na resposta | até 5 |
| BM25 (reserva) | `k1` = 1,5 e `b` = 0,75, com radicais em português |
| Similaridade mínima, no motor `base` | 0,66 |

Os trechos e os vetores da versão ativa ficam **em memória** no backend, que confere o ponteiro a cada
mensagem e só recarrega quando a versão muda. Por isso, editar `chunks` à mão não muda as
respostas na hora.

---

## 7. Configuração

### Variáveis

| Variável | Valor nos composes | Para que serve |
|---|---|---|
| `AURORA_MONGODB_URI` | montada no local; em `backend.env` na produção | Conexão com o Mongo. Liga também a busca vetorial e a gestão da base. **Contém senha** |
| `GEMINI_API_KEY` | em `src/backend/.env` no local; em `backend.env` na produção | Gera os vetores. **Obrigatória com o Mongo ligado**. É segredo |
| `AURORA_MONGODB_DATABASE` | `aurora` | Nome do banco |
| `AURORA_KB_SOURCE` | `mongo` | De onde o chat lê a base. `snapshot` usa a cópia embutida no código, só com BM25 |
| `AURORA_CHAT_ENGINE` | em `src/backend/.env` | `fixtures`, `base` (sem LLM) ou `llm` |
| `AURORA_BOOTSTRAP_ADMIN_PASSWORD` | vazia | Senha provisória do primeiro admin. Vazia = `admin` |

### Usuários do Mongo

São usuários **do banco**, diferentes dos usuários da aplicação (`users`).

| Usuário | Banco de autenticação | Acesso | Uso |
|---|---|---|---|
| `root` | `admin` | total | Backup, restauração e manutenção |
| `aurora_app` | `aurora` | leitura e escrita só no banco `aurora` | Backend e consultas |

### Onde ficam os arquivos

| O quê | Local | EC2 |
|---|---|---|
| Chave do Gemini e motor do chat | `src/backend/.env` (fora do git) | `/opt/aurora/backend.env` |
| Senhas do Mongo | `.env` na raiz (fora do git) | `/opt/aurora/mongo.env` e `/opt/aurora/backend.env` |
| Dados do Mongo, com os vetores | volume `aurora_aurora-mongo-data` | `/opt/aurora/data/mongo` |
| Criação do `aurora_app` | `infra/mongo/init/01-create-app-user.js` | `/opt/aurora/mongo-init/` |

---

## 8. Montar o ambiente do zero

Os comandos usam um terminal Linux. No Windows, abra o **WSL** e entre na pasta do
projeto, por exemplo `cd /mnt/c/Projetos/aurora`.

**1. Obtenha o código** e entre na pasta.

**2. Crie o `.env` com senhas novas.** O comando não sobrescreve um arquivo existente:

```bash
[ -e .env ] && echo ".env já existe: não mexa" || (umask 077; printf 'AURORA_MONGO_ROOT_PASSWORD=%s\nAURORA_MONGO_APP_PASSWORD=%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" > .env)
```

Use só letras e números nas senhas, porque uma delas entra na URI de conexão.

**3. Configure a chave e o motor do chat** em `src/backend/.env`. Crie a chave em
<https://aistudio.google.com/apikey>. Para começar sem LLM:

```
AURORA_CHAT_ENGINE=base
GEMINI_API_KEY=<sua chave>
```

As opções com Gemini ou Claude estão em [DEPLOY-EC2.md](./DEPLOY-EC2.md#motor-do-chat-e-llm-v12).

**4. Suba tudo:**

```bash
docker compose up -d --build
```

A primeira construção baixa as imagens e depende da sua internet. Com elas prontas, a
subida leva segundos.

**5. Confira:**

```bash
docker compose ps
docker compose logs backend | grep "aurora\."
```

Na primeira subida devem aparecer estas linhas, entre outras:

```
aurora.mongo: banco aurora conectado, índices conferidos
aurora.access: admin inicial jjs@cesar.school criado como pendente; troca de senha obrigatória
aurora.knowledge: nenhuma versão publicada; o chat responde sem fontes
```

**6. Troque a senha do admin** em <http://127.0.0.1:5173/admin/entrar>: usuário
`jjs@cesar.school`, senha `admin`.

### Cadastrar os documentos

Uma instalação nova começa **sem documentos**. Até a primeira publicação, o chat responde
que não encontrou uma fonte confiável; a triagem de risco funciona normalmente.

1. Entre em `/admin` e abra **Documentos → Enviar documento**. Os arquivos da base curada
   estão em `docs/aurora-base-rag/v0.03`; neles, o identificador precisa ser igual ao `id`
   do cabeçalho do arquivo.
2. Espere o documento ser processado. É aqui que os vetores são gerados e a cota do Gemini
   é gasta. Se falhar, a tela mostra o motivo.
3. Revise e **aprove** cada documento.
4. **Publique** a versão. Todos os documentos do rascunho precisam estar aprovados. A
   publicação copia os vetores e não gasta cota.

A primeira versão publicada é a `v0.01`.

### Números esperados

| Item | Instalação nova | Com a base curada publicada |
|---|--:|--:|
| `documents` e `document_files.files` | 0 | 29 |
| `chunks` | 0 | 162 (81 + 81) |
| `kb_versions` | 0 | 1 |
| `profiles` | 4 | 4 |
| `users` | 1 | 1 |
| `chunk_vectors` | 0 | 330 (165 + 165) |
| `vector_collections` | 0 | 2 (`kb_draft` e `kb_v0_01`) |

Para produção, siga o [DEPLOY-EC2.md](./DEPLOY-EC2.md#mongo-g6).

---

## 9. Consultar o banco

> **Só consulte.** Mudanças diretas não passam pelas regras do backend, não aparecem na
> auditoria e podem deixar os trechos e os vetores diferentes entre si.

### NoSQLBooster ou MongoDB Compass (ambiente local)

| Campo | Valor |
|---|---|
| Servidor e porta | `127.0.0.1`, `27017` |
| Tipo | Standalone / conexão direta |
| Usuário | `aurora_app` |
| Senha | `AURORA_MONGO_APP_PASSWORD`, no `.env` da raiz |
| Auth DB | **`aurora`** (não `admin`) |
| Mecanismo | `SCRAM-SHA-256` |
| SSL e SSH | desligados |

Para copiar a senha sem mostrá-la, no PowerShell, na pasta do projeto:

```powershell
$p = (((Get-Content .env) -match '^AURORA_MONGO_APP_PASSWORD=') -replace '^[^=]+=','')[0].Trim(); Set-Clipboard -Value $p; "Copiada: $($p.Length) caracteres"
```

### mongosh (sem instalar nada)

```bash
docker compose exec mongo mongosh -u aurora_app --authenticationDatabase aurora aurora
```

Ele pede a senha. Na EC2, acrescente `sudo` e `-f docker-compose.prod.yml`.

### Consultas úteis

```javascript
// Qual versão o chat está usando?
db.kb_state.findOne()

// Versões publicadas, sem a lista longa de documentos
db.kb_versions.find({}, { document_ids: 0 })

// Trechos por escopo
db.chunks.aggregate([{ $group: { _id: "$kb_version", total: { $sum: 1 } } }])

// Vetores por grupo
db.chunk_vectors.aggregate([{ $group: { _id: "$collection", total: { $sum: 1 } } }])

// Vetores de um trecho, sem o conteúdo binário
db.chunk_vectors.find({ collection: "kb_v0_03", "metadata.doc_id": "cf-1988-art226" }, { vector: 0 })

// O que ainda impede a publicação
db.documents.find(
  { state: { $ne: "removed" }, $or: [{ state: { $ne: "draft" } }, { review_status: { $ne: "approved" } }] },
  { source_id: 1, title: 1, state: 1, review_status: 1, failure_reason: 1 }
)

// Trechos de um documento no rascunho
db.chunks.find({ kb_version: "draft", doc_id: "cf-1988-art226" }, { section: 1, citable_text: 1 })

// Últimos 20 eventos da auditoria
db.audit_log.find().sort({ at: -1 }).limit(20)

// Usuários, sem hash nem sal
db.users.find({}, { password_hash: 0, password_salt: 0, encryption_salt: 0 })
```

O campo `vector` aparece como dado binário, não como lista de números. É o esperado.

---

## 10. Backup, restauração e migração

O backup leva o banco `aurora` inteiro: textos, arquivos originais, acessos e **vetores**.

### Fazer backup

```bash
sh infra/mongo/backup.sh
```

Cria `backups/aurora-<data>.archive.gz` e um `.sha256` para conferência.

> O backup contém hashes de senha, a auditoria e os dados cifrados das relatoras.
> Guarde-o com o mesmo cuidado das senhas e **nunca o envie ao git**.

### Restaurar

**Apaga o banco `aurora` atual** e coloca o backup no lugar:

```bash
sh infra/mongo/restore.sh backups/ARQUIVO.archive.gz --confirmar
docker compose restart backend
```

O reinício faz o backend reler a base. Se o backup for anterior a 26/12/2026, ele não tem
vetores ou tem os do modelo antigo: [reconstrua os vetores](#reconstruir-os-vetores)
depois.

### Mudar de máquina

```mermaid
flowchart LR
    A["Máquina antiga<br/>backup.sh"] --> B["Copiar .archive.gz<br/>e .sha256"]
    B --> C["Máquina nova<br/>.env novo e<br/>só o mongo"]
    C --> D["restore.sh"]
    D --> E["Subir o restante"]
```

Na máquina nova, com o código e o `.env` prontos:

```bash
docker compose up -d --wait mongo
sh infra/mongo/restore.sh backups/ARQUIVO.archive.gz --confirmar
docker compose up -d --build
```

- As senhas do **Mongo** são as da máquina nova: o `aurora_app` não vai no backup.
- As senhas da **aplicação** vêm do backup: a equipe entra com as mesmas de antes.

Este caminho foi testado em 26/12/2026 com volume vazio: documentos, trechos,
vetores e versão ativa voltaram iguais, e o chat citou as fontes sem gerar vetor nenhum.

Na EC2, use os comandos do [DEPLOY-EC2.md](./DEPLOY-EC2.md#mongo-g6): os
scripts de `infra/mongo/` não são copiados para lá pelo deploy.

---

## 11. Manutenção

### Reconstruir os vetores

O backend nunca refaz vetores sozinho: na subida, só avisa no log quando faltam. **O script
gasta a cota do Gemini**, um texto por vetor.

**Só o que falta** ou foi feito com outro modelo:

```bash
docker compose exec backend python scripts/rebuild_vector_index.py --missing
docker compose restart backend
```

**Todos,** mesmo os que existem:

```bash
docker compose exec backend python scripts/rebuild_vector_index.py                # tudo
docker compose exec backend python scripts/rebuild_vector_index.py --scope v0.03  # uma versão
```

Cada grupo é apagado e refeito, e isso gasta a cota do Gemini. Enquanto o da versão ativa
é refeito, o chat pode achar menos fontes: prefira um horário de pouco uso.

### Trocar a senha do `aurora_app`

Mudar só o `.env` **não funciona**: ele só é lido pelo Mongo na criação do banco.

1. Entre como root:
   `docker compose exec mongo mongosh -u root --authenticationDatabase admin aurora`
2. Rode `db.changeUserPassword("aurora_app", passwordPrompt())` e digite a senha nova.
3. Atualize o `.env` (na EC2, `mongo.env` e `backend.env`).
4. Rode `docker compose up -d`.

### Atualizar versões

| O quê | Cuidado |
|---|---|
| MongoDB | Faça backup e leia as notas de versão: a volta para uma versão principal anterior pode não ser possível. Mude nos **dois** composes |
| Modelo de vetores | Mude em `embedding_model/gemini.py` e rode a avaliação (`src/backend/evals/v1_2/run_vector_eval.py`) para acertar a similaridade mínima. Depois do deploy, rode a [reconstrução](#reconstruir-os-vetores) com `--missing` |

### Recomeçar do zero

> **Apaga tudo sem volta:** documentos, versões, usuários e auditoria. Faça backup antes.

```bash
docker compose down -v
docker compose up -d
```

Sem o `-v`, `docker compose down` mantém os dados.

---

## 12. Problemas comuns

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| `Authentication failed` no NoSQLBooster | Auth DB como `admin`, ou senha errada | Use Auth DB `aurora` e copie a senha de novo |
| `Authentication failed` no backend após mudar o `.env` | A senha no Mongo continua a antiga | [Trocar a senha do `aurora_app`](#trocar-a-senha-do-aurora_app) |
| `defina AURORA_MONGO_ROOT_PASSWORD no .env` | Falta o `.env` da raiz | Passo 2 da [montagem](#8-montar-o-ambiente-do-zero) |
| Mongo não sobe, erro do WiredTiger | Dados numa pasta do Windows (`/mnt/c`) | Use o volume do Docker ou uma pasta Linux |
| Mongo não sobe, `Illegal instruction` | Processador sem AVX | Use outra máquina ou tipo de instância |
| Backend não sobe: `Mongo indisponível` | Contêiner do Mongo parado ou ainda subindo | `docker compose up -d` |
| Backend não sobe: `GEMINI_API_KEY não definida` | Falta a chave em `src/backend/.env` (ou `backend.env`) | Passo 3 da [montagem](#8-montar-o-ambiente-do-zero) |
| Log: `sem vetores, busca só por palavras` | Gemini fora do ar, cota esgotada, chave inválida ou vetores ainda não gerados | O motivo está entre parênteses no log. Se os vetores não foram gerados, [reconstrua](#reconstruir-os-vetores) |
| Log: `faltam vetores de …` | Backup sem vetores ou troca de modelo | [Reconstrua os vetores](#reconstruir-os-vetores) com `--missing` |
| Documento novo fica como falha | A tela mostra o motivo; o log detalha (`cota diária esgotada`, `HTTP 403`…) | Corrija a causa e use **tentar de novo**. A cota diária se renova por volta das 5h |
| Chat responde `503` | **LLM fora do ar** ou falha ao ler a base no Mongo | Veja `docker compose logs backend`. Se for o LLM, tente de novo |
| "Não encontrei uma fonte confiável" | Nenhuma versão publicada, ou a base não cobre o assunto | Não é erro: envie um documento sobre o tema e publique |
| Documento novo não aparece no chat | Está no rascunho | Aprove todos os documentos e publique |
| `409` ao publicar | Há documentos sem processar ou aprovar | A tela lista quais |
| Contêineres reiniciando na EC2 | Pouca memória | [Requisitos de máquina](#requisitos-de-máquina) |

Hoje o log não diz o motivo exato quando o `503` vem do LLM.

---

## 13. Segurança

- Mongo **sem porta pública**. Nunca abra a 27017 no *security group*.
- O backend usa o `aurora_app`, sem poder sobre outros bancos.
- Senhas com hash **scrypt** e sal por usuário; dados das relatoras cifrados com
  **AES-GCM**.
- A mensagem da usuária não é gravada na busca, mas **é enviada ao Google** para gerar o
  vetor, em qualquer motor que use a base do Mongo. No motor `llm`, vai também ao provedor
  do LLM. Mensagens que a triagem ou o limite de escopo já resolvem não chegam à busca.
- **Ative o faturamento da chave do Gemini** antes de receber relatos reais: no plano
  gratuito, o Google pode usar os textos.
- Troque a senha `admin` logo após a primeira subida.

**Limitações atuais:**

- Os documentos, os metadados e a auditoria **não** são cifrados no disco.
- O Mongo roda como servidor único, sem réplica: não há cópia automática. O backup é
  manual.
- As sessões ficam em memória: reiniciar o backend desconecta todos.

---

## 14. Onde está no código

Caminhos a partir de `src/backend/src/aurora_backend/`, salvo indicação.

| Assunto | Arquivo |
|---|---|
| Conexão e índices do Mongo | `shared/persistence/mongo.py` |
| Vetores: gravação e busca | `shared/persistence/vector_index/mongo.py` |
| Ordem de subida | `lifespan.py` |
| Documentos, trechos e GridFS | `contexts/knowledge_admin/services/documents/` |
| Extração e divisão em trechos | `contexts/knowledge_admin/services/extraction/` |
| Geração dos vetores | `contexts/knowledge_admin/services/processing/service.py` |
| Publicação e reconstrução | `contexts/knowledge_admin/services/versions/` |
| Vetores pelo Gemini | `contexts/conversation/services/embedding_model/gemini.py` |
| Busca por vetores e por palavras | `contexts/conversation/services/knowledge_base/` |
| Usuários e auditoria | `contexts/access/services/` |
| Dados das relatoras | `contexts/accounts/services/accounts/` |
| Backup e restauração | `infra/mongo/` (raiz do projeto) |
| Reconstrução dos vetores | `src/backend/scripts/rebuild_vector_index.py` (raiz do projeto) |

As decisões de projeto estão em
[plano-implementacao-gestao-usuarios-documentos.md](./docs/plano-implementacao-gestao-usuarios-documentos.md).
