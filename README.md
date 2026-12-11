# Desafio Técnico — DevOps & Network

Solução completa para as duas partes do desafio técnico de automação de redes:

1. **Automação de Switch Cisco (GNS3 + Python + Interface Web):** gerenciamento de hostname e VLANs com backup atômico, manifesto JSON/SHA-256, suporte opcional a envio TFTP, validação em estado ativo e persistido, idempotência, verificação de conformidade e alertas.
2. **Planejamento de Automação de VPN IPSec (FortiGate ↔ Palo Alto):** proposta técnica detalhada com rede de túnel `169.255.1.0/30`, parâmetros Phase 1/2, APIs, estratégia de No-NAT, commit assíncrono, rollback seletivo, validação bilateral e exemplos em [docs/planejamento-vpn-ipsec.md](docs/planejamento-vpn-ipsec.md).

---

## Estrutura do Projeto

```text
desafio-devops-network/
├── .github/workflows/ci.yml        # Pipeline CI (Python 3.13: compileall + pytest)
├── backups/                        # Backups sanitizados publicados (.cfg) e manifestos (.manifest.json)
├── docs/
│   ├── 01 ... 17 *.png             # Registros históricos de etapas anteriores do desenvolvimento
│   ├── 18 ... 23 *.png             # Evidências visuais da homologação final no GNS3
│   ├── planejamento-vpn-ipsec.md   # Proposta de automação VPN IPSec (Parte 2 - túnel 169.255.1.0/30)
│   └── vpn-exemplos/               # Exemplos de referência (não homologados em firewalls reais)
│       ├── fortigate-vpn.conf      # Exemplo CLI FortiOS
│       ├── paloalto-vpn.txt        # Exemplo XML/CLI PAN-OS
│       ├── vpn_automation_example.py
│       └── test_vpn_connectivity.py
├── logs/                           # Logs locais e evidências sanitizadas (automacao.log / eventos.jsonl)
├── src/
│   ├── app.py                      # Interface Web em Streamlit (5 abas)
│   ├── switch_client.py            # Cliente SSH (Netmiko), lock POSIX, diff, idempotência, backup, persistência
│   ├── tftp_client.py              # Cliente TFTP (RFC 1350) com verificação de TID e retransmissão
│   ├── validators.py               # Validadores, parsers estritos Cisco IOS, conformidade e sanitização
│   ├── alerts.py                   # Log em arquivo, histórico JSONL com correlation_id e webhook sanitizado
│   └── config.py                   # Leitura de configurações via .env e parâmetros SSH determinísticos
├── tests/
│   ├── test_validations.py         # Testes de validadores, parsers, IDs estritos, conformidade e sanitização
│   ├── test_switch_client.py       # Testes de regressão do fluxo SSH/backup/idempotência/persistência
│   ├── test_app.py                 # Testes de regressão da interface Streamlit (AppTest)
│   ├── test_alerts.py              # Testes de log, JSONL e mascaramento de webhook
│   ├── test_tftp.py                # Testes de upload TFTP multibloco, erro e retransmissão
│   └── test_vpn_examples.py        # Testes com mocks para spec /30, rollback FortiGate, commit PAN-OS e conectividade
├── .env.example                    # Modelo de variáveis de ambiente
├── desired_config.json             # Padrão desejado operacional (SWITCH_AUTOMACAO, VLAN_DADOS, VLAN_VOZ, VLAN_SEGURANCA, GERENCIA)
├── CHANGELOG.md                    # Registro de versões e alterações
├── pyproject.toml
└── requirements.txt
```

---

## Requisitos e Padrão Operacional

- **Python:** compatível com `Python 3.13+` (validado no GitHub Actions com `Python 3.13` e em laboratório macOS com `Python 3.15.3`).
- **Configuração desejada operacional (`desired_config.json`):**
  - **Hostname:** `SWITCH_AUTOMACAO`
  - **VLAN `10`:** `VLAN_DADOS` — `Ethernet0/1` (`Et0/1`)
  - **VLAN `20`:** `VLAN_VOZ` — `Ethernet0/2` (`Et0/2`)
  - **VLAN `50`:** `VLAN_SEGURANCA` — `Ethernet0/3` (`Et0/3`) *(equivalente ASCII operacional na imagem Cisco testada; a aplicação preserva suporte à entrada `VLAN_SEGURANÇA` na validação e no frontend, acusando divergência antes de salvar caso o switch rejeite `Ç`)*
  - **VLAN `99`:** `GERENCIA` — `Ethernet0/0` (`Et0/0`, protegida contra alteração/remoção acidental)

