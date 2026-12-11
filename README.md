# Desafio Técnico — DevOps & Network

Repositório com a solução das duas etapas do desafio técnico:

1. **Automação de Switch Cisco (GNS3 + Python + Interface Web):** gerenciamento de hostname e VLANs com backup atômico e manifesto JSON, validação antes da gravação, comprovação de persistência, idempotência e registro de alertas.
2. **Planejamento de Automação de VPN IPSec (FortiGate ↔ Palo Alto):** documentação técnica com rede de túnel `169.255.1.0/30`, parâmetros Phase 1/2, APIs, estratégia de No-NAT, commit assíncrono, rollback seletivo e exemplos em [docs/planejamento-vpn-ipsec.md](docs/planejamento-vpn-ipsec.md).

---

## Estrutura do Projeto

```text
desafio-devops-network/
├── docs/
│   ├── planejamento-vpn-ipsec.md   # Proposta de automação VPN IPSec (Parte 2 - túnel 169.255.1.0/30)
│   └── vpn-exemplos/               # Exemplos de referência (não homologados) FortiGate, Palo Alto e teste VPN
├── src/
│   ├── app.py                      # Interface Web em Streamlit (5 abas)
│   ├── switch_client.py            # Conexão SSH (Netmiko), lock, diff, idempotência, backup, persistência
│   ├── tftp_client.py              # Cliente TFTP (RFC 1350) com verificação de TID e retransmissão
│   ├── validators.py               # Validações, parsers estritos Cisco IOS, conformidade e sanitização
│   ├── alerts.py                   # Log em arquivo, histórico JSONL com correlation_id e webhook sanitizado
│   └── config.py                   # Leitura de configurações via .env e parâmetros SSH seguros
├── tests/
│   ├── test_validations.py         # Testes de validadores, parsers, conformidade e sanitização
│   ├── test_switch_client.py       # Testes de regressão do fluxo SSH/backup/idempotência/persistência
│   ├── test_app.py                 # Testes de regressão da interface Streamlit (AppTest)
│   ├── test_alerts.py              # Testes de log, JSONL e mascaramento de webhook
│   ├── test_tftp.py                # Testes de upload TFTP multibloco, erro e retransmissão
│   └── test_vpn_examples.py        # Testes dos exemplos de validação /30, polling PAN-OS e conectividade
├── backups/                        # Backups .cfg e manifestos .manifest.json
├── logs/                           # Logs locais (automacao.log e eventos.jsonl)
├── .env.example                    # Modelo de variáveis de ambiente
├── desired_config.json             # Padrão desejado (SWITCH_AUTOMACAO, VLAN_DADOS, VLAN_VOZ, VLAN_SEGURANÇA, GERENCIA)
├── pyproject.toml
└── requirements.txt
```

---

## Requisitos e Compatibilidade

- **Python:** compatível com `Python 3.13+` (validado no CI com `Python 3.13` e em laboratório macOS com `Python 3.15.3`).
- **Configuração desejada (`desired_config.json`):**
  - Hostname: `SWITCH_AUTOMACAO`
  - VLAN `10`: `VLAN_DADOS` (`Et0/1`)
  - VLAN `20`: `VLAN_VOZ` (`Et0/2`)
  - VLAN `50`: `VLAN_SEGURANCA` (equivalente ASCII na imagem IOS-XE; o sistema também aceita `VLAN_SEGURANÇA` na validação de entrada, porém a homologação real comprovou que o Cisco IOS-XE 26.02.1 só aceita ASCII de 7 bits em nomes de VLAN)
  - VLAN `99`: `GERENCIA` (`Et0/0`, protegida contra alteração/remoção acidental)

---

## Arquitetura do Laboratório (GNS3)

- **Simulador:** GNS3 3.0.6 executando em VM Linux (`gns3-host`, IP `192.168.139.128`) no OrbStack.
- **Imagem do Switch:** Cisco IOL L2 (`x86_64_crb_linux_l2-adventerprisek9-ms`, IOS-XE 26.02.1).
- **Conectividade de Gerência:**
  - A porta `Ethernet0/0` está conectada ao nó `Cloud1` (`tap-gns3`, `10.77.77.1/30`).
  - A SVI `Vlan99` (`GERENCIA`) usa `10.77.77.2/30` com SSHv2 ativo e acesso encaminhado na porta `2222` de `gns3-host`.

---

## Como Executar

