# Planejamento de Automação — VPN IPSec Site-to-Site (FortiGate ↔ Palo Alto)

> **Status de homologação:** planejamento técnico e exemplos de referência revisados segundo documentação oficial dos fabricantes (**ainda não homologados em laboratório real de firewalls**).

## 1. Objetivo e Escopo de Referência

Padronizar e automatizar o provisionamento de túneis VPN IPSec Site-to-Site entre firewalls **FortiGate (referência FortiOS 7.4.x)** e **Palo Alto (referência PAN-OS 10.2 / 11.x)**, eliminando divergências manuais de configuração, tratando o modelo de commit assíncrono do PAN-OS e validando o plano de controle e o plano de dados após a aplicação.

---

## 2. Topologia e Endereçamento de Referência

Modelo **Route-Based VPN** com sub-rede ponto a ponto dedicada **`169.255.1.0/30`** para as interfaces de túnel:

```text
[ Rede Matriz ]       [ FortiGate (Matriz) ]                   [ Palo Alto (Filial) ]       [ Rede Filial ]
10.10.0.0/16   -----  WAN: 203.0.113.10     === IPSec ===      WAN: 198.51.100.10    -----  10.20.0.0/16
                      Túnel: VPN-FILIAL                        Túnel: tunnel.1
                      Local IP: 169.255.1.1/32                 IP Túnel: 169.255.1.2/30
                      Remote IP: 169.255.1.2/30                Zona: VPN-ZONE
```

| Elemento | Lado FortiGate (Matriz) | Lado Palo Alto (Filial) |
| :--- | :--- | :--- |
| IP Público (WAN) | `203.0.113.10` | `198.51.100.10` |
| Rede Local (LAN) | `10.10.0.0/16` | `10.20.0.0/16` |
| Sub-rede do Túnel | `169.255.1.0/30` | `169.255.1.0/30` |
| Endereço da Interface de Túnel | `169.255.1.1 255.255.255.255` + `remote-ip 169.255.1.2 255.255.255.252` | `169.255.1.2/30` (`tunnel.1`) |

*Nota de endereçamento:* no FortiOS, interfaces `type tunnel` configuram o IP local como `/32` (`255.255.255.255`) associado ao `remote-ip` com a máscara da sub-rede ponto a ponto (`/30`), enquanto no PAN-OS a interface `tunnel.1` recebe diretamente o endereço CIDR `169.255.1.2/30`. Os endereços `.0` (rede) e `.3` (broadcast) devem ser rejeitados na pré-validação.

---

## 3. Definição de Parâmetros Técnicos (Phase 1 e Phase 2)

### 3.1 Phase 1 (IKE)

| Parâmetro | Padrão Definido | FortiGate (FortiOS 7.4.x) | Palo Alto (PAN-OS 10.2 / 11.x) |
| :--- | :--- | :--- | :--- |
| Versão IKE | `IKEv2` | `set ike-version 2` | `protocol version ikev2` |
| Criptografia | `AES-256-CBC` | `set proposal aes256-sha256` | `encryption aes-256-cbc` |
| Integridade / Hash | `SHA-256` | `aes256-sha256` | `hash sha256` |
| Grupo Diffie-Hellman | `Group 14` (2048-bit) | `set dhgrp 14` | `dh-group group14` |
| Lifetime | `86400` segundos (24h) | `set keylife 86400` | `lifetime hours 24` |
| Autenticação e Identidade | PSK + IP WAN como ID | `set authmethod psk`, `set peertype any` (ou `localid`) | `pre-shared-key`, `local-id`/`peer-id` IPv4 |
| Detecção de Peer (DPD / Liveness) | Habilitado (`10s`) | `set dpd on-idle`, `dpd-retryinterval 10`, `dpd-retrycount 3` | `ikev2 dpd enable yes interval 10` |
| NAT-Traversal | Habilitado | `set nattraversal enable` | `nat-traversal enable yes` |

### 3.2 Phase 2 (IPSec)