---

## Arquitetura do Laboratório (GNS3)

- **Simulador:** GNS3 `3.0.6` executando em VM Linux (`gns3-host`, IP `192.168.139.128`) no OrbStack.
- **Nó e Imagem do Switch:** `IOU1` executando Cisco IOL L2 (`x86_64_crb_linux_l2-adventerprisek9-ms`, IOS-XE `26.02.1`, NVRAM configurada em `512 KB`).
- **Conectividade de Gerência:**
  - `Ethernet0/0` conectada ao nó `Cloud1` (`tap-gns3`, `10.77.77.1/30`).
  - SVI `Vlan99` (`GERENCIA`) configurada com `10.77.77.2/30`, SSHv2 habilitado e porta `2222` encaminhada em `192.168.139.128`.

---

## Como Executar

### 1. Criar ambiente virtual e instalar dependências

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configurar variáveis de acesso

Copie o modelo de configuração, restrinja as permissões e preencha as credenciais do laboratório:

```bash
cp .env.example .env
chmod 600 .env
```

Campos principais do `.env`:

```ini
SWITCH_HOST=192.168.139.128
SWITCH_PORT=2222
SWITCH_USER=admin
SWITCH_PASSWORD=sua_senha
SWITCH_SECRET=sua_senha_enable
MGMT_VLAN_ID=99
SSH_STRICT_HOST_KEY=false
SSH_KNOWN_HOSTS=
ALERT_WEBHOOK_URL=
TFTP_SERVER_IP=
TFTP_PORT=69
```

### 3. Iniciar a interface Web

> [!IMPORTANT]
> Execute a partir da raiz do repositório com o `.venv` ativado e encerre instâncias antigas do Streamlit na porta `8501` após atualizar arquivos em `src/`. Um processo iniciado antes de uma atualização mantém módulos Python antigos em memória e pode causar `ImportError`.

Para execução restrita à interface local (*loopback*):

```bash
source .venv/bin/activate
streamlit run src/app.py --server.address 127.0.0.1 --server.port 8501
```

Acesse `http://127.0.0.1:8501` e clique em **Conectar e Atualizar Dados** na barra lateral.

### 4. Executar os testes automatizados

```bash
python -m compileall -q src tests docs/vpn-exemplos
pytest -v
```

- **Suíte atual:** **42 testes automatizados** (`42 passed`), cobrindo validadores estritos (`R06`), parsers e comparação exata de bloco/VLAN (`R03`, `R04`), integridade de manifestos (`R01`), persistência em caminhos idempotentes (`R02`), interface Streamlit via `AppTest` (`R05`, `R10`), cliente TFTP com sockets UDP locais, alertas JSONL/webhook e scripts de referência da VPN IPSec com mocks (`R07`, `R13`).

---

## Decisões de Engenharia e Limitações Conhecidas

