# Locus

Sistema de chamada acadêmica com validação por geolocalização. O professor abre a chamada no painel, o aluno confirma no celular com o código do dia e a localização, e o Locus registra a presença, a auditoria e a frequência da turma.

O produto se chama **Locus**. Ele está dividido em três repositórios:

| Repositório | O que é | Endereço |
|---|---|---|
| `classroom-api` | API, banco, regras de negócio e tarefas em segundo plano | https://github.com/rodrigoacm10/classroom-api |
| `classroom-web` | Painel do professor e da administração | https://github.com/rodrigoacm10/classroom-web |
| `classroom-mobile` | Aplicativo do aluno | https://github.com/rodrigoacm10/classroom-mobile |

## O problema

A chamada em papel gasta tempo de aula e não impede que um colega responda por outro. Numa chamada digital simples, dezenas de alunos confirmam ao mesmo tempo, e o sistema não pode gravar a mesma presença duas vezes nem perder um registro. No fim do período, calcular a frequência da turma inteira vira uma conta grande.

## Como funciona

1. A instituição cadastra salas com um ponto no mapa e um raio. As turmas ficam ligadas a uma sala e a um professor.
2. O professor, ou um administrador, abre a chamada. O sistema gera um código de seis caracteres e uma janela de tempo. Os alunos matriculados que registraram o aplicativo recebem um aviso no celular.
3. O aluno informa o código. O aplicativo envia a localização. A API aceita a confirmação quando a chamada está aberta, o código confere, a matrícula está ativa e aquele aluno ainda não confirmou.
4. Localização ruim ou aparelho suspeito não bloqueiam o aluno. O registro entra como irregular e o professor valida ou rejeita depois.
5. Presença rejeitada conta como falta. O relatório de frequência mostra a taxa, quem está abaixo de 75% e a distância média das confirmações até a sala.

Há quatro papéis. O administrador gere a instituição, os membros e os convites. O coordenador consulta. O professor conduz as próprias turmas e as chamadas. O aluno confirma a presença e acompanha o próprio histórico. Uma mesma pessoa pode participar de mais de uma instituição e trocar de contexto depois do login.

## O que cada parte faz

**API.** Autenticação com token, recuperação de senha por código, instituições, salas, turmas, matrículas, chamadas, convites, membros, relatório de frequência e registro do token de notificação. A confirmação duplicada é barrada por uma restrição única no banco. O aviso de chamada, o fechamento das chamadas vencidas e a limpeza de fotos pendentes rodam em segundo plano.

**Painel web.** Login, escolha da instituição, dashboard, salas no mapa, turmas, abertura e acompanhamento da chamada, auditoria da presença, alunos, membros, convites, relatório com exportação e configurações da instituição. Professor e aluno que abrem uma rota restrita, como Convites, veem acesso negado.

**Aplicativo.** Login, escolha da instituição, aviso de chamada, confirmação com código, GPS e foto opcional, histórico e perfil. O aviso de chamada está disponível no Android. O iOS fica de fora desta versão porque exige conta paga de desenvolvedor Apple.

A distância entre o aluno e a sala é calculada com Haversine. O PostGIS entra no índice espacial da sala, para a consulta geográfica não varrer a tabela inteira.

## Processamento do relatório

O relatório de frequência é o componente de processamento do projeto. Cada aluno é calculado sem depender dos outros. A geração tem três fases.

1. A API lê a turma uma vez e sobe os dados para a memória. Essa fase é de entrada e saída e roda em sequência.
2. O cálculo de cada aluno acontece em paralelo: presenças, faltas, confirmações irregulares e a distância de cada confirmação até a sala, pela fórmula de Haversine. A função não acessa banco nem rede.
3. A API junta os resultados: média da turma, quantidade de alunos abaixo de 75% e a lista ordenada pela frequência.

A resposta traz `strategy_used`, `workers_used` e `duration_ms`. Os mesmos números ficam gravados no log da geração.

A estratégia é escolhida na subida do processo, pelas variáveis `REPORT_STRATEGY` e `REPORT_MAX_WORKERS` do `.env`. Trocar o valor exige reiniciar a API, seja o `uvicorn` ou o executável `locus-api`. Um valor desconhecido em `REPORT_STRATEGY` cai no pool de processos.

