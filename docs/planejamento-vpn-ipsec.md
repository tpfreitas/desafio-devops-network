# Planejamento de Automação — VPN IPSec Site-to-Site (FortiGate ↔ Palo Alto)

## 1. Objetivo

Padronizar e automatizar o provisionamento de túneis VPN IPSec Site-to-Site entre firewalls **FortiGate (FortiOS)** e **Palo Alto (PAN-OS)**, reduzindo erros manuais de incompatibilidade entre fabricantes (como divergência de Proxy IDs, algoritmos IKE/IPSec ou esquecimento de `commit` e regras de firewall) e garantindo validação automática após a aplicação.

---

## 2. Topologia de Referência

Modelo **Route-Based VPN** (túnel baseado em rota com interface lógica dedicada), que facilita o roteamento estático ou dinâmico (BGP) e o controle granular por políticas de segurança.

```
[ Rede Matriz ]          [ FortiGate ]                   [ Palo Alto ]          [ Rede Filial ]
10.10.0.0/16  --------  WAN: 203.0.113.10  === IPSec ===  WAN: 198.51.100.10  --------  10.20.0.0/16
                         Túnel: VPN-FILIAL                Túnel: tunnel.1
                                                          Zona: VPN-ZONE
```

*Os endereços públicos `203.0.113.10` e `198.51.100.10` seguem a faixa de documentação RFC 5737.*

---

## 3. Parâmetros Técnicos da VPN

Para que a negociação entre FortiOS e PAN-OS ocorra sem falhas, os parâmetros abaixo devem ser idênticos nos dois lados:

### 3.1 Fase 1 (IKE)

| Parâmetro | Valor Padrão | Equivalente FortiGate (FortiOS) | Equivalente Palo Alto (PAN-OS) |
| :--- | :--- | :--- | :--- |
| Versão IKE | `IKEv2` | `ike-version 2` | `IKEv2 only` |
| Modo / Exchange | Main / IKEv2 SA | Padrão do IKEv2 | Padrão do IKEv2 |
| Criptografia | `AES-256-GCM` (ou `AES-256-CBC`) | `proposal aes256gcm-prfsha256` | `Encryption: aes-256-gcm` |
| Integridade / PRF | `SHA-256` | `prfsha256` | `Hash: sha256` |
| Grupo Diffie-Hellman | `Group 14` (2048-bit) ou `Group 19` | `dhgrp 14` (ou `19`) | `DH Group: group14` (ou `group19`) |
| Lifetime | `86400` segundos (24h) | `keylife 86400` | `Lifetime: 24 hours` |
| Autenticação | Pre-Shared Key (PSK) | `authmethod psk` | `Authentication: Pre-Shared Key` |
| Dead Peer Detection | Habilitado (`10s` x `3` tentativas) | `dpd on-idle` (`retryinterval 10`, `retrycount 3`) | `Liveness Check: 10s` |
| NAT-Traversal | Habilitado | `nattraversal enable` | `Enable NAT Traversal` |

### 3.2 Fase 2 (IPSec)

| Parâmetro | Valor Padrão | Equivalente FortiGate (FortiOS) | Equivalente Palo Alto (PAN-OS) |
| :--- | :--- | :--- | :--- |
| Modo | `Tunnel` (Route-Based) | `phase2-interface` | `IPSec Tunnel` + `tunnel.N` |
| Protocolo | `ESP` | Padrão IPSec | `Protocol: esp` |
| Criptografia | `AES-256-GCM` | `proposal aes256gcm` | `Encryption: aes-256-gcm` |
| Autenticação | `SHA-256` (implícito no GCM) | `sha256` (se CBC) | `Authentication: sha256` (se CBC) |
| PFS | Habilitado (`Group 14` ou `19`) | `pfs enable` + `dhgrp 14` | `DH Group: group14` |
| Lifetime | `3600` segundos (1h) | `keylifeseconds 3600` | `Lifetime: 1 hours` |
| Replay Detection | Habilitado | `replay enable` | `Enable Replay Protection` |
| Proxy IDs | `10.10.0.0/16` ↔ `10.20.0.0/16` | `src-subnet` / `dst-subnet` (ou `0.0.0.0/0`) | `Proxy IDs` no túnel IPSec |

> **Ponto de atenção entre FortiGate e Palo Alto:** no IKEv2, se o FortiGate tiver seletores específicos em Fase 2 e o Palo Alto estiver sem Proxy IDs configurados (assumindo `0.0.0.0/0`), a Fase 2 falha com erro de Traffic Selector (`TS_UNACCEPTABLE`). A automação deve gerar os dois lados a partir da mesma lista de sub-redes para evitar divergência.

### 3.3 Roteamento, Zonas e Políticas

1. **FortiGate:**
   - Rota estática para `10.20.0.0/16` apontando para a interface do túnel (`VPN-FILIAL`).
   - Duas políticas de firewall (`LAN -> VPN-FILIAL` e `VPN-FILIAL -> LAN`) com **NAT desabilitado**.
2. **Palo Alto:**
   - Interface lógica `tunnel.1` vinculada ao `Virtual Router` e a uma `Security Zone` dedicada (`VPN-ZONE`).
   - Rota estática para `10.10.0.0/16` apontando para `tunnel.1`.
   - Políticas de segurança liberando tráfego entre `TRUST` e `VPN-ZONE`.
   - Regra de **No-NAT** (isenção de NAT) caso exista uma política ampla de NAT para saída internet.

---