- **Adaptação operacional `VLAN_SEGURANÇA` → `VLAN_SEGURANCA` (imagem Cisco IOS-XE `26.02.1`):** testes empíricos no laboratório comprovaram que Python/Netmiko enviam UTF-8 corretamente, mas o parser CLI da imagem `x86_64_crb_linux_l2-adventerprisek9-ms` (`26.02.1`) aceita apenas ASCII de 7 bits em nomes de VLAN — rejeitando `Ç` em UTF-8 (`\x07` / gravando `VLAN_SEGURANCA`) e convertendo Latin-1 `0xC7` em `G` (`VLAN_SEGURANGA`). Essa limitação refere-se estritamente à imagem testada. A aplicação preserva suporte a `Ç`/`ç` em `validate_vlan_name` e no frontend, bloqueando `save_config()` com alerta claro caso o switch não preserve o texto desejado; `desired_config.json` adota `VLAN_SEGURANCA` para refletir o padrão operacional aceito pelo equipamento real.
- **Separação entre `running-config`/`startup-config` e `vlan.dat`:** em imagens Cisco IOS/IOL operando em modo VTP `Server`, o banco de VLANs reside em `vlan.dat` e não é listado integralmente no `startup-config`. A checagem de bloco `interface` no `startup-config` comprova a associação da porta, mas não substitui a verificação de `vlan.dat`; por isso, os retornos distinguem `operational_compliant`, `changed`, `saved_startup`, `persisted` e `persistence_status` (`confirmada`, `divergente`, `nao_verificada`, `parcial_startup_confirmado_vlan_dat_nao_verificado`), além de cada backup gravar um `.manifest.json` complementar com SHA-256 e snapshot de `show vlan brief`.
- **Capacidade de NVRAM no GNS3 (`IOU1`):** o tamanho padrão de `128 KB` mostrou-se insuficiente para reinjetar `startup-config` com a chave RSA-3072 no reinício; o nó `IOU1` foi ajustado para `512 KB`, preservando hostname, VLANs, portas e SSH após `stop` → `start`.
- **Concorrência e escopo de lock:** a automação utiliza lock interprocessos por arquivo (`fcntl.flock` em POSIX/macOS/Linux) e gravações atômicas para `desired_config.json` e pares backup/manifesto. Esse controle coordena execuções concorrentes no host local, sem bloquear edições simultâneas feitas diretamente na CLI/console do switch; ambientes multi-host requereriam lock distribuído.
- **Segurança operacional e TFTP:** recomenda-se `.env` com `chmod 600`, Streamlit em `127.0.0.1`, `SSH_STRICT_HOST_KEY=true` + `SSH_KNOWN_HOSTS` fora de laboratório isolado, TFTP restrito à rede local de gerência e uso de `allow_agent=False`/`use_keys=False` no Netmiko para evitar esgotamento do limite de tentativas SSH do IOS-XE. Previews e manifestos públicos mantêm segredos mascarados.

---

## Atendimento aos Requisitos do Desafio

