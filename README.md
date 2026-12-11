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

```bash
streamlit run src/app.py
```

O painel abrirá em `http://localhost:8501`. Clique em **Conectar e Atualizar Dados** na barra lateral para consultar o switch.

### 4. Executar os testes automatizados

```bash
pytest -v
```

---

## Decisões de Engenharia e Limitações Conhecidas

- **Separação entre `running-config`/`startup-config` e `vlan.dat`:** em imagens Cisco IOS/IOL com VTP em modo `Server`, o banco de VLANs reside em `vlan.dat` (no diretório do nó IOL) e não aparece completo dentro do `startup-config`. Por isso, além da checagem de `startup-config`, cada backup grava um arquivo `.manifest.json` complementar com hash SHA-256 e snapshot completo das VLANs (`show vlan brief`).
- **Capacidade de NVRAM no GNS3 (`IOU1`):** o padrão de `128 KB` de NVRAM do nó IOL mostrou-se insuficiente para o GNS3 reinjetar a `startup-config` junto com a chave privada RSA-3072 ao reiniciar (`NVRAM size too small`); a NVRAM do nó foi ajustada para `512 KB`, permitindo reinício limpo com preservação completa da configuração e do SSH.
- **Limitação empírica do caractere `Ç` na imagem Cisco IOS-XE 26.02.1:** testes reais comprovaram que Python/Netmiko enviam UTF-8 corretamente, mas o parser CLI da imagem rejeita `Ç` em UTF-8 emitindo `\x07` (`BEL`) e gravando `VLAN_SEGURANCA` (e em Latin-1 aplica máscara de 7 bits convertendo `0xC7` em `G` → `VLAN_SEGURANGA`). Por isso, `validate_vlan_name` permite `Ç`, e `switch_client.py` valida antes de salvar para acusar a divergência caso o switch não preserve caracteres não-ASCII, enquanto `desired_config.json` usa `VLAN_SEGURANCA` para refletir o padrão máximo aceito pelo equipamento real.
- **Idempotência e ordem segura:** alterações verificam o estado atual antes de escrever (aplicando apenas diferenças necessárias), validam `running-config`/`show vlan brief` **antes** de chamar `save_config()`, verificam erros textuais do `write memory` e confirmam a gravação no `startup-config`.
- **Autenticação SSH determinística:** o cliente define `allow_agent=False` e `use_keys=False` por padrão para evitar que chaves locais do `ssh-agent` esgotem o limite de 3 tentativas de autenticação do IOS-XE antes da senha configurada, além de suportar `SSH_STRICT_HOST_KEY` / `SSH_KNOWN_HOSTS`.
- **Sanitização de segredos:** previews e downloads na interface web mascaram linhas de `secret`/`password` por padrão e erros de webhook ocultam a URL/token do destino.

---

## Evidências e Homologação Real no GNS3

- **Testes automatizados atuais:** **33 testes unitários e de regressão** (`pytest -v` aprovando 33/33, com mocks para fluxo de escrita/interface e sockets UDP locais para TFTP/VPN).
- **Homologação real pós-revisão no switch `SWITCH_AUTOMACAO` (GNS3):**
  - VLAN `10` atualizada para `VLAN_DADOS` (`Et0/1`) e persistida; VLAN `20` (`VLAN_VOZ`, `Et0/2`) e VLAN `99` (`GERENCIA`, `Et0/0`) preservadas; VLAN `50` mantida como `VLAN_SEGURANCA` (`Et0/3`) após comprovação empírica da limitação de 7 bits do IOS-XE para `Ç` (bloqueio seguro antes do `save_config()` confirmado ao tentar `VLAN_SEGURANÇA`).
  - Idempotência comprovada em segunda execução para hostname e VLANs (`changed=False`, `persisted=True`).
  - Persistência física comprovada após reinício completo (`stop` → `start` com NVRAM de `512 KB`) do nó `IOU1` no GNS3: `validate_compliance` retornou `compliant=True` (`SWITCH_AUTOMACAO`, `VLAN_DADOS`, `VLAN_VOZ`, `VLAN_SEGURANCA`, `GERENCIA`), além de leitura de `vlan.dat-00001`.
  - Interface Streamlit validada com resposta HTTP `200` e geração do backup/manifesto pós-homologação (`backups/evidencia_04_SWITCH_AUTOMACAO_pos_homologacao.cfg` e `.manifest.json`) e trilha de logs em `logs/evidencia_automacao.log` / `logs/evidencia_eventos.jsonl`.
- **Evidências históricas preservadas:** as capturas `01`–`17` em `docs/` e os arquivos `evidencia_01`–`03` em `backups/` registram a etapa inicial do laboratório antes da revisão técnica.
- **Pendência opcional (Parte 2):** os exemplos de VPN IPSec (`docs/vpn-exemplos/`) permanecem documentados como referência não homologada em instâncias reais de FortiGate e Palo Alto.

---

## Controle de Versões e CI

O repositório utiliza commits semânticos (`feat:`, `fix:`, `docs:`, `test:`, `ci:`), registro no [CHANGELOG.md](CHANGELOG.md), tags de release (`v1.0.0`, `v1.1.0`) e pipeline GitHub Actions (`.github/workflows/ci.yml`).
