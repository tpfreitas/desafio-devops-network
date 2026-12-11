# Desafio Técnico — DevOps & Network

Repositório com a solução das duas etapas do desafio técnico:

1. **Automação de Switch Cisco (GNS3 + Python + Interface Web):** gerenciamento de hostname e VLANs com backup automático, validação pré/pós-aplicação e registro de alertas.
2. **Planejamento de Automação de VPN IPSec (FortiGate ↔ Palo Alto):** documentação técnica com parâmetros, ferramentas, fluxo de execução e estratégia de validação/rollback em [docs/planejamento-vpn-ipsec.md](docs/planejamento-vpn-ipsec.md).

---

## Estrutura do Projeto

```text
desafio-devops-network/
├── docs/
│   ├── planejamento-vpn-ipsec.md   # Proposta de automação VPN IPSec (Parte 2 - túnel 169.255.1.0/30)
│   └── vpn-exemplos/               # Exemplos FortiGate, Palo Alto e script de teste do túnel
├── src/
│   ├── app.py                      # Interface Web em Streamlit
│   ├── switch_client.py            # Conexão SSH (Netmiko), backup, aplicação e validação
│   ├── tftp_client.py              # Cliente TFTP (RFC 1350) para envio de backups
│   ├── validators.py               # Regras de validação e parsers de saída Cisco IOS
│   ├── alerts.py                   # Log em arquivo, histórico JSONL e webhook opcional
│   └── config.py                   # Leitura de configurações via .env
├── tests/
│   ├── test_validations.py         # Testes unitários dos validadores e parsers
│   ├── test_alerts.py              # Testes unitários do módulo de alertas
│   └── test_tftp.py                # Testes unitários do envio de backup via TFTP
├── backups/                        # Backups .cfg gerados antes de cada alteração
├── logs/                           # Logs locais (automacao.log e eventos.jsonl)
├── .env.example                    # Modelo de variáveis de ambiente
├── desired_config.json             # Padrão desejado (hostname e VLANs) para checagem de conformidade
├── pyproject.toml
└── requirements.txt
```

---

## Arquitetura do Laboratório (GNS3)

Para simular um switch Cisco real conectado à máquina local:

- **Simulador:** GNS3 3.0.6 executando em VM Linux (`gns3-host`, IP `192.168.139.128`) no OrbStack.
- **Imagem do Switch:** Cisco IOL L2 (`x86_64_crb_linux_l2-adventerprisek9-ms`).
- **Conectividade de Gerência:**
  - A porta `Ethernet0/0` do switch está conectada ao nó `Cloud1` (`tap-gns3`, `10.77.77.1/30`).
  - A interface `Vlan99` (`GERENCIA`) no switch utiliza o IP `10.77.77.2/30` com SSHv2 habilitado.
  - Um encaminhamento TCP na porta `2222` da VM `gns3-host` permite o acesso SSH direto da estação de trabalho (`192.168.139.128:2222`).

---

## Como Executar

### 1. Criar ambiente virtual e instalar dependências

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configurar variáveis de acesso

Copie o arquivo de exemplo e preencha os dados do seu switch:

```bash
cp .env.example .env
```

Campos principais do `.env`:

```ini
SWITCH_HOST=192.168.139.128
SWITCH_PORT=2222
SWITCH_USER=admin
SWITCH_PASSWORD=sua_senha
SWITCH_SECRET=sua_senha_enable
MGMT_VLAN_ID=99
ALERT_WEBHOOK_URL=
TFTP_SERVER_IP=
TFTP_PORT=69
```

### 3. Iniciar a interface Web

```bash
streamlit run src/app.py
```

O painel abrirá no navegador (normalmente em `http://localhost:8501`). Na barra lateral, clique em **Conectar e Atualizar Dados** para carregar o hostname e as VLANs atuais do switch.

### 4. Executar os testes unitários

```bash
pytest -v
```

---

## Funcionalidades Implementadas (Parte 1)

- **Alteração de Hostname:** valida o padrão de nomenclatura Cisco IOS, gera backup prévio, aplica `hostname`, atualiza o prompt esperado pelo Netmiko, salva em NVRAM (`write memory`) e confirma via `show running-config`.
- **Gerenciamento de VLANs:** cria/edita VLANs (ID `2–4094`, exceto VLANs reservadas do sistema) com associação opcional de porta em modo `access`, além de permitir remoção com bloqueio de segurança para a VLAN de gerência (`99`) e proteção da porta de uplink SSH (`Ethernet0/0`).
- **Backup e Comparação:** salva `running-config` automaticamente antes de qualquer mudança em `backups/` e permite visualizar, baixar, comparar diferenças (`diff`) entre dois backups e enviar o backup para um **servidor TFTP** (tanto direto pelo switch via `copy running-config tftp:` quanto pela aplicação Python em UDP/69).
- **Validação e Alertas:** toda operação valida o resultado diretamente no switch após aplicar os comandos, gera evento com timestamp em `logs/automacao.log` e `logs/eventos.jsonl` (exibido na aba **Alertas e Logs**) e, se `ALERT_WEBHOOK_URL` estiver preenchido, envia notificação HTTP POST em formato compatível com Slack/Discord. A aba **Validar Conformidade** também compara o switch ao vivo com o padrão definido em `desired_config.json`, exibindo alertas claros para qualquer hostname, VLAN ou porta fora do padrão.

---

## Evidências de Teste no Laboratório

Durante a validação integrada contra o switch Cisco no GNS3:

- Backup pré-alteração salvo automaticamente antes da troca de hostname e criação de VLANs.
- Alteração de hostname para `SW-LAB-01` e posteriormente para `SWITCH_AUTOMACAO` confirmada em `show running-config`.
- Criação das VLANs `10` (`DADOS_TI`, `Et0/1`), `20` (`VLAN_VOZ`, `Et0/2`) e `50` (`VLAN_SEGURANCA`, `Et0/3`) validada via `show vlan brief`.
- Detecção de divergência na aba **Validar Conformidade** comparando o estado real com `desired_config.json`.
- Bloqueio validado ao tentar remover a VLAN `99` (`GERENCIA`), registrando alerta `WARNING` no log de auditoria.
- Suíte com 14 testes unitários (`pytest -v`) executada com 100% de aprovação.

As capturas de tela da topologia no GNS3, terminal do switch e telas da aplicação estão disponíveis na pasta `docs/` (arquivos `01` a `17`). Os arquivos de referência gerados pelas execuções reais no switch (com credenciais sanitizadas) também estão disponíveis em `backups/` (`evidencia_*.cfg`) e `logs/` (`evidencia_automacao.log` e `evidencia_eventos.jsonl`).

---

## Controle de Versões e CI

O repositório utiliza commits semânticos (`feat:`, `fix:`, `docs:`, `ci:`), registro de entregas no [CHANGELOG.md](CHANGELOG.md), tags de release (ex.: `v1.0.0`) e validação automática via GitHub Actions (`.github/workflows/ci.yml`) a cada `push` ou `pull request` na branch `main`.

Fluxo padrão para atualizar o projeto após qualquer alteração local:

```bash
pytest -v
git status
git add .
git commit -m "feat: descricao da alteracao realizada"
git push
```
