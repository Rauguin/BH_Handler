<p align="center">
  <img src="caramelo.jpeg" alt="Caramelo Storm" width="160">
</p>

<h1 align="center">BH_Handler</h1>

<p align="center">
  <a href="README.md">English</a> · <strong>Português</strong>
</p>

<p align="center">
  <strong>Gerenciador de sessões para o BloodHound CE — pacote Kali ou Docker Compose.</strong><br>
  Mantém vários domínios/engajamentos separados e atemporais — cada sessão é um par
  independente (banco PostgreSQL + grafo Neo4j) — e troca entre eles com um comando.
</p>

<p align="center">
  <em>Feito por <strong>Avocado</strong> · equipe <strong>Caramelo Storm</strong></em><br>
  <a href="https://www.linkedin.com/in/rafael-raugi/">💼 LinkedIn</a> ·
  <a href="https://www.youtube.com/@avocado-shell">📺 YouTube @avocado-shell</a>
</p>

---

O BloodHound CE do pacote Kali usa **um único** banco PostgreSQL + Neo4j. Ao analisar
um novo domínio você precisa **limpar tudo** e perde o anterior. O `BH_Handler` resolve
isso: cada **sessão** vira um snapshot independente (dump do PostgreSQL + tarball do
diretório de dados do Neo4j) guardado em disco. Você cria, salva, troca e retoma
engajamentos **sem mexer no BloodHound na mão** — sai de "um domínio por vez" para
"quantos engajamentos quiser, lado a lado".

> 🔒 **Privacidade:** os snapshots ficam em `~/.bloodhound-sessions/` do seu usuário
> e contêm dados coletados do cliente (usuários, grupos, ACLs do AD). **Não versione
> sessões reais** — o `.gitignore` já cobre isso. Use em máquina/rede isolada e
> expurgue (`del`) o que não precisar mais.

> As mensagens e a ajuda da ferramenta são em inglês; esta página documenta tudo em
> português.

## O que ele faz

- **Sessões nomeadas** — cada engajamento/domínio num par PostgreSQL + Neo4j próprio.
- **Snapshot consistente** — para os serviços, faz `pg_dump -Fc` + `tar` do data dir
  do Neo4j, e devolve a posse dos arquivos ao seu usuário.
- **Troca atômica** — `use <nome>` restaura os dois bancos e religa o BloodHound.
- **Scratch** — um modo "sem nome" para análises rápidas e descartáveis.
- **Dois backends** — `local` (pacote Kali) e `docker` (docker-compose oficial da
  SpecterOps), com os mesmos comandos e o **mesmo formato de sessão**.
- **Zero hardcode** — no `local` lê `/etc/bhapi/bhapi.json` e `/etc/neo4j/neo4j.conf`;
  no `docker` lê o compose resolvido (`docker compose config`): projeto, volumes,
  usuário/banco do PostgreSQL e porta publicada.
- **Root só quando precisa** — o `local` se auto-eleva com sudo; o `docker` roda como
  seu usuário (basta estar no grupo `docker`).
- **Erro já vem com a solução** — se faltar o BloodHound, o setup inicial, o Docker ou
  o compose, a mensagem traz os comandos prontos para copiar e colar.

## Backends

| | `local` | `docker` |
|---|---|---|
| Serviços | `pg_ctlcluster` + `neo4j` + `bhapi` | `docker compose up/stop` |
| PostgreSQL | `runuser -u postgres pg_dump/pg_restore` | `docker compose exec app-db pg_dump/pg_restore` |
| Neo4j | `tar` direto no data dir | `tar` num container descartável do `graph-db` com o mesmo volume |
| Root | sim (auto-sudo) | não |
| `stop` | para bhapi + Neo4j (PostgreSQL segue de pé) | para todos os containers (volumes preservados) |

**O padrão é o `local`.** O Docker só entra quando você escolhe, por um destes caminhos
(o primeiro que existir vence):

1. Flag: `--docker`, `--local` ou `--compose-file PATH` (implica `--docker`)
2. Variável: `BH_BACKEND=docker|local` (e `BH_COMPOSE_FILE=PATH` para apontar o compose)
3. `~/.bloodhound-sessions/config.json` — **gravado automaticamente quando você passa
   uma flag**, então basta escolher uma vez. Para voltar ao padrão: `--local`

Com `--docker`, o compose é procurado sozinho: subindo a partir do diretório atual, em
`./bloodhound/`, `~/bloodhound/` e `~/.config/bloodhound/`.

```bash
./BH_Handler.py up                 # local (padrão)
./BH_Handler.py --docker status    # escolhe o docker (fica salvo)
./BH_Handler.py new acme           # continua no docker
./BH_Handler.py --local up         # volta pro pacote Kali (fica salvo)
```