| `REPORT_STRATEGY` | Como calcula |
|---|---|
| `sequential` | Um aluno de cada vez, no próprio processo da API. É a base para medir o ganho das outras. Usa um worker. |
| `process_pool` | Padrão. Abre vários processos do sistema operacional. Cada um tem o próprio interpretador e o próprio GIL, e o sistema os coloca em núcleos diferentes. O Haversine roda em Python puro, porque a função precisa ser enviada ao processo. No Linux o pool usa `fork`: os filhos herdam os dados já carregados e cada um recebe só o índice do aluno. Se o pool falhar, o cálculo segue em sequência. |
| `thread_pool_numpy` | Abre várias threads no mesmo processo. Elas compartilham a memória, então não há cópia dos dados entre processos. O Haversine vetorizado do NumPy é implementado em C e solta o GIL durante a conta, e por isso as threads calculam ao mesmo tempo. Com Python puro, thread só alternaria de contexto. |

`REPORT_MAX_WORKERS=0`, o padrão, usa a quantidade de núcleos que o processo realmente pode ocupar. No Linux isso vem de `sched_getaffinity`, que respeita o limite do container. Um número maior que zero fixa o tamanho do pool. CUDA e OpenCL não são usados: o ambiente de publicação não oferece GPU, e a carga é de muitos cálculos pequenos, bem atendida por CPU.

Para gerar o relatório, um administrador ou professor abre a frequência da turma no painel. A API atende o mesmo pedido em `POST /subject-classes/{id-da-turma}/reports/frequency`.

Para comparar as três estratégias sem banco, com alunos e confirmações sintéticos:

```bash
uv run python scripts/benchmark_report.py --students 5000 --sessions 40 --intensity 40
```

O script mede só a fase de cálculo, com pool de processos e pool de threads em 2, 4 e 8 workers, imprime a tabela e grava um CSV. `--intensity` repete a conta de cada aluno. Um semestre real tem poucas distâncias, e a repetição faz o tempo de CPU aparecer acima do custo de criar os processos.

## Tecnologias

| Parte | Tecnologias |
|---|---|
| API | Python 3.12, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16 com PostGIS, Redis, Celery |
| Serviços | Firebase Cloud Messaging, Cloudflare R2 para as fotos, Resend para e-mail |
| Painel | Next.js 16, React 19, TypeScript, Tailwind CSS 4, Leaflet |
| Aplicativo | Expo, React Native, TypeScript, expo-router |

## Equipe

- Carlos Alberto Ramalho Bezerra Neto, Product Owner e Scrum Master
- Rodrigo Andrade Cavalcante Muniz, API, banco de dados e regras de negócio
- Eliel Lucas Trajano Neto, aplicativo, painel e documentação

## Como rodar

Suba nesta ordem: banco e Redis, API, worker, painel e aplicativo. Os três repositórios ficam em pastas irmãs.

