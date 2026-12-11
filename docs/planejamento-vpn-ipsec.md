# Planejamento de Automação — VPN IPSec Site-to-Site (FortiGate ↔ Palo Alto)

## 1. Objetivo

Padronizar e automatizar o provisionamento de túneis VPN IPSec Site-to-Site entre firewalls **FortiGate (FortiOS)** e **Palo Alto (PAN-OS)**, reduzindo falhas de compatibilidade entre fabricantes (como divergência de Proxy IDs, ordem de parâmetros criptográficos ou esquecimento de `commit` e regras de NAT) e garantindo validação automática pós-implantação com geração de alertas.

---

## 2. Topologia e Endereçamento de Referência

Modelo **Route-Based VPN** (túnel baseado em interface lógica ponto a ponto `/30`), permitindo roteamento estático ou dinâmico (BGP) e aplicação clara de políticas de segurança.

```text
[ Rede Matriz ]       [ FortiGate (Matriz) ]                   [ Palo Alto (Filial) ]       [ Rede Filial ]
10.10.0.0/16   -----  WAN: 203.0.113.10     === IPSec ===      WAN: 198.51.100.10    -----  10.20.0.0/16
                      Túnel: VPN-FILIAL                        Túnel: tunnel.1
                      IP Túnel: 169.255.1.1/30                 IP Túnel: 169.255.1.2/30
                                                               Zona: VPN-ZONE
```

| Elemento | Lado FortiGate (Matriz) | Lado Palo Alto (Filial) |
| :--- | :--- | :--- |
| IP Público (WAN) | `203.0.113.10` | `198.51.100.10` |
| Rede Local (LAN) | `10.10.0.0/16` | `10.20.0.0/16` |
| Rede do Túnel | `169.255.1.0/30` | `169.255.1.0/30` |
| IP da Interface de Túnel | `169.255.1.1/30` (`remote-ip 169.255.1.2`) | `169.255.1.2/30` (`tunnel.1`) |

*Os IPs públicos `203.0.113.10` e `198.51.100.10` usam a faixa de documentação RFC 5737, enquanto a sub-rede de trânsito do túnel segue `169.255.1.0/30` conforme definido no planejamento.*

---

## 3. Definição de Parâmetros Técnicos (Phase 1 e Phase 2)

Para que a negociação IKE/IPSec entre FortiOS e PAN-OS conclua sem erros, as propostas devem ser exatamente equivalentes nos dois lados:

### 3.1 Phase 1 (IKE)

| Parâmetro | Valor Definido | Configuração FortiGate (FortiOS) | Configuração Palo Alto (PAN-OS) |
| :--- | :--- | :--- | :--- |
| Versão IKE | `IKEv2` | `set ike-version 2` | `IKEv2 only` |
| Criptografia | `AES-256-CBC` (ou `AES-256-GCM`) | `set proposal aes256-sha256` | `Encryption: aes-256-cbc` |
| Autenticação / Hash | `SHA-256` | `aes256-sha256` | `Authentication: sha256` |
| Grupo Diffie-Hellman | `Group 14` (2048-bit) | `set dhgrp 14` | `DH Group: group14` |
| Lifetime | `86400` segundos (24h) | `set keylife 86400` | `Lifetime: 24 hours` |
| Autenticação do Peer | Pre-Shared Key (PSK) | `set authmethod psk` | `Authentication: Pre-Shared Key` |
| Dead Peer Detection (DPD) | Habilitado (`10s` x `3`) | `set dpd on-idle` / `dpd-retryinterval 10` | `Liveness Check: 10s` |
| NAT-Traversal | Habilitado | `set nattraversal enable` | `Enable NAT Traversal` |

### 3.2 Phase 2 (IPSec)