> ⚠️ Os dois backends publicam a UI em `127.0.0.1:8080` — não rode os dois ao mesmo tempo.
> Cada backend tem o seu banco vivo e, por isso, a **sua própria sessão ativa**
> (`active.local` / `active.docker`): um comando no Docker nunca salva por cima da
> sessão que está ativa no pacote local, e vice-versa.
> Snapshots são portáveis entre backends (mesmo `pg.dump` + `neo4j_data.tar.gz`), mas o
> restore cruzado depende das versões de PostgreSQL/Neo4j serem compatíveis: um dump
> restaura em PostgreSQL igual ou mais novo, não em mais antigo.

## Como rodar

```bash
cd BH_Handler
./BH_Handler.py up              # sobe os serviços e RETOMA a sessão ativa
./BH_Handler.py new acme        # cria uma sessão LIMPA "acme" e troca pra ela
./BH_Handler.py list            # lista todas as sessões (marca a ativa)
./BH_Handler.py use cliente-x   # troca para uma sessão salva (carrega os dados)
./BH_Handler.py save            # checkpoint da sessão ativa
./BH_Handler.py status          # estado dos serviços e da sessão ativa
```
No `local` o script se auto-eleva com `sudo`; abra `http://127.0.0.1:8080`.
Login: `admin / admin` no pacote Kali. No Docker, cada banco novo (`new`/`clean`) gera
uma senha inicial aleatória — o `BH_Handler` lê dos logs do container e mostra na tela.

<p align="center">
  <img src="print_use.png" alt="BH_Handler subindo os serviços e mostrando o status da sessão ativa" width="720">
  <br><sub>Subindo os serviços e checando o <code>status</code> da sessão ativa.</sub>
</p>

<p align="center">
  <img src="print_stop.png" alt="Ciclo stop / status / up: serviços param e religam retomando a sessão ativa" width="720">
  <br><sub>Ciclo <code>stop</code> → <code>status</code> → <code>up</code>: os serviços param (PostgreSQL
  segue de pé) e o <code>up</code> religa Neo4j + bhapi <strong>retomando a sessão</strong>.</sub>
</p>

## Comandos

<p align="center">
  <img src="print_help.png" alt="Saída do BH_Handler --help com a lista de comandos" width="720">
  <br><sub>Ajuda do BH_Handler (<code>./BH_Handler.py</code> sem argumentos ou <code>help</code>).</sub>
</p>


| Comando | Ação |
|---------|------|
| `up` (`start`) | Sobe os serviços e retoma a sessão ativa |
| `new <nome> [desc]` | Cria uma sessão **limpa** (vazia) e troca pra ela |
| `clean` (`reset`, `fresh`) | Zera os bancos vivos → scratch limpo (sem nome) |
| `use <nome>` (`switch`) | Troca para uma sessão salva (restaura os dados dela) |
| `list` (`ls`) | Lista todas as sessões (`*` = ativa) com tamanho e descrição |
| `save [nome]` | Salva o estado atual (na ativa, ou criando/usando `<nome>`) |
| `del <nome>` (`rm`) | Remove uma sessão salva |
| `rename <a> <b>` (`mv`) | Renomeia uma sessão |
| `stop` (`down`) | Para os serviços (ver tabela de backends) |
| `status` (`st`) | Backend, estado dos serviços e da sessão ativa |
| `help` | Ajuda |

## Requisitos

- Python 3 (stdlib apenas — **sem dependências externas**)
- **local:** Kali com o pacote oficial (`sudo apt install bloodhound`); binários
  `neo4j`, `pg_lsclusters`, `psql`, `runuser` no `PATH` (o script valida)
- **docker:** Docker + plugin `docker compose` v2, usuário com acesso ao daemon e o
  [docker-compose oficial](https://github.com/SpecterOps/BloodHound) (serviços
  `app-db`, `graph-db`, `bloodhound`)

### Primeira vez

Não precisa decorar: se faltar algum passo, o próprio `BH_Handler` mostra estes
comandos na mensagem de erro.

```bash
# local (padrão) — Kali
sudo apt update && sudo apt install -y bloodhound
sudo bloodhound-setup            # abre http://localhost:7474: entre com neo4j / neo4j e defina uma senha nova
sudoedit /etc/bhapi/bhapi.json   # grave essa senha em "neo4j" -> "secret"
./BH_Handler.py up
```

```bash
# docker (opcional)
sudo apt update && sudo apt install -y docker.io docker-compose
sudo systemctl enable --now docker
sudo usermod -aG docker $USER && newgrp docker
mkdir -p ~/bloodhound
curl -L -o ~/bloodhound/docker-compose.yml \
  https://raw.githubusercontent.com/SpecterOps/BloodHound/main/examples/docker-compose/docker-compose.yml
./BH_Handler.py --docker up
```