| Escopo | Requisito | Implementação / Abordagem Utilizada | Arquivo / Evidência Correspondente | Status |
| :--- | :--- | :--- | :--- | :--- |
| **Parte 1** | Repositório Git público | Estrutura modularizada, `.gitignore` protegendo `.env` e backups brutos, CI e releases semânticas. | [README.md](README.md), [.github/workflows/ci.yml](.github/workflows/ci.yml) | Implementado |
| **Parte 1** | Automação Python | Cliente Netmiko SSH com validação prévia, aplicação por diferença (diff), idempotência, lock e tratamento de falhas parciais. | [src/switch_client.py](src/switch_client.py), [src/validators.py](src/validators.py) | Implementado |
| **Parte 1** | Frontend de configuração | Painel Streamlit com 5 abas, métricas com horário local, proteção à gerência, TFTP e comparador de backups (`diff`). | [src/app.py](src/app.py), [Evidência 18](docs/18%20-%20Painel%20Conectado%20e%20Horario%20Local%20v1.2.1.png) | Validado em laboratório |
| **Parte 1** | Configuração de VLANs | Criação, associação em modo access (`Et0/1`–`Et0/3`) e remoção com dupla confirmação (`show vlan brief` + `show vlan id`), preservando suporte a `Ç` no app e padrão operacional `VLAN_SEGURANCA` no equipamento. | [src/switch_client.py](src/switch_client.py), [desired_config.json](desired_config.json), [Evidência 18](docs/18%20-%20Painel%20Conectado%20e%20Horario%20Local%20v1.2.1.png) | Implementado com adaptação técnica |
| **Parte 1** | Alteração de hostname | Alteração via CLI com atualização de `base_prompt`, validação em `running-config`, idempotência e preservação do `SWITCH_AUTOMACAO`. | [src/switch_client.py](src/switch_client.py), [Evidência 21](docs/21%20-%20Execucao%20Idempotente%20Hostname%20v1.2.1.png) | Validado em laboratório |
| **Parte 1** | Salvamento em NVRAM | Gravação via `write memory` apenas após validação ativa, verificação de erros textuais e conferência em `startup-config` (com NVRAM `512 KB` no GNS3). | [src/switch_client.py](src/switch_client.py), [Evidência 21](docs/21%20-%20Execucao%20Idempotente%20Hostname%20v1.2.1.png) | Validado em laboratório |
| **Parte 1** | Backup local (e TFTP opcional) | Backup pré-mudança e manual atômico com manifesto `.manifest.json` (SHA-256 + snapshot de VLANs), visualização mascarada e envio TFTP (RFC 1350). | [src/tftp_client.py](src/tftp_client.py), [Evidência 22](docs/22%20-%20Backup%20Manual%20Gerado%20v1.2.1.png), [Evidência 23](docs/23%20-%20Manifesto%20Complementar%20SHA256%20v1.2.1.png) | Validado em laboratório |
| **Parte 1** | Validação da configuração | Verificação pós-aplicação em estado ativo/`startup-config` e comparador completo contra `desired_config.json` com invalidação ao editar parâmetros. | [src/validators.py](src/validators.py), [Evidência 19](docs/19%20-%20Validar%20Conformidade%20OK%20v1.2.1.png), [Evidência 20](docs/20%20-%20Invalidacao%20Automatica%20Conformidade%20v1.2.1.png) | Validado em laboratório |
| **Parte 1** | Alertas de divergência | Exibição destacada na UI (`st.error`/`st.warning`/`st.info`), invalidação de cache em erros, log em arquivo/JSONL com `correlation_id` e webhook sanitizado. | [src/alerts.py](src/alerts.py), [tests/test_alerts.py](tests/test_alerts.py), [Evidência 20](docs/20%20-%20Invalidacao%20Automatica%20Conformidade%20v1.2.1.png) | Validado por testes automatizados |
| **Parte 1** | Histórico de commits | Commits incrementais semânticos em branches locais integrados à `main`, com `CHANGELOG.md` e tags (`v1.0.0`–`v1.2.2`). | [CHANGELOG.md](CHANGELOG.md) | Documentado |
| **Parte 1** | Evidências de funcionamento | Capturas recentes (`18`–`23`), registros históricos (`01`–`17`), backups sanitizados com manifestos íntegros e leitura CLI direta do switch no GNS3. | [docs/](docs/), [backups/](backups/), [logs/](logs/) | Validado em laboratório |
| **Parte 2** | Planejamento de VPN IPSec | Arquitetura e plano completo Site-to-Site FortiGate ↔ Palo Alto em Markdown. | [docs/planejamento-vpn-ipsec.md](docs/planejamento-vpn-ipsec.md) | Documentado |
| **Parte 2** | Endereçamento WAN e LAN | Especificação de WAN peers (`203.0.113.10`, `198.51.100.10`), LANs (`10.10.0.0/16`, `10.20.0.0/16`) e validação contra sobreposição. | [docs/planejamento-vpn-ipsec.md](docs/planejamento-vpn-ipsec.md), [tests/test_vpn_examples.py](tests/test_vpn_examples.py) | Documentado |
| **Parte 2** | Rede de túnel `169.255.1.0/30` | Alocação dos hosts válidos `.1` (FortiGate) e `.2` (Palo Alto), com validação estrita rejeitando rede e broadcast. | [docs/planejamento-vpn-ipsec.md](docs/planejamento-vpn-ipsec.md), [vpn_automation_example.py](docs/vpn-exemplos/vpn_automation_example.py) | Validado por testes automatizados |
| **Parte 2** | Phase 1 e Phase 2 | Propostas simétricas IKEv2 (`AES-256`, `SHA-256`, `DH14`, lifetimes normalizados e Proxy IDs explícitos). | [docs/planejamento-vpn-ipsec.md](docs/planejamento-vpn-ipsec.md) | Documentado |
| **Parte 2** | Ferramentas e APIs | Mapeamento de FortiOS REST API, PAN-OS XML/REST API, bibliotecas Python, Ansible/Terraform, FortiManager/Panorama e cofres de segredos. | [docs/planejamento-vpn-ipsec.md](docs/planejamento-vpn-ipsec.md) | Documentado |
| **Parte 2** | Fluxo de automação | Sequência lógica de pré-validação, snapshot, provisionamento bilateral, commit assíncrono, verificação LAN↔LAN e rollback seletivo. | [docs/planejamento-vpn-ipsec.md](docs/planejamento-vpn-ipsec.md) | Documentado |
| **Parte 2** | Interoperabilidade | Tratamento de *Immediate Apply* vs *Candidate Config + Commit*, *traffic selector narrowing*, Liveness/DPD, unidades de lifetime e ordem crítica de No-NAT. | [docs/planejamento-vpn-ipsec.md](docs/planejamento-vpn-ipsec.md) | Documentado |
| **Parte 2** | Validação e alertas | Verificação de Phase 1/2 SA, delta `encaps`/`decaps`, tráfego bidirecional LAN↔LAN, status de commit PAN-OS e alertas com status real de rollback. | [docs/planejamento-vpn-ipsec.md](docs/planejamento-vpn-ipsec.md), [tests/test_vpn_examples.py](tests/test_vpn_examples.py) | Validado por testes automatizados |
| **Parte 2** | Exemplos opcionais de configuração | Snippets FortiOS/PAN-OS e esqueleto Python de orquestração multi-vendor testados com mocks. | [fortigate-vpn.conf](docs/vpn-exemplos/fortigate-vpn.conf), [paloalto-vpn.txt](docs/vpn-exemplos/paloalto-vpn.txt), [vpn_automation_example.py](docs/vpn-exemplos/vpn_automation_example.py) | Exemplo opcional não homologado |
| **Parte 2** | Script opcional de conectividade | Validação de ICMP (`packet loss`) e TCP bidirecional com `--source` entre LANs. | [test_vpn_connectivity.py](docs/vpn-exemplos/test_vpn_connectivity.py), [tests/test_vpn_examples.py](tests/test_vpn_examples.py) | Exemplo opcional não homologado |