| Parâmetro | Padrão Definido | FortiGate (FortiOS 7.4.x) | Palo Alto (PAN-OS 10.2 / 11.x) |
| :--- | :--- | :--- | :--- |
| Encapsulamento | `Tunnel` (`ESP`) | `phase2-interface` | `IPSec Tunnel` (`esp`) |
| Criptografia / Hash | `AES-256-CBC` + `SHA-256` | `set proposal aes256-sha256` | `esp encryption aes-256-cbc authentication sha256` |
| PFS | Habilitado (`Group 14`) | `set pfs enable` / `set dhgrp 14` | `dh-group group14` |
| Lifetime | `3600` segundos (1h) | `set keylifeseconds 3600` | `lifetime hours 1` |
| Replay Detection | Habilitado | `set replay enable` | `anti-replay yes` |
| Proxy IDs / Traffic Selectors | `10.10.0.0/16` ↔ `10.20.0.0/16` | `src-subnet` / `dst-subnet` explícitos | `proxy-id` (`local 10.20.0.0/16`, `remote 10.10.0.0/16`) |

### 3.3 Roteamento, Zonas, Políticas e Estratégia de No-NAT

1. **FortiGate:**
   - Rota estática para `10.20.0.0/16` apontando para `VPN-FILIAL` (`gateway 169.255.1.2`).
   - Políticas bidirecionais (`internal -> VPN-FILIAL` e `VPN-FILIAL -> internal`) com `set nat disable`.
   - Em produção, restringir `service` às portas corporativas necessárias (ex.: HTTPS/SSH/aplicações internas), evitando `ALL` fora de testes controlados.
2. **Palo Alto (incluindo No-NAT explícito):**
   - Interface `tunnel.1` associada ao `Virtual Router` e à zona dedicada `VPN-ZONE`.
   - Rota estática para `10.10.0.0/16` via `tunnel.1` (next-hop `169.255.1.1`).
   - **Regra de No-NAT (ordem crítica):** antes de qualquer regra genérica de NAT de saída para a internet (`TRUST -> UNTRUST`), inserir uma regra de NAT no topo (`NO-NAT-VPN`) para `from TRUST to VPN-ZONE`, `source LAN_FILIAL`, `destination LAN_MATRIZ`, sem tradução de origem (`source-translation none`), evitando que o tráfego destinado à Matriz sofra SNAT antes de entrar no túnel.
   - `Security Policies` bidirecionais entre `TRUST` e `VPN-ZONE` com serviços/aplicações específicos de produção.

---

## 4. Ferramentas e APIs Identificadas

| Camada | FortiGate (FortiOS) | Palo Alto (PAN-OS) | Papel |
| :--- | :--- | :--- | :--- |
| **API Nativa** | **FortiOS REST API** (`/api/v2/cmdb/...` e `/api/v2/monitor/...`) | **PAN-OS XML API** (`/api/?type=config\|op\|commit`) e **REST API** (`/restapi/v10.2/...`) | Configuração e consulta programática estruturada. |
| **Bibliotecas Python** | `requests` (REST) ou `netmiko` (`fortinet`) | `pan-os-python`, `requests` (XML/REST) ou `netmiko` (`paloalto_panos`) | Scripts customizados com validação, polling e alertas. |
| **Automação Declarativa** | Ansible `fortinet.fortios` / Terraform `fortios` | Ansible `paloaltonetworks.panos` / Terraform `panos` | Idempotência e integração com CI/CD. |
| **Gerência Centralizada** | **FortiManager** (JSON-RPC API) | **Panorama** (Device Groups / Templates via XML/REST API) | Orquestração em escala corporativa. |
| **Segredos** | HashiCorp Vault / Ansible Vault / CI Secrets | HashiCorp Vault / Ansible Vault / CI Secrets | Armazenamento seguro de PSK e tokens de API. |

---

## 5. Passos Lógicos da Automação