## Windows (via WSL2)

O BH_Handler é uma ferramenta Linux, mas roda **sem nenhuma alteração** dentro do
WSL2 — que é um kernel Linux real dentro do Windows. A interface web do BloodHound
(`http://127.0.0.1:8080`) fica acessível no navegador do Windows (o WSL2 encaminha o
localhost). O script mostra a URL no fim de cada comando; ele só abre o navegador
sozinho se o WSL tiver `xdg-open` ou `wslview` instalado.

**Setup (uma vez):**

```powershell
# PowerShell (admin)
wsl --install -d kali-linux
```

Depois, dentro do Kali WSL:

```bash
# Backend docker (recomendado no Windows)
# 1. Instale o Docker Desktop com integração WSL2 ativada
# 2. Baixe o docker-compose oficial do BloodHound:
mkdir -p ~/bloodhound
curl -L -o ~/bloodhound/docker-compose.yml \
  https://raw.githubusercontent.com/SpecterOps/BloodHound/main/examples/docker-compose/docker-compose.yml

# 3. Clone e rode o BH_Handler:
git clone https://github.com/Rauguin/BH_Handler.git ~/BH_Handler
cd ~/BH_Handler
./BH_Handler.py --compose-file ~/bloodhound/docker-compose.yml new acme
# Abra http://127.0.0.1:8080 no navegador do Windows
```

Para usar o backend local dentro do WSL, siga o bloco "local" de
[Primeira vez](#primeira-vez).

> O backend `docker` é o mais natural no Windows: não precisa de root e usa o Docker
> Desktop que já roda no host. Depois da primeira vez com `--compose-file` (ou
> `--docker`), a escolha fica gravada em `~/.bloodhound-sessions/config.json`.

## Como funciona (resumo técnico)

1. **Config real, não hardcode** — `local`: `bhapi.json` + `neo4j.conf`; `docker`:
   `docker compose config --format json`. Os defaults no código são só fallback.
   No `local`, o cluster PostgreSQL usado é o da **porta em que o BloodHound conecta**
   (`database.addr` do `bhapi.json`), e os comandos rodam com `--cluster versão/nome`.
   Assim o script continua certo depois de um upgrade do PostgreSQL
   (`pg_upgradecluster` deixa o cluster antigo instalado, em outra porta).
2. **Salvar** — para BloodHound + Neo4j (PostgreSQL fica no ar), `pg_dump -Fc` do banco
   e `tar czf` do data dir do Neo4j em `~/.bloodhound-sessions/sessions/<nome>/`,
   com `meta.json`. No Docker o `tar` roda em `docker compose run --rm graph-db`,
   que monta o mesmo volume. Os dois arquivos são gravados como temporários e só
   substituem os anteriores no final: se o dump ou o `tar` falhar, o snapshot que já
   existia continua inteiro.
3. **Restaurar** — valida o dump (`pg_restore --list`) **antes** de mexer no banco
   vivo, dropa/recria o banco e faz `pg_restore --no-owner`, extrai o tarball do Neo4j
   (preservando dono) e religa os serviços. Se o restore falhar e o banco ficar vazio,
   o comando para com erro em vez de seguir.
4. **Limpar** — recria o banco vazio e remove só o grafo `neo4j`, **preservando** o db
   `system` do Neo4j (mantém a autenticação) — o BloodHound re-migra o schema no boot.

## Estrutura
```
BH_Handler.py     o gerenciador (Python 3, stdlib; backends local e docker)
README.md         documentação em inglês (README.pt-BR.md = esta página)
caramelo.jpeg     logo da equipe
~/.bloodhound-sessions/        (criado em runtime; NÃO versionado)
  ├── active.local             sessão ativa no backend local
  ├── active.docker            sessão ativa no backend docker
  ├── config.json              backend + compose escolhidos via flag
  ├── sessions/<nome>/         pg.dump + neo4j_data.tar.gz + meta.json
  └── logs/bhapi.log
```

## Aviso

Ferramenta de apoio a **operações ofensivas autorizadas**. O BloodHound e os dados
que ele coleta (estrutura do Active Directory do cliente) só devem ser usados dentro
do escopo de uma **autorização por escrito**. Você é responsável pelo uso.

## Licença

[MIT](LICENSE) — uso autorizado apenas em assessments com autorização por escrito.

---

<p align="center">
  <sub>⚡ <strong>Caramelo Storm</strong> ·
  <a href="https://www.linkedin.com/in/rafael-raugi/">LinkedIn</a> ·
  <a href="https://www.youtube.com/@avocado-shell">YouTube @avocado-shell</a></sub>
</p>