### 1. Criar ambiente virtual e instalar dependências

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configurar variáveis de acesso

Copie o arquivo de exemplo, restrinja as permissões e preencha os dados do laboratório:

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
> Certifique-se de ativar o ambiente virtual dentro do diretório raiz do repositório e encerrar processos Streamlit antigos na porta `8501` caso tenha acabado de atualizar os arquivos em `src/`. Um processo iniciado antes da atualização mantém módulos Python antigos em cache na memória e pode gerar `ImportError` (ex.: `cannot import name 'load_desired_config_file' from 'src.validators'`).

Para uso seguro apenas na máquina local (*loopback*):

```bash
source .venv/bin/activate
streamlit run src/app.py --server.address 127.0.0.1 --server.port 8501
```

O painel abrirá em `http://localhost:8501`. Clique em **Conectar e Atualizar Dados** na barra lateral para consultar o switch.

### 4. Executar os testes automatizados

```bash
pytest -v
```

---

## Decisões de Engenharia e Limitações Conhecidas

- **Separação entre `running-config`/`startup-config` e `vlan.dat`:** em imagens Cisco IOS/IOL com VTP em modo `Server`, o banco de VLANs reside em `vlan.dat` (no diretório do nó IOL) e não aparece completo dentro do `startup-config`. A confirmação do bloco `interface` no `startup-config` prova apenas a associação da porta, não a persistência integral de `vlan.dat`; por isso, os métodos de VLAN distinguem explicitamente `saved_startup` vs `persisted` / `persistence_status` (`parcial_startup_confirmado_vlan_dat_nao_verificado`, `divergente`, `nao_verificada`), e cada backup gera um `.manifest.json` com SHA-256 calculado sobre o arquivo efetivamente publicado/salvo e snapshot de `show vlan brief`.
- **Capacidade de NVRAM no GNS3 (`IOU1`):** o padrão de `128 KB` de NVRAM do nó IOL usado no laboratório mostrou-se insuficiente para o GNS3 reinjetar a `startup-config` junto com a chave privada RSA-3072 ao reiniciar (`NVRAM size too small`); após ajuste para `512 KB` no nó do GNS3 e execução de `write memory` antes de `stop`/`start`, a recuperação no reinício ocorreu de forma íntegra.
- **Limitação empírica do caractere `Ç` restrita à imagem testada (Cisco IOL/IOS-XE `26.02.1`):** testes reais na imagem `x86_64_crb_linux_l2-adventerprisek9-ms` comprovaram que Python/Netmiko enviam UTF-8 corretamente, mas o parser CLI dessa imagem específica rejeita `Ç` em UTF-8 emitindo `\x07` (`BEL`) e gravando `VLAN_SEGURANCA` (e em Latin-1 aplica máscara de 7 bits convertendo `0xC7` em `G` → `VLAN_SEGURANGA`). Essa conclusão refere-se exclusivamente à imagem homologada no laboratório (não é extrapolada para todas as versões de IOS-XE). O aplicativo mantém suporte a `Ç` em `validate_vlan_name` e acusa divergência antes de salvar caso o switch não preserve caracteres não-ASCII, enquanto `desired_config.json` usa `VLAN_SEGURANCA` para refletir o padrão máximo aceito pelo equipamento real.
- **Concorrência e escopo de lock:** a automação utiliza lock por arquivo com `fcntl.flock` entre processos na mesma máquina (em sistemas POSIX/macOS/Linux) e escritas atômicas no arquivo de padrão desejado. Esse mecanismo coordena requisições concorrentes desta aplicação no host, mas não bloqueia alterações simultâneas feitas diretamente por outro administrador na CLI/console do switch; em produção multi-host seria necessário lock distribuído.
- **Segurança operacional e TFTP:** manter `.env` com `chmod 600`, preferir `--server.address 127.0.0.1` no Streamlit, habilitar `SSH_STRICT_HOST_KEY=true` + `SSH_KNOWN_HOSTS` fora de laboratório isolado, restringir o uso de TFTP (protocolo sem criptografia/autenticação) à rede local de gerência e mascarar segredos por padrão na visualização/exportação de backups.
- **Autenticação SSH determinística:** o cliente define `allow_agent=False` e `use_keys=False` por padrão para evitar que chaves locais do `ssh-agent` esgotem o limite de 3 tentativas de autenticação do IOS-XE antes da senha configurada.

---

## Evidências e Homologação Real no GNS3