| Parâmetro | Valor Definido | Configuração FortiGate (FortiOS) | Configuração Palo Alto (PAN-OS) |
| :--- | :--- | :--- | :--- |
| Modo / Encapsulamento | `Tunnel` (`ESP`) | `phase2-interface` | `IPSec Tunnel` (`Protocol: esp`) |
| Criptografia | `AES-256-CBC` | `set proposal aes256-sha256` | `Encryption: aes-256-cbc` |
| Integridade | `SHA-256` | `aes256-sha256` | `Authentication: sha256` |
| PFS (Perfect Forward Secrecy) | Habilitado (`Group 14`) | `set pfs enable` / `set dhgrp 14` | `DH Group: group14` |
| Lifetime | `3600` segundos (1h) | `set keylifeseconds 3600` | `Lifetime: 1 hours` |
| Replay Detection | Habilitado | `set replay enable` | `Enable Replay Protection` |
| Proxy IDs / Selectors | `10.10.0.0/16` ↔ `10.20.0.0/16` | `src-subnet` / `dst-subnet` (ou `0.0.0.0/0`) | `Proxy IDs` no túnel IPSec |

### 3.3 Roteamento, Zonas e Políticas de Segurança

1. **FortiGate:**
   - Atribuir `169.255.1.1 255.255.255.255` com `remote-ip 169.255.1.2 255.255.255.252` na interface lógica `VPN-FILIAL`.
   - Criar objetos de endereço (`ADDR_LAN_LOCAL` = `10.10.0.0/16`, `ADDR_LAN_FILIAL` = `10.20.0.0/16`).
   - Criar rota estática para `10.20.0.0/16` apontando para o device `VPN-FILIAL` (gateway `169.255.1.2`).
   - Criar políticas `firewall policy` bidirecionais (`LAN -> VPN-FILIAL` e `VPN-FILIAL -> LAN`) com **NAT desabilitado**.
2. **Palo Alto:**
   - Criar `tunnel.1` com IP `169.255.1.2/30`, vinculada ao `Virtual Router` e à `Security Zone` dedicada (`VPN-ZONE`).
   - Criar rota estática para `10.10.0.0/16` via interface `tunnel.1` (next-hop `169.255.1.1`).
   - Configurar `Proxy IDs` no `IPSec Tunnel` casando `10.20.0.0/16` (local) e `10.10.0.0/16` (remoto).
   - Criar `Security Policies` liberando tráfego entre `TRUST` e `VPN-ZONE` e garantir regra de **No-NAT** para o tráfego destinado a `10.10.0.0/16`.

---

## 4. Ferramentas e APIs Identificadas

| Categoria | FortiGate (FortiOS) | Palo Alto (PAN-OS) | Papel na Automação |
| :--- | :--- | :--- | :--- |
| **API Nativa** | **FortiOS REST API** (`/api/v2/cmdb/...` e `/api/v2/monitor/...`) autenticada por API Token (`Bearer`). | **PAN-OS XML API** (`/api/?type=config`, `type=op`, `type=commit`) e **PAN-OS REST API** (`/restapi/v10.x/...`). | Comunicação programática estruturada sem depender de scraping de tela CLI. |
| **Bibliotecas Python** | `requests` (REST direto) ou `fortiosapi` / `netmiko` (`fortinet`) via SSH. | `pan-os-python` (`pandevice`), `requests` ou `netmiko` (`paloalto_panos`) via SSH. | Orquestração personalizada em Python com pré-validações, logs e integração com alertas. |
| **Automação Declarativa** | Coleção Ansible `fortinet.fortios` ou provider Terraform `fortios`. | Coleção Ansible `paloaltonetworks.panos` (inclui módulo `panos_commit`) ou provider Terraform `panos`. | Execução idempotente em pipelines CI/CD sem duplicar objetos. |
| **Gerência Centralizada** | **FortiManager** (JSON-RPC API / ADOMs / Policy Packages). | **Panorama** (Device Groups / Templates via XML/REST API). | Recomendado em ambientes corporativos com dezenas/centenas de firewalls para aplicar configurações em escala. |
| **Cofre de Segredos** | HashiCorp Vault / Ansible Vault / CI Secrets | HashiCorp Vault / Ansible Vault / CI Secrets | Protege a PSK do túnel e os tokens de API fora do repositório Git. |

---

## 5. Passos Lógicos da Automação

Fluxo sequencial executado pelo script ou pipeline de automação:

