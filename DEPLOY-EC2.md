# Publicação do Aurora na AWS EC2

Este documento registra a configuração de publicação do Aurora na AWS usando
GitHub Actions, GitHub Container Registry (GHCR), Docker Compose e uma instância
EC2 com Amazon Linux 2023.

## Endereço publicado

- Aplicação: <http://ec2-3-137-205-13.us-east-2.compute.amazonaws.com>
- Região AWS: `us-east-2` (Ohio)
- Sistema da instância: Amazon Linux 2023, arquitetura `x86_64`
- Usuário SSH: `ec2-user`
- Diretório de implantação: `/opt/aurora`

O endereço acima usa HTTP na porta 80. HTTPS ainda não está configurado.

> [!WARNING]
> **A versão com MongoDB está no ar desde 26/12/2026 (`600d685`), com pouca folga de
> memória.** Antes de um deploy novo ou de enviar muitos documentos, leia
> [Tamanho da instância](#tamanho-da-instância).

## Arquitetura do deploy

O workflow [`.github/workflows/deploy.yml`](./.github/workflows/deploy.yml)
executa testes do backend e build do frontend. Se ambos forem aprovados, cria e
publica duas imagens privadas no GHCR:

- `ghcr.io/jeffgitwebapp/aurora-backend`
- `ghcr.io/jeffgitwebapp/aurora-frontend`

Em pushes para `release` (merge do PR `develop` → `release`), o workflow também se conecta à EC2 por SSH, copia
[`docker-compose.prod.yml`](./docker-compose.prod.yml), autentica a instância no
GHCR e atualiza os containers. As imagens implantadas recebem uma tag
correspondente ao SHA do commit. Tags de release no formato `v*` publicam
imagens, mas não executam o deploy na EC2.

Depois que a versão nova fica no ar, o workflow apaga da EC2 as imagens que nenhum
container usa, para o disco não encher. As versões anteriores continuam no GHCR:
voltar a uma delas exige baixá-la de novo.

Em produção, somente o frontend publica uma porta no host (`80`). O backend
fica disponível apenas na rede interna do Compose, e o Nginx do frontend
encaminha as chamadas `/api/` para ele.

Desde a G6, o Compose de produção também sobe o **MongoDB** (documentos da base,
versões publicadas, vetores da busca, acessos e auditoria), **sem porta no
host**. Os dados ficam em `/opt/aurora/data/mongo`; as senhas ficam em arquivos criados à mão na EC2
(veja [Mongo](#mongo-g6)), que o workflow confere mas nunca lê
nem reescreve.

## 1. Criar ou preparar a instância EC2

1. Na AWS, abra **EC2 → Instances** e crie uma instância com Amazon Linux 2023.
   A instância deste deploy é `x86_64`.
2. Selecione ou crie um par de chaves SSH e guarde o arquivo privado em local
   seguro. Ele será cadastrado como secret no GitHub; não o envie por mensagem
   nem o adicione ao repositório.
3. Use ou associe um Security Group com as regras necessárias:
   - **HTTP, TCP 80:** permita o tráfego dos visitantes que devem acessar a
     aplicação (por exemplo, `0.0.0.0/0`; inclua `::/0` se for servir IPv6).
   - **SSH, TCP 22:** limite a origem ao IP confiável necessário para
     administração ou ao runner usado no deploy. Runners hospedados pelo
     GitHub podem usar faixas de IP variáveis; não abra SSH para toda a
     internet apenas para contornar isso. Considere runner com IP de saída
     fixo ou AWS Systems Manager.
4. Confirme que a instância tem um endereço IPv4 público e DNS público. O DNS
   usado pela aplicação é:
   `ec2-3-137-205-13.us-east-2.compute.amazonaws.com`.
5. A conexão de administração usa o usuário `ec2-user`.

### Tamanho da instância

| Recurso | Mínimo antes do primeiro deploy | Recomendado | EC2 atual (26/12/2026) |
|---|---|---|---|
| Memória | 1 GB, com swap | 2 GB | 913 MB, com 500 MB de swap; 339 MB disponíveis com tudo no ar e pouco uso: **cabe, com folga pequena** |
| Disco | 4 GB livres | 8 GB livres | 3,2 GB livres de 8 GB, já com o Mongo e o swap: **cabe** |

O que ocupa o disco: Mongo 1,57 GB, backend 0,53 GB, frontend 0,07 GB e dados
iniciais 0,2 GB. A folga é para baixar versões novas e guardar backups.

**Swap.** A EC2 tem 500 MB de swap em `/swapfile`, criado em 26/12/2026 e registrado no
`/etc/fstab` para voltar quando a máquina reiniciar. Ele evita que um pico de memória
derrube um serviço, mas é bem mais lento que a memória: não substitui uma máquina maior.
O swap pode gravar no disco partes da memória, inclusive mensagens: antes de dados reais,
use um volume criptografado.

Para criar em outra máquina:

```bash
if [ -e /swapfile ]; then echo "PARE: /swapfile já existe"; else
sudo dd if=/dev/zero of=/swapfile bs=1M count=500 status=progress &&
sudo chmod 600 /swapfile &&
sudo mkswap /swapfile &&
sudo swapon /swapfile &&
sudo cp /etc/fstab /etc/fstab.bak-pre-swap &&
echo '/swapfile none swap sw,nofail 0 0' | sudo tee -a /etc/fstab; fi
free -h
sudo findmnt --verify
```

O aviso `non-bind mount source /swapfile is a directory or regular file` do `findmnt` é
normal. Só não reinicie a máquina se ele apontar **erros**.

Para desfazer:

```bash
sudo swapoff /swapfile && sudo sed -i '\#^/swapfile#d' /etc/fstab && sudo rm /swapfile
```

**Se ainda assim faltar memória** (containers reiniciando, `OOMKilled`), envie um documento
por vez e confira com `free -h`.

Se o disco voltar a faltar, há duas opções.

**Opção 1: aumentar só o disco.** Mantém a instância. Oito GB a mais custam
cerca de US$ 1 por mês (estimativa; confira o preço da região). O disco pode
crescer, mas não diminuir depois.

1. Na AWS, em **EC2 → Volumes**, crie um *snapshot* do volume da instância.
2. No mesmo volume, use **Actions → Modify volume** e informe o tamanho novo
   (por exemplo, de 8 para 16 GB).
3. Na EC2, veja o nome do disco e da partição raiz com `lsblk`. Depois, com os
   nomes que aparecerem (aqui, disco `nvme0n1` e partição 1; em outras instâncias, `xvda`):

   ```bash
   sudo growpart /dev/nvme0n1 1
   sudo xfs_growfs -d /
   df -h /
   ```

**Opção 2: MongoDB Atlas gratuito.** O Mongo sai da EC2, sem custo. Em troca, os
dados da equipe e da base ficam num serviço externo, o disco continua apertado
e o Compose de produção precisa ser adaptado. Não foi testado.

Confira antes do deploy, dentro da EC2 (só consulta):

```bash
free -h
df -h /
```

Ao aumentar uma instância existente:

- Faça antes um **snapshot** do volume.
- Trocar o tipo exige **parar** a instância: o site fica fora do ar nesse período.
- Sem um **Elastic IP**, o endereço público muda ao parar e iniciar. Nesse caso,
  atualize os secrets `EC2_HOST` e `EC2_KNOWN_HOSTS` e os endereços deste guia.
- Depois de aumentar o volume na AWS, confirme com `df -h /` que o sistema já
  enxerga o espaço novo; se não, é preciso estender a partição e o sistema de
  arquivos.

## 2. Instalar Docker Engine e Docker Compose v2 na EC2

Conecte-se à instância com SSH ou EC2 Instance Connect. No Amazon Linux 2023,
instale e inicie o Docker Engine:

```bash
sudo dnf install -y docker
sudo systemctl enable --now docker
sudo docker --version
```

O pacote `docker-compose-plugin` não estava disponível nos repositórios
configurados nessa instância. Por isso, instale o plugin Compose v2 manualmente
em um diretório global, para que também esteja disponível nos comandos `sudo`
do workflow:

```bash
sudo mkdir -p /usr/local/lib/docker/cli-plugins
sudo curl -fSL \
  https://github.com/docker/compose/releases/download/v5.6.0/docker-compose-linux-x86_64 \
  -o /usr/local/lib/docker/cli-plugins/docker-compose
sudo chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
sudo docker compose version
```

A instalação manual do Compose não é atualizada automaticamente. Para
atualizá-la, substitua a versão no endereço do download por uma versão desejada,
baixe o binário novamente para o mesmo caminho e confirme com
`sudo docker compose version`.

## 3. Validar a chave do host SSH

O workflow exige validação estrita da identidade SSH do servidor
(`StrictHostKeyChecking=yes`). O secret `EC2_KNOWN_HOSTS` deve conter a entrada
completa retornada por `ssh-keyscan` para o mesmo hostname cadastrado em
`EC2_HOST`, não apenas uma impressão digital `SHA256:...`.

1. Na EC2, obtenha a impressão digital da chave pública ED25519 do servidor:

   ```bash
   sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
   ```

2. Em um terminal confiável com OpenSSH, obtenha a entrada do hostname público:

   ```bash
   ssh-keyscan -T 10 -t ed25519 ec2-3-137-205-13.us-east-2.compute.amazonaws.com
   ```

3. Compare a impressão digital da chave obtida pelo `ssh-keyscan` com a
   impressão digital exibida na EC2. Só use a chave se forem iguais.
4. Cadastre a linha completa de `ssh-keyscan` em `EC2_KNOWN_HOSTS`. O primeiro
   campo precisa corresponder exatamente ao valor de `EC2_HOST`.

`ssh-keyscan` coleta a chave apresentada pelo host, mas não autentica o host
por si só. A comparação da impressão digital por um canal confiável é
necessária antes de confiar nessa entrada.

## 4. Criar token de leitura do GHCR

A EC2 precisa de credenciais para baixar as imagens privadas publicadas pelo
workflow.

1. No GitHub, acesse **Settings → Developer settings → Personal access tokens
   → Tokens (classic)**.
2. Gere um token classic com validade adequada e marque o escopo
   **`read:packages`**.
3. Se necessário, autorize o token para a organização proprietária dos pacotes
   e confirme que a conta tem acesso de leitura aos pacotes do Aurora.
4. Copie o token no momento da criação e guarde-o em um gerenciador seguro.
   Ele não deve ser colocado no código, no README, em logs ou em mensagens.

`read:packages` é a permissão que permite ao token baixar imagens do GitHub
Container Registry. Não é o nome de usuário. Para esta publicação, o usuário é
`jeffgitwebapp`.

## 5. Configurar os secrets do GitHub

No repositório, crie o environment **`production`** em
**Settings → Environments → New environment**. Dentro de
**Settings → Environments → production → Environment secrets**, cadastre:

| Secret | Valor |
| --- | --- |
| `EC2_HOST` | `ec2-3-137-205-13.us-east-2.compute.amazonaws.com` |
| `EC2_SSH_KEY` | Conteúdo da chave privada SSH autorizada para `ec2-user` |
| `EC2_KNOWN_HOSTS` | Linha completa do `ssh-keyscan`, após verificar a impressão digital |
| `GHCR_USERNAME` | `jeffgitwebapp` |
| `GHCR_READ_TOKEN` | Token classic com escopo `read:packages` |

Use **Environment secrets** do environment `production`, pois o job de deploy
declara `environment: production`. Nunca salve chave privada ou token em
`docker-compose.yml`, no workflow, em arquivos versionados ou na documentação.

## 6. Executar e acompanhar a publicação

O workflow é acionado por:

- push para a branch `develop` e PRs para `release`: só executam as verificações
  (`backend-tests` e `frontend-build`), sem publicar imagens nem implantar;
- push para a branch `release` (merge do PR `develop` → `release`): executa
  verificações, publica as imagens com a tag `latest` e realiza deploy na EC2;
- push de uma tag `v*`: executa verificações e publica imagens, sem implantar
  automaticamente na EC2;
- disparo manual (**Actions → Build and deploy Aurora → Run workflow**, escolhendo
  a branch em "Use workflow from"): executa verificações, publica as imagens com
  a tag `sha-<commit>` e realiza deploy dessa branch na EC2. A próxima publicação
  pela `release` volta a substituir essa versão.

O botão **Run workflow** só aparece quando este workflow, com `workflow_dispatch`,
está na branch padrão do repositório, e a branch escolhida também precisa ter
essa versão do arquivo.

Para publicar uma alteração:

1. Faça commit e push para `develop` e abra um PR de `develop` para `release`;
   o merge do PR dispara o deploy.
2. No GitHub, abra **Actions → Build and deploy Aurora**.
3. Confirme a aprovação dos jobs `backend-tests` e `frontend-build`.
4. Confirme a conclusão de `publish-images` e `deploy-ec2`.
5. Abra <http://ec2-3-137-205-13.us-east-2.compute.amazonaws.com> para validar a
   interface.

A publicação inicial foi concluída com sucesso na quarta tentativa da execução
[`aws` no GitHub Actions](https://github.com/jeffgitwebapp/aurora/actions/runs/40133253924).
As tentativas anteriores ajudaram a identificar e corrigir a configuração do
host SSH, a instalação do Docker/Compose na EC2 e as credenciais de leitura do
GHCR.

## 7. Verificar e administrar os containers

Conecte-se à EC2 e use estes comandos para verificar o estado:

```bash
cd /opt/aurora
sudo docker compose -f docker-compose.prod.yml ps
sudo docker compose -f docker-compose.prod.yml logs --tail=100
```

Para acompanhar logs em tempo real:

```bash
cd /opt/aurora
sudo docker compose -f docker-compose.prod.yml logs -f
```

Para conferir as imagens locais e o estado do serviço Docker:

```bash
sudo docker image ls
sudo systemctl status docker --no-pager
```

O arquivo `/opt/aurora/.env` é criado pelo workflow com o proprietário das
imagens e a tag do commit implantado. Ele é reescrito a cada deploy: não guarde
segredos nele. O arquivo Compose de produção define
reinício automático (`unless-stopped`) para os serviços.

### Mongo (G6)

Já configurado na EC2 atual. Os passos abaixo servem para uma máquina nova; confira
primeiro o [tamanho da instância](#tamanho-da-instância).

**Antes do primeiro deploy com o Mongo**, crie na EC2 os dois arquivos de
segredos. Sem eles, o passo `Prepare Mongo on EC2` do workflow para
com uma mensagem e a versão que está no ar continua rodando.

1. Gere duas senhas só com letras e números (a do `aurora_app` entra numa URI):

   ```bash
   openssl rand -hex 24   # senha do root do Mongo
   openssl rand -hex 24   # senha do aurora_app (usada pelo backend)
   ```

2. Crie `/opt/aurora/mongo.env` (só o root lê):

   ```bash
   sudo install -m 600 -o root -g root /dev/null /opt/aurora/mongo.env
   sudo nano /opt/aurora/mongo.env
   ```

   ```
   MONGO_INITDB_ROOT_PASSWORD=<senha do root>
   AURORA_MONGO_APP_PASSWORD=<senha do aurora_app>
   ```

3. Acrescente ao `/opt/aurora/backend.env` (crie como na seção do motor do chat,
   se ainda não existir) a URI com **a mesma senha do `aurora_app`** e a chave do
   Gemini, que gera os vetores da busca:

   ```
   AURORA_MONGODB_URI=mongodb://aurora_app:<senha do aurora_app>@mongo:27017/aurora?authSource=aurora
   GEMINI_API_KEY=<chave criada em https://aistudio.google.com/apikey>
   ```

   **Sem a `GEMINI_API_KEY` o backend não sobe**, em qualquer motor do chat e
   mesmo com o Claude como LLM. O workflow confere se a chave está no arquivo e, se
   faltar, para antes de trocar a versão no ar. Ele não testa se ela é válida.

   O Compose já define `AURORA_KB_SOURCE=mongo` e `AURORA_MONGODB_DATABASE`;
   não repita no arquivo.

4. Dispare o workflow (merge na `release` ou **Run workflow** escolhendo a
   branch). O workflow copia o script que cria o `aurora_app`
   (`/opt/aurora/mongo-init/`), cria as pastas de dados e sobe tudo.

**Primeira subida (pastas de dados vazias).** O Mongo cria o usuário
`aurora_app`; o backend cria os perfis e o admin `jjs@cesar.school` com a senha
padrão `admin` e troca obrigatória. **O deploy não cadastra documentos nem gera
vetores:** a subida leva segundos e o log mostra:

```bash
cd /opt/aurora
sudo docker compose -f docker-compose.prod.yml logs backend | grep "aurora\.knowledge"
# aurora.knowledge: nenhuma versão publicada; o chat responde sem fontes
```

**Logo depois do deploy, troque a senha do admin:** abra
`http://<host>/admin/entrar`, entre com `jjs@cesar.school` e `admin` e defina a
senha nova. Até essa troca, qualquer pessoa que tentar a senha padrão entra
como administradora (o site está em HTTP e público). Para evitar essa janela,
defina `AURORA_BOOTSTRAP_ADMIN_PASSWORD=<senha provisória>` no `backend.env`
**antes** da primeira subida; ela também precisa ser trocada no primeiro acesso.

**Cadastre os documentos pela tela.** Até a primeira publicação, o chat responde que
não encontrou uma fonte confiável; a triagem de risco funciona normalmente. O passo a
passo está em
[Cadastrar os documentos](./BASE-VETORIAL.md#cadastrar-os-documentos). Os vetores são
gerados no envio, e o plano gratuito do Gemini aceita **1.000 textos por dia por
projeto**, somando os testes feitos em outras máquinas com a mesma chave. A base curada
inteira gasta 165.

Nas subidas seguintes, o que a equipe cadastrou continua em
`/opt/aurora/data`. Trocar as senhas depois exige `db.changeUserPassword` no
Mongo e a atualização dos dois arquivos; apagar `/opt/aurora/data/mongo` apaga
documentos, versões, acessos e auditoria.

**Consultar o Mongo.** Não há porta aberta (nem para a própria EC2). Use o
`mongosh` do container; ele pede a senha do root sem mostrá-la:

```bash
cd /opt/aurora
sudo docker compose -f docker-compose.prod.yml exec mongo \
  mongosh -u root --authenticationDatabase admin aurora
```

Prefira só consultar: mudanças diretas no banco não passam pelas regras do
backend nem entram na auditoria. As coleções de acesso guardam hash e salt das
senhas, nunca a senha.

**Backup e restauração.** O backup inclui os originais enviados (ficam no
próprio Mongo, em GridFS) e os vetores.

```bash
cd /opt/aurora
sudo install -d -m 700 /opt/aurora/backups
sudo docker compose -f docker-compose.prod.yml exec -T mongo \
  sh -c 'mongodump -u root -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin --db aurora --archive --gzip' \
  | sudo tee /opt/aurora/backups/aurora-$(date +%Y%m%d-%H%M).archive.gz >/dev/null

# Restaurar (substitui o banco aurora):
sudo cat /opt/aurora/backups/<arquivo>.archive.gz | sudo docker compose -f docker-compose.prod.yml exec -T mongo \
  sh -c 'mongorestore -u root -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin --drop --archive --gzip'
sudo docker compose -f docker-compose.prod.yml restart backend
```

Copie os backups para fora da EC2 (por `scp`) e guarde-os com o mesmo cuidado
das senhas.

**Recriar os vetores.** O backend só avisa no log quando faltam vetores ou são de outro
modelo. Para gerar o que falta (gasta a cota do Gemini; sem `--missing`, refaz todos):

```bash
sudo docker compose -f docker-compose.prod.yml exec backend python scripts/rebuild_vector_index.py --missing
sudo docker compose -f docker-compose.prod.yml restart backend
```

**Memória.** No teste local do Compose de produção (G6/T3), depois de algumas
perguntas ao chat: backend ~90 MB, Mongo ~200 MB (cache limitado a 0,25 GB),
frontend ~10 MB: **~300 MB no total**. Na EC2, em 26/12/2026, com pouco uso: backend
107 MB, Mongo 176 MB, frontend 4 MB (**~290 MB**). Confira com
`sudo docker stats --no-stream`.

### Motor do chat e LLM (v1.2)

O backend escolhe o motor do chat por variável de ambiente
(`AURORA_CHAT_ENGINE`): `fixtures` (padrão, frases de teste), `base` (base de
conhecimento sem LLM) ou `llm` (base de conhecimento com seleção e redação pelo
LLM). Essas variáveis e a chave do provedor ficam em `/opt/aurora/backend.env`,
**separado** do `/opt/aurora/.env`, que o workflow reescreve a cada deploy.
O Compose de produção liga o Mongo, então o arquivo precisa ter também a
`AURORA_MONGODB_URI` e a `GEMINI_API_KEY` (veja [Mongo](#mongo-g6)).

Criar o arquivo uma vez (só o root lê):

```bash
sudo install -m 600 -o root -g root /dev/null /opt/aurora/backend.env
sudo nano /opt/aurora/backend.env
```

Conteúdo para o modo `llm` com o Gemini gratuito:

```
AURORA_CHAT_ENGINE=llm
AURORA_LLM_PROVIDER=gemini
AURORA_LLM_MODEL=gemini-3.5-flash-lite
GEMINI_API_KEY=<chave criada em https://aistudio.google.com/apikey>
```

Para usar o Claude como LLM, troque as linhas `AURORA_LLM_*` por
`AURORA_LLM_PROVIDER=claude` e `AURORA_LLM_MODEL=claude-opus-5-5` e acrescente
`ANTHROPIC_API_KEY=<chave>`. **Mantenha a `GEMINI_API_KEY`**: ela continua
gerando os vetores. Nada no código muda.

Busca reformulada (F4, opcional, desligada por padrão): acrescente
`AURORA_AGENTIC_SEARCH=true` para o modelo poder pedir até 2 buscas extras com
termos técnicos quando a mensagem usa palavras do dia a dia. Cada busca extra é
mais uma chamada ao LLM (mais latência e mais consumo da cota). Valores aceitos:
`true`/`1` ou `false`/`0`; outro valor impede a subida do backend.

Aplicar uma mudança no arquivo sem novo deploy:

```bash
cd /opt/aurora
sudo docker compose -f docker-compose.prod.yml up -d --force-recreate backend
sudo docker compose -f docker-compose.prod.yml logs --tail=30 backend
```

O log de subida mostra o motor ativo, por exemplo
`aurora.chat_engine: base: versão ativa no Mongo, busca por vetores (BM25 de reserva) + seleção e redação por gemini/gemini-3.5-flash-lite`.
Se o motor for inválido ou faltar a chave, o backend não sobe e o log diz o
motivo; para voltar ao estado seguro, use `AURORA_CHAT_ENGINE=fixtures`.

Cuidados:

- Use uma chave do Gemini diferente da usada no desenvolvimento.
- No plano gratuito do Gemini, o Google pode usar os dados enviados para
  melhorar seus produtos: **só dados sintéticos**, nunca relatos reais. Isso vale
  também para o motor `base`, porque a pergunta vai ao Gemini para gerar o
  vetor. Ative o faturamento da chave antes do uso real.
- A cota gratuita é por projeto; com várias pessoas testando ao mesmo tempo,
  podem aparecer erros `503`, que o front mostra como erro técnico.
- Cada resposta com fonte leva cerca de 6 a 8 s (duas chamadas ao LLM).

## 8. Problemas encontrados e como identificar

- **`sudo: docker: command not found`**: Docker Engine não estava instalado na
  EC2. Instale o pacote `docker` e inicie o serviço com `systemctl`.
- **`No match for argument: docker-compose-plugin`**: o pacote não estava
  disponível nos repositórios configurados. Use a instalação manual do plugin
  Compose v2 descrita acima.
- **`Get "https://ghcr.io/v2/": denied`**: confira `GHCR_USERNAME`,
  `GHCR_READ_TOKEN`, validade do token, escopo `read:packages` e acesso da
  conta aos pacotes privados.
- **`Host key verification failed`**: confira se `EC2_KNOWN_HOSTS` contém a
  linha completa correspondente ao hostname em `EC2_HOST`, e se a impressão
  digital foi verificada.
- **`Falta /opt/aurora/mongo.env`**, **`Falta AURORA_MONGODB_URI em
  /opt/aurora/backend.env`** ou **`Falta GEMINI_API_KEY em
  /opt/aurora/backend.env`** no passo `Prepare Mongo on EC2`: crie
  os arquivos como em [Mongo](#mongo-g6) e dispare de novo.
- **Backend `unhealthy` na primeira subida com o Mongo**: veja
  `logs backend`. `Authentication failed` indica senha diferente entre
  `mongo.env` e a URI do `backend.env`; como o `aurora_app` só é criado com a
  pasta de dados vazia, corrigir a senha depois exige `db.changeUserPassword`
  (ou apagar `/opt/aurora/data/mongo` se ainda não houver nada a guardar).
- **Backend reiniciando com `GEMINI_API_KEY não definida`**: acrescente a chave ao
  `backend.env` e recrie o backend, como em [Motor do chat](#motor-do-chat-e-llm-v12).
- **Log `sem vetores, busca só por palavras`**: o chat continua respondendo, com
  menos acerto. O motivo aparece entre parênteses: cota, chave ou Gemini fora do ar.
- **Site indisponível apesar do deploy concluído**: confira se a regra TCP 80
  do Security Group permite o tráfego esperado, se os containers estão em
  execução e se o DNS público continua associado à instância.

## Segurança e limitações

- A aplicação está publicada em HTTP, sem TLS. Para uso com domínio ou dados
  reais, configure HTTPS e revise a arquitetura de segurança.
- A aplicação é uma demonstração: responde com base em fontes curadas, mas parte
  da base ainda não foi revisada. Não é aconselhamento nem um serviço real de
  atendimento.
- O backend não publica sua porta diretamente na internet: ele é acessível
  pela rede interna do Compose através do proxy do frontend.
- O Mongo também fica só na rede interna do Compose: nunca publique a porta dele.
- As senhas da equipe passam em HTTP (risco aceito para a demonstração, GD-03);
  troque a senha `admin` logo após a primeira subida.
- Proteja a chave SSH e o token do GHCR, rotacione-os se forem expostos e
  mantenha o SSH limitado a origens confiáveis.