---

## Evidências de Homologação Final

### 1. Evidências da Interface Web e Persistência (`SWITCH_AUTOMACAO` no GNS3)

| Funcionalidade | Procedimento de Validação | Resultado Efetivamente Observado | Evidência |
| :--- | :--- | :--- | :--- |
| **Conexão ao switch e horário local** | Conexão via SSH (`192.168.139.128:2222`) pelo botão **Conectar e Atualizar Dados** na interface Streamlit. | Exibidos `SWITCH_AUTOMACAO`, `9` VLANs (`10` `VLAN_DADOS`, `20` `VLAN_VOZ`, `50` `VLAN_SEGURANCA`, `99` `GERENCIA`) e **Última Consulta** formatada no fuso local (`11/12 12:51:59`, alinhado a `2026-12-11T12:51:59-03:00`). | [18 - Painel Conectado e Horario Local v1.2.1.png](docs/18%20-%20Painel%20Conectado%20e%20Horario%20Local%20v1.2.1.png) |
| **Validação de conformidade** | Acionamento de **Verificar Divergências no Switch** na aba **Validar Conformidade** comparando com `desired_config.json`. | Exibida aprovação `Configuração em conformidade! O switch 'SWITCH_AUTOMACAO' corresponde ao padrão desejado.` | [19 - Validar Conformidade OK v1.2.1.png](docs/19%20-%20Validar%20Conformidade%20OK%20v1.2.1.png) |
| **Invalidação automática ao editar** | Edição de **Hostname esperado** para `SWITCH_EDITADO` sem reexecutar consulta nem salvar padrão. | Mensagem verde anterior removida automaticamente com exibição de `Resultado de conformidade anterior invalidado (o hostname esperado foi alterado)`. | [20 - Invalidacao Automatica Conformidade v1.2.1.png](docs/20%20-%20Invalidacao%20Automatica%20Conformidade%20v1.2.1.png) |
| **Execução idempotente do hostname** | Submissão na aba **Alterar Hostname** mantendo `SWITCH_AUTOMACAO`. | Confirmado `Idempotência: estado operacional conforme e persistência confirmada; nenhuma escrita foi necessária.` sem comandos de escrita na CLI. | [21 - Execucao Idempotente Hostname v1.2.1.png](docs/21%20-%20Execucao%20Idempotente%20Hostname%20v1.2.1.png) |
| **Geração de backup manual** | Acionamento de **Gerar Backup Agora** na aba **Estado e Backups** mantendo visualização mascarada por padrão. | Gerado par `SWITCH_AUTOMACAO_manual_20261211_125445_403537_d9f7da.cfg` e `.manifest.json`; checagem `verify_backup_manifest_pair` retornou íntegro. | [22 - Backup Manual Gerado v1.2.1.png](docs/22%20-%20Backup%20Manual%20Gerado%20v1.2.1.png) |
| **Manifesto complementar SHA-256** | Inspeção da seção expansível **Manifesto complementar** e verificação de integridade sobre [evidencia_04_SWITCH_AUTOMACAO_pos_homologacao.cfg](backups/evidencia_04_SWITCH_AUTOMACAO_pos_homologacao.cfg). | SHA-256 (`f4673368...`) e `5061` bytes conferidos exatamente contra a cópia sanitizada publicada (`"sanitized": true`), com `source_raw_metadata` isolado. | [23 - Manifesto Complementar SHA256 v1.2.1.png](docs/23%20-%20Manifesto%20Complementar%20SHA256%20v1.2.1.png) |