## 4. Ferramentas e Arquitetura da Automação

| Camada | Ferramenta Proposta | Papel na Solução |
| :--- | :--- | :--- |
| Fonte da Verdade | Arquivo YAML no Git (`vpn_inventory.yml`) | Define peers, IPs públicos, sub-redes e perfis aprovados. |
| Validação de Entrada | Python + `jsonschema` / `pydantic` | Bloqueia sub-redes sobrepostas, IPs inválidos e cifras fracas antes da execução. |
| Cofre de Segredos | Ansible Vault / HashiCorp Vault / CI Secrets | Armazena PSK do túnel e tokens/chaves de API dos firewalls fora do código. |
| Motor de Automação | **Ansible** (`fortinet.fortios` + `paloaltonetworks.panos`) | Aplica configurações de forma idempotente via API REST (FortiOS) e XML/REST API (PAN-OS). |
| Orquestração | GitHub Actions / GitLab CI | Executa pré-checks no Pull Request e aplica em produção após aprovação. |
| Observabilidade | Webhook (Slack/Teams/Discord) + Logs | Notifica sucesso, falhas de validação ou necessidade de rollback. |

### Por que Ansible via API (e não SSH/CLI)?

- **Idempotência:** os módulos `fortios_*` e `panos_*` garantem o estado desejado sem duplicar regras quando o playbook roda novamente.
- **Transacionalidade no Palo Alto:** alterações no PAN-OS ficam em *candidate config* e só entram em produção após o `panos_commit`, permitindo abortar antes do commit em caso de erro de sintaxe.
- **Multi-vendor no mesmo fluxo:** um único playbook coordena os objetos do FortiGate e do Palo Alto usando exatamente os mesmos dados do inventário YAML.

---

## 5. Etapas da Execução Automatizada

```
[1. YAML no Git] -> [2. Pré-validação] -> [3. Backup] -> [4. Apply FortiGate] -> [5. Apply + Commit Palo Alto] -> [6. Validação Pós-Deploy] -> [7. Alerta]
                                                                                                                            | (se falhar)
                                                                                                                    [Rollback + Alerta Crítico]
```

1. **Coleta e Pré-validação (Dry-Run):**
   - Ler o inventário YAML da VPN (nome do túnel, IPs dos peers, redes locais/remotas, perfil crypto).
   - Validar formato de IPs/CIDRs, checar se não há conflito de sub-redes com túneis existentes e garantir conformidade mínima (ex.: proibir DES, 3DES, MD5 e DH Group 2).
   - Verificar alcançabilidade das APIs dos dois firewalls.
2. **Backup Pré-Mudança:**
   - Exportar a configuração atual do FortiGate (`/api/v2/monitor/system/config/backup`) e do Palo Alto (`type=export&category=configuration`) antes de alterar qualquer objeto.
3. **Configuração no FortiGate (`fortinet.fortios`):**
   - Criar `vpn.ipsec/phase1-interface`, `vpn.ipsec/phase2-interface`, rota estática (`router/static`) e políticas de firewall (`firewall/policy`).
4. **Configuração no Palo Alto (`paloaltonetworks.panos`):**
   - Criar `IKE Crypto Profile`, `IPSec Crypto Profile`, `IKE Gateway`, `Tunnel Interface`, `IPSec Tunnel` + `Proxy IDs`, rota estática, políticas de segurança e executar `panos_commit`.
5. **Validação Pós-Deploy:**
   - Consultar o status das SAs de Fase 1 e Fase 2 e validar tráfego entre as redes.
6. **Notificação:**
   - Enviar resumo do deploy (túnel, status das fases e link do job) no canal de operações.

---

## 6. Estratégia de Validação e Rollback

A validação é executada em três níveis logo após o `commit`:

### Nível 1 — Plano de Controle (Fase 1 e Fase 2)

- **FortiGate:** consultar endpoint `/api/v2/monitor/vpn/ipsec` (equivalente ao `diagnose vpn tunnel list name <tunel>`) e verificar se `proxyid[].status == "up"` e se a Fase 1 IKEv2 foi estabelecida.
- **Palo Alto:** executar comando operacional via API (`show vpn ike-sa gateway <gw>` e `show vpn ipsec-sa tunnel <tunel>`) e validar estado `active` / `init` completo com SPIs válidos de entrada e saída.

### Nível 2 — Plano de Dados (Conectividade e Encapsulamento)

- Disparar teste de conectividade (ICMP/TCP) de um host ou interface loopback na rede `10.10.0.0/16` para um alvo na rede `10.20.0.0/16` (ou via monitor do túnel).
- Validar que os contadores de pacotes encapsulados e desencapsulados (`incoming`/`outgoing bytes` no FortiGate e `encaps`/`decaps` no Palo Alto) estão incrementando — isso garante que o tráfego está atravessando o túnel e não saindo por rota padrão/NAT.

### Nível 3 — Critério de Falha e Rollback

- Caso a Fase 1 ou Fase 2 não fique `UP` dentro da janela de espera (ex.: 60 segundos com polling a cada 10s), o pipeline:
  1. Coleta automaticamente os últimos eventos de log IKE dos dois firewalls para diagnóstico (`ike` logs no FortiOS e `ikemgr.log` no PAN-OS).
  2. Executa **rollback**: remove os objetos criados no FortiGate e restaura a configuração anterior (ou reverte a candidate/running config no Palo Alto com novo commit).
  3. Dispara alerta de severidade alta impedindo a conclusão do deploy como bem-sucedido.