```text
[1. Inventário YAML + Segredos]
        │
        ▼
[2. Pré-validação (CIDRs, criptografia mínima, conectividade das APIs)]
        │
        ▼
[3. Backup pré-mudança nos dois firewalls]
        │
        ├──► [4. FortiGate (REST API)]: Address Objects -> Phase 1 -> Phase 2 -> Interface 169.255.1.1/30 -> Rota -> Firewall Policies
        │
        └──► [5. Palo Alto (XML/REST API)]: Address Objects -> IKE/IPSec Crypto Profiles -> tunnel.1 (169.255.1.2/30) -> IKE Gateway -> IPSec Tunnel + Proxy IDs -> Rota -> Security Policies -> COMMIT
        │
        ▼
[6. Validação pós-deploy (Phase 1 UP, Phase 2 UP, teste de tráfego ponta a ponta)]
        │
        ├── OK ──► [7a. Alerta informativo de sucesso]
        └── FALHA ─► [7b. Coleta de logs IKE + Rollback + Alerta crítico]
```

1. **Leitura e Pré-validação:** carregar parâmetros do inventário (IPs WAN, redes locais, sub-rede de túnel `169.255.1.0/30`, PSK do cofre), validar formato de IPs/máscaras, verificar sobreposição de redes e bloquear algoritmos fracos (DES, 3DES, MD5, DH Group 2).
2. **Backup Pré-Alteração:** exportar a configuração atual de ambos os firewalls antes de criar qualquer objeto.
3. **Provisionamento no FortiGate:** criar objetos de endereço, `vpn.ipsec/phase1-interface`, `vpn.ipsec/phase2-interface`, configurar IP `169.255.1.1/30` na interface do túnel, adicionar rota estática para `10.20.0.0/16` e políticas sem NAT.
4. **Provisionamento no Palo Alto:** configurar `tunnel.1` (`169.255.1.2/30`) no `Virtual Router` e zona `VPN-ZONE`, criar `IKE Crypto Profile`, `IPSec Crypto Profile`, `IKE Gateway`, `IPSec Tunnel` com `Proxy IDs`, rota estática, políticas de segurança e executar `commit` (aguardando conclusão do job assíncrono).
5. **Estabelecimento e Validação:** forçar/aguardar subida do túnel, validar estado de Phase 1 e Phase 2 via API e executar teste de conectividade entre `10.10.0.0/16` e `10.20.0.0/16`.
6. **Alerta / Rollback:** notificar o resultado; se falhar, restaurar estado anterior e disparar alerta crítico.

---

## 6. Considerações Específicas em Ambientes Heterogêneos (Multi-Vendor)

Automatizar FortiGate e Palo Alto em conjunto exige tratar diferenças estruturais importantes entre os dois fabricantes:

- **Modelo de aplicação (*Immediate Apply* vs. *Candidate Config + Commit*):**
  - No **FortiOS**, cada chamada à API REST altera imediatamente a configuração ativa.
  - No **PAN-OS**, as chamadas alteram apenas a *candidate config*; nada entra em produção até executar um `commit` (que gera um `job-id` assíncrono que o script precisa consultar até finalizar). Se uma etapa falhar antes do `commit` no Palo Alto, o script deve abortar e reverter também o que já foi aplicado no FortiGate para evitar configuração pela metade.
- **Divergência de Proxy IDs / Traffic Selectors (IKEv2):**
  - Em túneis route-based, o FortiGate frequentemente usa seletores padrão `0.0.0.0/0` quando não especificados, enquanto o Palo Alto exige ou aceita `Proxy IDs` explícitos por sub-rede. Se um lado negociar `0.0.0.0/0` e o outro `10.10.0.0/16 <-> 10.20.0.0/16`, a Phase 2 falha com erro `TS_UNACCEPTABLE`. A automação deve gerar ambos os lados a partir da mesma lista de pares de rede.
- **Unidades de tempo e nomenclatura criptográfica:**
  - FortiOS configura lifetime da Phase 1 em **segundos** (`86400`), enquanto o PAN-OS configura em **horas** (`24`) ou dias. O mesmo vale para algoritmos combinados (`aes256-sha256` vs campos separados de Encryption/Authentication/DH). O script deve converter e padronizar a partir de um único modelo de dados.
- **Zonas obrigatórias e isenção de NAT:**
  - No Palo Alto, a interface `tunnel.1` precisa estar associada a uma `Security Zone` e a um `Virtual Router` antes da criação da política; além disso, regras amplas de NAT de saída para internet podem capturar o tráfego da VPN se não houver regra explícita de **No-NAT** ou ordem correta. No FortiGate, o NAT é controlado por política (`set nat disable`).