**Prévia das principais capturas:**

![Painel conectado ao SWITCH_AUTOMACAO exibindo horário local](docs/18%20-%20Painel%20Conectado%20e%20Horario%20Local%20v1.2.1.png)

![Invalidação automática de conformidade ao editar parâmetros](docs/20%20-%20Invalidacao%20Automatica%20Conformidade%20v1.2.1.png)

### 2. Conferência Direta na CLI do Switch (`SWITCH_AUTOMACAO#`)

Saída real obtida em sessão SSH somente leitura no nó `IOU1` (`192.168.139.128:2222`) antes da publicação final:

```text
SWITCH_AUTOMACAO# show running-config | include ^hostname
hostname SWITCH_AUTOMACAO

SWITCH_AUTOMACAO# show startup-config | include ^hostname
hostname SWITCH_AUTOMACAO

SWITCH_AUTOMACAO# show vlan brief
VLAN Name                             Status    Ports
---- -------------------------------- --------- -------------------------------
1    default                          active    Et1/0, Et1/1, Et1/2, Et1/3, Et2/0, Et2/1, Et2/2, Et2/3, Et3/0, Et3/1, Et3/2, Et3/3
10   VLAN_DADOS                       active    Et0/1
20   VLAN_VOZ                         active    Et0/2
50   VLAN_SEGURANCA                   active    Et0/3
99   GERENCIA                         active    Et0/0
1002 fddi-default                     act/unsup
1003 token-ring-default               act/unsup
1004 fddinet-default                  act/unsup
1005 trnet-default                    act/unsup

SWITCH_AUTOMACAO# show interfaces status
Port         Name               Status       Vlan       Duplex  Speed Type
Et0/0        MGMT-GNS3-HOST     connected    99           full   auto 10/100/1000BaseTX
Et0/1                           connected    10           full   auto 10/100/1000BaseTX
Et0/2                           connected    20           full   auto 10/100/1000BaseTX
Et0/3                           connected    50           full   auto 10/100/1000BaseTX

SWITCH_AUTOMACAO# show ip interface brief | include Vlan99|Ethernet0/0
Ethernet0/0            unassigned      YES unset  up                    up
Vlan99                 10.77.77.2      YES NVRAM  up                    up

SWITCH_AUTOMACAO# show vtp status
VTP Operating Mode                : Server
Maximum VLANs supported locally   : 1005
Number of existing VLANs          : 9
Configuration Revision            : 11
```

### 3. Registros Históricos Preservados

- As capturas `01` a `17` em [docs/](docs/), os backups sanitizados `evidencia_01` a `evidencia_03` em [backups/](backups/) e os arquivos [evidencia_automacao.log](logs/evidencia_automacao.log) / [evidencia_eventos.jsonl](logs/evidencia_eventos.jsonl) registram etapas anteriores da construção e validação do laboratório (antes da estabilização `v1.2.1`/`v1.2.2`), mantidos intactos para rastreabilidade histórica.
- Os arquivos de referência em [docs/vpn-exemplos/](docs/vpn-exemplos/) são opcionais e permanecem não homologados em instâncias reais de FortiGate e Palo Alto.

---

## Controle de Versões e CI

O repositório utiliza commits semânticos (`feat:`, `fix:`, `docs:`, `test:`, `ci:`, `chore:`), histórico de versões em [CHANGELOG.md](CHANGELOG.md), tags anotadas (`v1.0.0`, `v1.1.0`, `v1.2.0`, `v1.2.1`, `v1.2.2`) e integração contínua via GitHub Actions em [.github/workflows/ci.yml](.github/workflows/ci.yml).

[Ver captura final da CLI Cisco com as VLANs e o hostname salvo](docs/24-validacao-final-cli-cisco.png)