- **Testes automatizados atuais:** **42 testes unitários e de regressão** (`pytest -v` aprovando 42/42 na release de estabilização `v1.2.1`, cobrindo integridade de manifesto/backup, persistência divergente/parcial, comparação exata VLAN/interface, leituras truncadas, IDs fracionários, invalidação de conformidade na UI, timestamp com fuso local, rollback FortiGate e commit PAN-OS, usando mocks e sockets UDP locais).
- **Homologação real realizada anteriormente (`v1.2.0`) no switch `SWITCH_AUTOMACAO` (GNS3):**
  - VLAN `10` atualizada para `VLAN_DADOS` (`Et0/1`); VLAN `20` (`VLAN_VOZ`, `Et0/2`) e VLAN `99` (`GERENCIA`, `Et0/0`) preservadas; VLAN `50` mantida como `VLAN_SEGURANCA` (`Et0/3`) após comprovação empírica da limitação de 7 bits da imagem `26.02.1` para `Ç`.
  - Persistência física verificada após reinício completo (`stop` → `start` com NVRAM de `512 KB`) do nó `IOU1` no GNS3 (`validate_compliance` retornou `compliant=True`, além de presença de `vlan.dat-00001`).
  - Backup sanitizado publicado e manifesto validado (`backups/evidencia_04_SWITCH_AUTOMACAO_pos_homologacao.cfg` + `.manifest.json` com hash/tamanho exatos sobre os bytes sanitizados e separação de `source_raw_metadata`).
- **Evidências históricas preservadas:** as capturas `01`–`17` em `docs/` e os arquivos `evidencia_01`–`03` em `backups/` registram a etapa inicial do laboratório antes da revisão técnica.

### Evidências de Homologação Final (`v1.2.1`)

Validação realizada na interface Streamlit em execução limpa (`http://127.0.0.1:8501`) conectada ao `SWITCH_AUTOMACAO` no GNS3 (`192.168.139.128:2222`), sem alterações destrutivas no equipamento:
1. [docs/18 - Painel Conectado e Horario Local v1.2.1.png](docs/18%20-%20Painel%20Conectado%20e%20Horario%20Local%20v1.2.1.png): painel conectado exibindo o horário local formatado em **Última Consulta** (`11/12 12:51:59`, alinhado ao timestamp `-03:00`).
2. [docs/19 - Validar Conformidade OK v1.2.1.png](docs/19%20-%20Validar%20Conformidade%20OK%20v1.2.1.png): aba **Validar Conformidade** aprovando o padrão (`Configuração em conformidade! O switch 'SWITCH_AUTOMACAO' corresponde ao padrão desejado.`).
3. [docs/20 - Invalidacao Automatica Conformidade v1.2.1.png](docs/20%20-%20Invalidacao%20Automatica%20Conformidade%20v1.2.1.png): edição do campo **Hostname esperado** invalidando automaticamente o resultado anterior (`Resultado de conformidade anterior invalidado`).
4. [docs/21 - Execucao Idempotente Hostname v1.2.1.png](docs/21%20-%20Execucao%20Idempotente%20Hostname%20v1.2.1.png): execução idempotente na aba **Alterar Hostname** diferenciando estado ativo e confirmação em `startup-config` sem gravação redundante.
5. [docs/22 - Backup Manual Gerado v1.2.1.png](docs/22%20-%20Backup%20Manual%20Gerado%20v1.2.1.png) e [docs/23 - Manifesto Complementar SHA256 v1.2.1.png](docs/23%20-%20Manifesto%20Complementar%20SHA256%20v1.2.1.png): geração de backup manual com visualização sanitizada por padrão, conferência de integridade `.cfg`/`.manifest.json` (`verify_backup_manifest_pair` aprovado para o par recém-gerado e para `evidencia_04_SWITCH_AUTOMACAO_pos_homologacao`).
- **Pendência opcional (Parte 2):** capturas de VPN IPSec permanecem opcionais e aplicáveis apenas caso a Parte 2 seja simulada posteriormente em laboratório FortiGate + Palo Alto.

---

## Controle de Versões e CI

O repositório utiliza commits semânticos (`feat:`, `fix:`, `docs:`, `test:`, `ci:`, `chore:`), registro no [CHANGELOG.md](CHANGELOG.md), tags de release (`v1.0.0`, `v1.1.0`, `v1.2.0`, `v1.2.1`) e pipeline GitHub Actions (`.github/workflows/ci.yml`).