Requisitos: Docker e Docker Compose, Python 3.12, [uv](https://docs.astral.sh/uv/), Node.js 20 ou superior e npm. O aviso de chamada no celular pede um aparelho Android ou um build de desenvolvimento. O Expo Go não entrega o token nativo do Firebase.

### 1. API (`classroom-api`)

```bash
git clone https://github.com/rodrigoacm10/classroom-api.git
cd classroom-api
uv sync
cp .env.example .env
docker compose up -d
uv run alembic upgrade head
```

O Compose sobe PostgreSQL com PostGIS na porta 5432, Redis na porta 6379 e o Jaeger na porta 16686. A tela dos traces fica em http://localhost:16686. Para a API enviar os spans, `OTEL_EXPORTER_OTLP_ENDPOINT` no `.env` precisa ser `http://localhost:4318`. Vazio desliga o export. O `.env.example` já aponta para esse banco local. Troque `JWT_SECRET`. E-mail, Firebase e Cloudflare R2 só são necessários para convite, aviso de chamada e foto. Sem essas chaves, login, turmas e chamada no painel seguem funcionando.

Dados de demonstração, se quiser o painel preenchido:

```bash
uv run python scripts/seed_dashboard_data.py
```

API e worker, em terminais separados:

```bash
uv run uvicorn src.main:app --reload
uv run celery -A src.infra.tasks.celery_app worker -B -l info
```

A API fica em http://localhost:8000. A documentação interativa fica em http://localhost:8000/docs.

O worker com `-B` também liga o agendador: fecha chamadas vencidas e limpa fotos de evidência que ficaram pendentes. Sem esse processo, o aviso não sai e a chamada não fecha sozinha.

### Executáveis

O `uv run` continua sendo o jeito de desenvolver. Para subir a API e o worker sem o ambiente Python instalado na máquina de destino, o Nuitka compila dois pontos de entrada em binários Linux de arquivo único.

O `src/run_api.py` vira `dist/locus-api`. Ele sobe o Uvicorn com a aplicação FastAPI. O endereço vem de `HOST` (padrão `0.0.0.0`) e a porta de `PORT` (padrão `8000`).

O `src/run_worker.py` vira `dist/locus-worker`. Ele sobe o worker do Celery. Sem argumentos, também liga o agendador (`-B`, log em `info`): fecha chamadas vencidas e limpa fotos de evidência que ficaram pendentes.

A compilação embute o código da API, os templates de e-mail e as bibliotecas que o processo carrega pelo nome, entre elas o driver do PostgreSQL, o cliente do Redis e o hash de senha. PostgreSQL, Redis e o `.env` ficam de fora. O binário lê o `.env` da pasta em que é executado e se conecta ao banco e ao Redis que já estiverem no ar.

O modo é um arquivo só. A compilação usa um job por vez e o modo de pouca memória, para caber numa máquina limitada. No Linux o Nuitka precisa do patchelf para ajustar o caminho das bibliotecas. Se ele não estiver instalado, o script baixa uma cópia em `.tools/`. Avisos de `Duplicate data file` significam que um arquivo de dados já tinha sido incluído. O Nuitka ignora a cópia repetida e segue. O executável gerado neste Linux pede glibc 2.38 ou mais recente. Um `.exe` de Windows tem de ser compilado no Windows, com o mesmo script.

A compilação pede gcc e os cabeçalhos do Python 3.12, e demora.

```bash
uv run python scripts/build_executables.py
```

Para gerar só um dos dois:

```bash
uv run python scripts/build_executables.py api
uv run python scripts/build_executables.py worker
```

Os arquivos saem em `dist/locus-api` e `dist/locus-worker`. Rode os dois a partir da pasta `classroom-api`, com o Compose no ar e as migrações já aplicadas:

```bash
./dist/locus-api
./dist/locus-worker
```

O worker já sobe com o agendador. Na primeira execução ele grava `celerybeat-schedule.db` na pasta atual, para lembrar a última vez que cada tarefa periódica rodou. Esse arquivo não entra no Git.

Testes e benchmark do relatório:

```bash
uv run pytest
uv run python scripts/benchmark_report.py --students 5000 --sessions 40 --intensity 40
```

Os testes de ponta a ponta esperam um PostgreSQL de teste em `localhost:5432`, no banco `classroom_test`, com o mesmo usuário do Compose (`classroom` / `classroom`).

### 2. Painel web (`classroom-web`)

Com a API já no ar:

```bash
git clone https://github.com/rodrigoacm10/classroom-web.git
cd classroom-web
cp .env.example .env.local
npm install
npm run dev
```

Abra http://localhost:3000. `NEXT_PUBLIC_API_URL` aponta para http://localhost:8000. O painel não tem banco próprio.

```bash
npm run lint
npx tsc --noEmit
```

### 3. Aplicativo (`classroom-mobile`)

Com a API já no ar:

```bash
git clone https://github.com/rodrigoacm10/classroom-mobile.git
cd classroom-mobile
cp .env.example .env
npm install
npx expo start
```

`EXPO_PUBLIC_API_URL` é o endereço da API, sem barra no final.

| Onde o app roda | Valor de `EXPO_PUBLIC_API_URL` |
|---|---|
| Emulador Android | `http://10.0.2.2:8000` |
| Simulador iOS ou navegador | `http://localhost:8000` |
| Celular na mesma rede Wi-Fi | `http://IP-DA-MAQUINA:8000` |

O aplicativo não tem banco próprio. Para o aviso de chamada, use um build de desenvolvimento no Android, com o arquivo de credenciais do Firebase configurado na API (`FIREBASE_CREDENTIALS_PATH` ou `FIREBASE_CREDENTIALS_JSON`).

## Estrutura

```text
classroom-api/
  src/modules/    autenticação, chamada, matrícula, relatório, convite, notificação
  src/infra/      banco, Celery e integrações
  src/security/   token e permissões
  alembic/        migrações
  tests/          testes unitários, de integração e de ponta a ponta

classroom-web/
  src/app/        rotas do login e do painel
  src/modules/    telas de cada funcionalidade
  src/services/   chamadas à API

classroom-mobile/
  src/app/        login, instituição, início, chamada, histórico e perfil
  src/lib/        cliente da API, notificação e foto
  src/services/   chamadas à API
```