- **Diferenças de API, paginação e limites de caracteres:**
  - FortiOS usa REST/JSON com `vdom` como parâmetro; PAN-OS usa XML/XPath ou REST com `location`/`vsys`. Nomes de objetos devem respeitar o limite mais restritivo (ex.: 31/63 caracteres conforme o objeto) e sem caracteres especiais incompatíveis.

---

## 7. Estratégia de Validação e Alertas

### 7.1 Verificação de Configuração e Estado do Túnel

| Verificação | FortiGate (CLI / REST API) | Palo Alto (CLI / XML API) | Critério de Sucesso |
| :--- | :--- | :--- | :--- |
| **Objetos e Interfaces** | `GET /api/v2/cmdb/vpn.ipsec/phase1-interface/VPN-FILIAL` e `get system interface` | `show interface tunnel.1` / `GET /restapi/v10.x/Network/TunnelInterfaces` | IPs `169.255.1.1/30` e `169.255.1.2/30` ativos e parâmetros batendo com o inventário. |
| **Phase 1 (IKE SA)** | `get vpn ike gateway name VPN-FILIAL` / `/api/v2/monitor/vpn/ike` | `show vpn ike-sa gateway GW-MATRIZ` (`type=op&cmd=<show><vpn><ike-sa>...`) | Estado `established` / `init` completo, sem erros de PSK ou proposta. |
| **Phase 2 (IPSec SA)** | `diagnose vpn tunnel list name VPN-FILIAL` / `/api/v2/monitor/vpn/ipsec` | `show vpn ipsec-sa tunnel VPN-MATRIZ` (`type=op&cmd=<show><vpn><ipsec-sa>...`) | `status: up`, SPIs de entrada/saída válidos e seletores ativos. |
| **Plano de Dados (Tráfego)** | `execute ping-options source 10.10.0.1` + `execute ping 10.20.0.1` | `ping source 169.255.1.2 host 169.255.1.1` / checagem de `encaps`/`decaps` | Perda de pacotes `0%` e incremento nos contadores de bytes/pacotes encapsulados. |

### 7.2 Geração de Alertas e Tratamento de Falhas

- **Quando alertar:**
  - Erro de validação prévia (parâmetro inválido ou cifra fraca);
  - Falha HTTP/timeout na API de qualquer firewall ou erro no `commit` do Palo Alto;
  - Divergência detectada entre os parâmetros aplicados e o inventário esperado (*configuration drift*);
  - Túnel permanecendo `DOWN` após o tempo limite de negociação (ex.: 60 segundos) ou falha no teste de conectividade fim a fim.
- **Como alertar:**
  - Registro estruturado em log de auditoria (`JSONL` / SIEM) com timestamp, dispositivo afetado, etapa da falha e trecho do log IKE (`ike` debug no FortiOS / `ikemgr.log` no PAN-OS);
  - Disparo imediato de notificação via **Webhook** (Slack, Microsoft Teams ou Discord) e/ou e-mail (SMTP) para a equipe de Redes/SecOps;
  - Em pipelines CI/CD, retorno com código de saída diferente de zero (`exit 1`) para bloquear a esteira e acionar o rollback automático.

---

## 8. Exemplos Práticos Inclusos (Entregáveis Opcionais)

Para complementar este planejamento, foram incluídos exemplos concretos na pasta [docs/vpn-exemplos/](vpn-exemplos/):

- [fortigate-vpn.conf](vpn-exemplos/fortigate-vpn.conf): exemplo de configuração FortiOS CLI alinhada aos parâmetros deste documento (`169.255.1.1/30`).
- [paloalto-vpn.txt](vpn-exemplos/paloalto-vpn.txt): exemplo de comandos PAN-OS CLI equivalentes (`tunnel.1` `169.255.1.2/30`).
- [vpn_automation_example.py](vpn-exemplos/vpn_automation_example.py): esqueleto em Python demonstrando pré-validação, chamadas às APIs do FortiGate e Palo Alto, `commit`, validação pós-deploy e alerta.
- [test_vpn_connectivity.py](vpn-exemplos/test_vpn_connectivity.py): script em Python para testar conectividade através do túnel IPSec (ICMP/TCP) com emissão de alerta em caso de falha.