```text
[1. Inventário + Cofre de Segredos]
        │
        ▼
[2. Pré-validação (hosts válidos em 169.255.1.0/30, sem sobreposição, algoritmos fortes, APIs acessíveis)]
        │
        ▼
[3. Snapshot / Backup pré-mudança nos dois firewalls + registro de objetos existentes]
        │
        ├──► [4. FortiGate (REST API)]: Address Objects -> Phase 1 -> Phase 2 -> Túnel 169.255.1.1 -> Rota -> Políticas (NAT off)
        │
        └──► [5. Palo Alto (XML/REST API)]: Address Objects -> Crypto Profiles -> tunnel.1 (169.255.1.2/30) -> IKE GW -> IPSec Tunnel + Proxy IDs -> Rota -> No-NAT -> Security Policies
                                                │
                                                ▼
                                     [5b. Commit Assíncrono + Polling do Job ID até FIN/OK]
        │
        ▼
[6. Validação bilateral (Phase 1 + Phase 2 UP nos dois peers + teste bidirecional LAN <-> LAN + delta encaps/decaps)]
        │
        ├── OK ────► [7a. Alerta informativo]
        └── FALHA ─► [7b. Coleta de logs IKE + Rollback seletivo + Alerta crítico]
```

---

## 6. Considerações Específicas em Ambientes Heterogêneos (Multi-Vendor)

- **Modelo de aplicação (*Immediate Apply* vs. *Candidate Config + Commit Assíncrono*):**
  - No FortiOS, cada `POST`/`PUT` na REST API entra em vigor imediatamente.
  - No PAN-OS, alterações ficam na *candidate config* até o `type=commit`. A resposta inicial `status="success"` do pedido de commit indica apenas que o **job foi enfileirado**; o script deve extrair o `<job>ID</job>` e consultar periodicamente `<show><jobs><id>ID</id></jobs></show>` até `status == "FIN"` e `result == "OK"`.
- **Seletores IKEv2 (*Traffic Selector Narrowing*) e Proxy IDs:**
  - Embora o IKEv2 suporte *narrowing* (negociação de um subconjunto comum quando um peer propõe um range maior e o outro aceita restringir), divergências entre seletores `0.0.0.0/0` e sub-redes explícitas ainda podem gerar falha `TS_UNACCEPTABLE` caso a política do firewall não aceite o estreitamento ou a ordem das entradas divirja. Por isso, a automação deve gerar Proxy IDs simétricos (`10.10.0.0/16 ↔ 10.20.0.0/16`) e validar os seletores efetivamente negociados nos dois lados.
- **Liveness IKEv2 vs. DPD e unidades de lifetime:**
  - FortiOS configura lifetime em segundos (`86400`/`3600`) e DPD (`on-idle`, `retryinterval`, `retrycount`); PAN-OS usa horas (`24`/`1`) e IKEv2 Liveness Check (`interval`). A automação deve normalizar esses valores a partir de uma única especificação.
- **Ordem de NAT e Zonas no PAN-OS:**
  - Sem zona dedicada (`VPN-ZONE`) vinculada ao `tunnel.1` e sem regra explícita de **No-NAT** posicionada **acima** das regras genéricas de NAT de saída para a internet (`TRUST -> UNTRUST`), o túnel pode subir na Phase 1/2 sem encaminhar tráfego útil (porque pacotes da LAN sofrem SNAT antes de atingir os seletores IPSec). Note que o efeito prático depende exclusivamente da ordem de avaliação na tabela NAT do *Virtual System*.
- **Diferenciação explícita do resultado de commit no PAN-OS:**
  - A automação deve diferenciar: (a) commit solicitado, (b) `<job>ID</job>` enfileirado (com polling via `<show><jobs><id>ID</id></jobs></show>` até `status == "FIN"`), (c) conclusão com sucesso (`result == "OK"`), (d) falha (`result != "OK"`), (e) resposta legítima sem alterações pendentes (`"There are no changes to commit"` -> `NO_CHANGES`) e (f) resposta inesperada sem `<job>ID</job>`, que deve gerar erro explícito em vez de ser tratada como sucesso.
- **Idempotência de rotas e políticas CLI vs. API:**
  - Em CLI FortiOS, `edit 0` cria uma nova entrada toda vez que roda; na automação via REST API, objetos, rotas e políticas devem ser indexados por chave/nome único e consultados previamente (`GET` → `PUT` ou `POST`).

---

## 7. Estratégia de Validação, Testes Bidirecionais e Rollback Seletivo

### 7.1 Verificação Bilateral (Plano de Controle e Plano de Dados)

