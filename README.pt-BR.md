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
  o compose, ou se as imagens do Docker não puderem ser baixadas, a mensagem traz os
  comandos prontos para copiar e colar.
- **Cópias lado a lado** — `view <nome>` abre uma cópia descartável de uma sessão salva
  ao lado da principal, em porta própria, para comparar duas coletas na mesma tela.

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
  <img src="Print-novos/use.png" alt="BH_Handler use: uma sessão salva é carregada e o Neo4j e o bhapi sobem" width="720">
  <br><sub><code>use</code>: a sessão salva é carregada e o BloodHound sobe em
  <code>http://127.0.0.1:8080</code>.</sub>
</p>

<p align="center">
  <img src="Print-novos/list.png" alt="BH_Handler list: as sessões salvas com data de criação e tamanho" width="651">
  <br><sub><code>list</code>: todas as sessões salvas, com data de criação e tamanho.</sub>
</p>

<p align="center">
  <img src="print_stop.png" alt="Ciclo stop / status / up: serviços param e religam retomando a sessão ativa" width="720">
  <br><sub>Ciclo <code>stop</code> → <code>status</code> → <code>up</code>: os serviços param (PostgreSQL
  segue de pé) e o <code>up</code> religa Neo4j + bhapi <strong>retomando a sessão</strong>.</sub>
</p>

## Comandos

<p align="center">
  <img src="Print-novos/help.png" alt="Saída da ajuda do BH_Handler com a lista de comandos" width="720">
  <br><sub>Ajuda do BH_Handler (<code>./BH_Handler.py</code> sem argumentos ou <code>help</code>).</sub>
</p>


| Comando | Ação |
|---------|------|
| `up` (`start`) | Sobe os serviços e retoma a sessão ativa |
| `new <nome> [desc]` | Cria uma sessão **limpa** (vazia) e troca pra ela |
| `clean` (`reset`, `fresh`) | Zera os bancos vivos → scratch limpo (sem nome) |
| `use <nome>` (`switch`) | Troca para uma sessão salva (restaura os dados dela) |
| `list` (`ls`) | Lista todas as sessões com tamanho e descrição; a ativa ganha um `*` e a URL enquanto o BloodHound está rodando |
| `save [nome]` | Salva o estado atual (na ativa, ou criando/usando `<nome>`) |
| `del <nome>` (`rm`) | Remove uma sessão salva |
| `rename <a> <b>` (`mv`) | Renomeia uma sessão |
| `stop` (`down`) | Para os serviços (ver tabela de backends) |
| `status` (`st`) | Backend, estado dos serviços e da sessão ativa |
| `view <nome>` | Abre uma cópia descartável de uma sessão salva, lado a lado (Docker, porta própria) |
| `view` | Lista as cópias abertas |
| `view --stop [nome]` | Fecha uma cópia, ou todas (a cópia é apagada) |
| `help` | Ajuda |

## Lado a lado: `view`

A instância principal guarda uma sessão por vez. O `view` abre **outro** BloodHound ao
lado dela, com uma cópia de uma sessão salva, para ter dois na mesma tela: por exemplo,
uma coleta de meses atrás ao lado da atual, para ver quais ACLs mudaram.

```bash
./BH_Handler.py use acme-2026-12      # instância principal, como sempre: http://127.0.0.1:8080
./BH_Handler.py view acme-2026-06     # cópia da coleta antiga: http://127.0.0.1:8081
./BH_Handler.py view                  # lista as cópias abertas
./BH_Handler.py view --stop           # fecha todas (ou: view --stop acme-2026-06)
```

<p align="center">
  <img src="Print-novos/view.png" alt="Primeiro view numa máquina sem o arquivo compose: o erro traz os comandos e, depois de rodá-los, a cópia sobe na porta 8081">
  <br><sub>Primeiro <code>view</code> numa máquina sem o arquivo compose: o erro traz os comandos
  para copiar e colar e, depois deles, a cópia sobe na porta 8081.</sub>
</p>

<p align="center">
  <img src="Print-novos/view2.png" alt="BH_Handler list com uma cópia rodando: a sessão ativa marcada em verde e a sessão com cópia aberta em laranja, com a URL da cópia" width="667">
  <br><sub><code>list</code> com uma cópia rodando: a sessão ativa em verde e a sessão com
  cópia aberta em laranja, com a URL da cópia.</sub>
</p>

- **Sempre no Docker, qualquer que seja o backend principal.** Cada cópia é um projeto
  compose próprio (containers, volumes e portas, a partir da 8081), então nunca toca na
  instância principal, que pode continuar no `local`. Precisa do Docker e do compose
  oficial; se faltar um deles, o erro mostra os comandos (bloco "docker" de
  [Primeira vez](#primeira-vez)). A primeira cópia também baixa as imagens do Docker:
  veja [Imagens do Docker](#imagens-do-docker).
- **É uma cópia, e é descartável.** Os arquivos da sessão são apenas lidos. Nada do que
  você fizer na cópia (marcações, queries salvas) é gravado de volta, e fechar a cópia
  a apaga. A imagem do BloodHound no Docker pode ser mais nova que o pacote Kali; nesse
  caso ela atualiza o banco da cópia ao abrir, mais um motivo para não gravar de volta.
- **Login:** o usuário e a senha do BloodHound da própria sessão, os mesmos que você usa
  depois de um `use`.
- **Cerca de 3,5 GB de RAM por cópia aberta** (medido em repouso). O `view` avisa quando
  há menos de 4 GB disponíveis.
- **Só o estado salvo.** A cópia da sessão ativa mostra o que foi salvo por último: rode
  `save` antes.
- **O `list` mostra o que está rodando.** A sessão com cópia rodando ganha um `*` laranja
  antes do nome e a URL da cópia no fim da linha; a sessão ativa ganha um `*` verde e a
  sua própria URL. Depois de um `stop` (ou com os containers da cópia parados) a marca
  some: o rodapé passa a dizer qual sessão continua carregada e que o `up` a traz de
  volta, e a cópia parada aparece como `[view stopped]`.
- `del` e `rename` recusam uma sessão com cópia aberta. Depois de um reboot os
  containers ficam parados: `view <nome>` traz a mesma cópia de volta.

## Requisitos

- Python 3 (stdlib apenas — **sem dependências externas**)
- **local:** Kali com o pacote oficial (`sudo apt install bloodhound`); binários
  `neo4j`, `pg_lsclusters`, `psql`, `runuser` no `PATH` (o script valida)
- **docker:** Docker + plugin `docker compose` v2, usuário com acesso ao daemon e o
  [docker-compose oficial](https://github.com/SpecterOps/BloodHound) (serviços
  `app-db`, `graph-db`, `bloodhound`). A primeira execução baixa as imagens: veja
  [Imagens do Docker](#imagens-do-docker)
- **view:** o mesmo que o **docker**, mesmo quando o backend principal é o `local`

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

### Imagens do Docker

O primeiro comando com `--docker`, ou o primeiro `view`, baixa as imagens que o compose
usa (BloodHound, PostgreSQL e Neo4j: perto de 2 GB em disco). Só as que faltam são
baixadas, uma de cada vez. Uma imagem que já está na máquina nunca é atualizada, então um
BloodHound `latest` mais novo não entra sozinho; para atualizar de propósito, rode você
mesmo o `docker pull` nela.

Se o download falhar, o erro traz as linhas abaixo. Na maioria das vezes a máquina não
alcança a internet: sem DNS, ou com problema de rota (por exemplo uma VPN ou rede de
laboratório que tomou a rota padrão).

```bash
getent hosts registry-1.docker.io    # sem resposta: sem DNS / sem internet
ip route show default                 # a rota padrão continua lá?
sudo apt update                       # falha também: é a rede ou a rota da máquina, não o Docker
```

Uma máquina sem internet nenhuma pode receber as imagens de outra que tenha. O erro
imprime estas linhas com os nomes exatos das imagens do seu compose; as de baixo são as
do arquivo oficial hoje.

```bash
# na máquina com internet
docker pull docker.io/specterops/bloodhound:latest
docker pull docker.io/library/postgres:18
docker pull docker.io/library/neo4j:4.4.42
docker save docker.io/specterops/bloodhound:latest docker.io/library/postgres:18 \
  docker.io/library/neo4j:4.4.42 | gzip > bloodhound-images.tar.gz

# copie o arquivo para a máquina sem internet e, nela:
docker load -i bloodhound-images.tar.gz
./BH_Handler.py --docker up          # ou: ./BH_Handler.py view <nome>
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
5. **View** — `docker compose -p bhview-<sessão>` com portas próprias dá uma segunda
   instância, independente, do mesmo compose. Os bancos sobem uma vez (para o Neo4j
   criar o seu próprio db `system`), o dump entra com `pg_restore`, e do tarball do
   Neo4j é extraído **só o grafo** (`databases/neo4j` + `transactions/neo4j`). A senha
   fica no db `system`, então uma sessão salva pelo pacote Kali abre com a senha que o
   container já tem.

## Estrutura
```
BH_Handler.py     o gerenciador (Python 3, stdlib; backends local e docker)
README.md         documentação em inglês (README.pt-BR.md = esta página)
caramelo.jpeg     logo da equipe
~/.bloodhound-sessions/        (criado em runtime; NÃO versionado)
  ├── active.local             sessão ativa no backend local
  ├── active.docker            sessão ativa no backend docker
  ├── config.json              backend + compose escolhidos via flag
  ├── views.json               cópias abertas (projeto e portas de cada uma)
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