| Camada | FortiGate | Palo Alto | Critério de Aceite |
| :--- | :--- | :--- | :--- |
| **Phase 1 (IKE SA)** | `get vpn ike gateway name VPN-FILIAL` / `/api/v2/monitor/vpn/ike` | `show vpn ike-sa gateway GW-MATRIZ` (`type=op`) | IKEv2 SA estabelecida nos dois peers. |
| **Phase 2 (IPSec SA)** | `diagnose vpn tunnel list name VPN-FILIAL` / `/api/v2/monitor/vpn/ipsec` | `show vpn ipsec-sa tunnel VPN-MATRIZ` (`type=op`) | Child SA ativa (`up`), SPIs e seletores `10.10.0.0/16 ↔ 10.20.0.0/16` confirmados nos dois lados. |
| **Plano de Dados Bidirecional** | Origem `10.10.x.x` → Destino `10.20.x.x` | Origem `10.20.x.x` → Destino `10.10.x.x` | **0% de perda** no ICMP e sucesso TCP nos **dois sentidos**, além de incremento simultâneo nos contadores de `encaps` e `decaps` nos dois firewalls. |

*Importante:* testes entre `169.255.1.1` e `169.255.1.2` verificam apenas os IPs da interface de trânsito e ficam fora dos seletores LAN↔LAN (`10.10.0.0/16 ↔ 10.20.0.0/16`). A prova válida do túnel exige tráfego originado nas duas LANs e confirmação do incremento dos contadores IPSec.

### 7.2 Rollback Seletivo (Sem Afetar Mudanças Concorrentes)

- **Antes de alterar:** o script registra um inventário explícito em memória dos objetos criados (`created_objects`), adicionando **cada recurso imediatamente após sua criação na API** — inclusive antes das etapas seguintes da mesma função (ex.: Phase 1 já registrada antes de tentar criar Phase 2).
- **Falha no PAN-OS antes do commit (ou falha parcial no próprio FortiGate/PAN-OS):** se houver objetos criados no FortiGate (`created_objects` não vazio), iniciar rollback seletivo na ordem inversa (`políticas → rota → phase2 → phase1 → objetos`), diferenciando explicitamente nos alertas entre **rollback não aplicável**, **rollback iniciado**, **rollback concluído** e **rollback parcial/falhou**. No PAN-OS, executar `<revert-config/>` apenas em janela controlada ou restrito ao escopo da sessão/alteração, uma vez que alterações na *candidate config* podem coexistir com edições pendentes de outros administradores.
- **Falha após commit no PAN-OS (ex.: túnel não subiu ou teste LAN↔LAN falhou):** remover seletivamente os objetos criados nos dois lados (ou restaurar snapshot em janela exclusiva de manutenção, executando novo commit no PAN-OS e validando o estado final) e disparar alerta crítico correlacionado pelo ID da execução.

### 7.3 Geração de Alertas

- Alertas são emitidos com `correlation_id`, dispositivo envolvido, etapa (`precheck`, `fortigate_api`, `paloalto_config`, `paloalto_commit`, `sa_validation`, `data_plane`, `rollback`) e trecho sanitizado de log (`ike` / `ikemgr.log`) para Webhook/SIEM, retornando código de saída != 0 para bloquear o pipeline em caso de erro.

---

## 8. Referências Oficiais e Exemplos Inclusos (Não Homologados em Lab)

- Fortinet FortiOS 7.4 CLI Reference — `config vpn ipsec phase1-interface`: https://docs.fortinet.com/document/fortigate/7.4.8/cli-reference/305883427/config-vpn-ipsec-phase1-interface
- Palo Alto PAN-OS — Set Up an IKE Gateway & IKEv2 Traffic Selectors: https://docs.paloaltonetworks.com/network-security/ipsec-vpn/administration/set-up-site-to-site-vpn/set-up-an-ike-gateway
- Palo Alto PAN-OS XML API — Commit & Job Polling: https://docs.paloaltonetworks.com/ngfw/api/pan-os-xml-api-request-types-and-actions/commit

Arquivos de referência em [docs/vpn-exemplos/](vpn-exemplos/):
- [fortigate-vpn.conf](vpn-exemplos/fortigate-vpn.conf)
- [paloalto-vpn.txt](vpn-exemplos/paloalto-vpn.txt)
- [vpn_automation_example.py](vpn-exemplos/vpn_automation_example.py)
- [test_vpn_connectivity.py](vpn-exemplos/test_vpn_connectivity.py)
