# Changelog

Todas as alterações relevantes deste projeto estão registradas neste arquivo.

## [1.2.2] - 2026-12-11

### Alterado
- Revisão integral do `README.md` para padronização técnica em português brasileiro e consistência documental.
- Corrigida a referência do arquivo `desired_config.json` na seção de estrutura do projeto para `VLAN_SEGURANCA`, preservando a explicação sobre a limitação de 7 bits ASCII da imagem Cisco IOL/IOS-XE `26.02.1` e mantendo o suporte à cedilha (`Ç`/`ç`) na validação da aplicação.

### Adicionado
- Matriz **Atendimento aos Requisitos do Desafio** no `README.md` mapeando todos os itens da Parte 1 e Parte 2 com classificações objetivas de entrega.
- Seção **Evidências de Homologação Final** no `README.md` consolidando a tabela das capturas `18` a `23`, prévia visual das telas principais, registros históricos (`01` a `17`) e saídas reais somente leitura colhidas via SSH diretamente na CLI do switch `SWITCH_AUTOMACAO#` (`show running-config`, `show startup-config`, `show vlan brief`, `show interfaces status`, `show ip interface brief`, `show vtp status`).

## [1.2.1] - 2026-12-11

### Corrigido
- **R01 — Integridade do backup publicado:** manifesto `backups/evidencia_04_SWITCH_AUTOMACAO_pos_homologacao.manifest.json` corrigido com `sha256` e `size_bytes` (`5061`) dos bytes finais sanitizados (`"sanitized": true`), separando os dados originais pré-sanitização em `source_raw_metadata`; `src/switch_client.py` passa a registrar `"sanitized": False` nos manifestos brutos locais e `src/validators.py` implementa `verify_backup_manifest_pair`.
- **R02 — Persistência real em caminhos idempotentes e VLANs:** `src/switch_client.py` e `src/app.py` distinguem `operational_compliant`, `changed`, `saved_startup`, `persisted` e `persistence_status` (`confirmada`, `divergente`, `nao_verificada`, `parcial_startup_confirmado_vlan_dat_nao_verificado`), consultando `startup-config` no caminho idempotente sem gravações redundantes e sem afirmar persistência integral de `vlan.dat` apenas pelo `startup-config`.
- **R03 — Comparação exata de VLAN e interface:** `check_interface_vlan_in_config` interpreta blocos por interface e corresponde o inteiro exato da VLAN, impedindo que `VLAN 100` ou outra interface satisfaçam `VLAN 10`.
- **R04 — Proteção contra leituras truncadas:** `parse_vlan_brief`, `check_vlan_table_completeness` e a segunda consulta `show vlan id <id>` (`parse_vlan_id_not_found`) impedem que respostas parciais/vazias confirmem remoção de VLAN ou disparem `write memory`.
- **R05 — Invalidação automática de conformidade na UI:** `src/app.py` invalida imediatamente resultados verdes anteriores ao editar hostname, tabela de VLANs, checkbox de VLANs extras, equipamento ou `desired_config.json`.
- **R06 — Validação estrita de IDs de VLAN:** `parse_strict_vlan_id` rejeita floats fracionários (`10.9`, `10.1`), booleanos, nulos e strings inválidas antes de conversão inteira.
- **R07 & R13 — Exemplos VPN FortiGate e PAN-OS:** `docs/vpn-exemplos/vpn_automation_example.py` registra objetos criados imediatamente no FortiGate para viabilizar rollback seletivo se a Phase 2 falhar, informa status real do rollback nos alertas e diferencia commit PAN-OS sem alterações (`NO_CHANGES`) de resposta inesperada sem `<job>ID</job>` (erro explícito).
- **R10 — Timestamp local legível:** `format_timestamp_local` substitui `[-8:]` por formatação ISO-8601 com fuso horário local (`%d/%m %H:%M:%S`).
- **R08, R09, R11, R12, R14 — Lock POSIX, documentação e evidências:** adotado `fcntl.flock` entre processos, limpeza atômica de backups em falha, revisão técnica de precisão no `README.md` e `docs/planejamento-vpn-ipsec.md`, instruções corretas de inicialização do Streamlit e plano de evidências para homologação definitiva.

### Adicionado
- 9 testes de regressão cobrindo `R01`–`R07`, `R10` e `R13`, elevando a suíte para **42 testes** em `pytest -v`.
- Evidências de homologação da `v1.2.1` no GNS3 (`docs/18` a `docs/23`): horário local na métrica **Última Consulta**, conformidade aprovada, invalidação automática ao editar parâmetros, idempotência no hostname e geração/validação de backup com manifesto SHA-256 sanitizado.

## [1.2.0] - 2026-12-11

### Corrigido
- `desired_config.json`: ajustado padrão esperado para `VLAN_DADOS` (VLAN 10), `VLAN_VOZ` (VLAN 20) e `VLAN_SEGURANCA` (VLAN 50, após prova empírica no GNS3 de que o Cisco IOS-XE 26.02.1 aceita apenas ASCII de 7 bits e rejeita `Ç`), mantendo `SWITCH_AUTOMACAO` e VLAN `99` (`GERENCIA`).
- `src/validators.py`: suporte ao caractere `Ç`/`ç` em nomes de VLAN, rejeição estrita de saídas vazias/inválidas da CLI, validação estrita de `desired_config.json` sem fallback silencioso e função de sanitização de segredos.
- `src/config.py`: `allow_agent=False` e `use_keys=False` no Netmiko para evitar esgotamento de tentativas SSH no IOS-XE, validação prévia de credenciais obrigatórias e suporte opcional a `SSH_STRICT_HOST_KEY` / `SSH_KNOWN_HOSTS`.
- `src/switch_client.py`: validação antes da gravação, verificação efetiva de retorno e `startup-config` na persistência, idempotência com aplicação apenas de diff, lock por equipamento, `correlation_id`, rastreamento de estágios parciais, backup atômico não vazio com manifesto JSON/SHA-256 e validação canônica da interface de gerência.
- `src/tftp_client.py`: validação ASCII prévia do nome remoto, bloqueio de arquivo vazio, verificação do par/TID nas respostas ACK e retransmissão após timeout.
- `src/alerts.py`: mascaramento da URL/token em falhas de webhook e suporte a `correlation_id`.
- `src/app.py`: invalidação de estados e conformidade obsoletos após erro ou troca de alvo, exibição do equipamento/horário/padrão consultado, proteção da `MGMT_VLAN_ID` na barra lateral, visualização sanitizada de backups por padrão e padronização da acentuação em português.
- `docs/planejamento-vpn-ipsec.md` e `docs/vpn-exemplos/`: incluída regra explícita de No-NAT e ordem no PAN-OS, correção de *traffic selector narrowing* IKEv2, polling assíncrono do job de commit no PAN-OS, rollback seletivo, validação estrita de hosts válidos no `/30` (`169.255.1.0/30`), testes bidirecionais LAN↔LAN com `--source` e marcação explícita de exemplos não homologados.

### Adicionado
- Suíte ampliada para 33 testes automatizados incluindo `tests/test_switch_client.py` e `tests/test_app.py` (`AppTest`).
- Evidências de homologação real pós-reinício no GNS3 (`evidencia_04_SWITCH_AUTOMACAO_pos_homologacao.cfg`, manifesto SHA-256/VLANs e logs atualizados em `logs/`).

## [1.1.0] - 2026-12-10

### Alterado
- Atualizado o planejamento da VPN IPSec (`docs/planejamento-vpn-ipsec.md`) com a sub-rede de túnel `169.255.1.0/30` (`169.255.1.1` no FortiGate e `169.255.1.2` no Palo Alto) e detalhamento ampliado de desafios multi-vendor, APIs e alertas.

### Adicionado
- Exemplos de configuração para FortiGate e Palo Alto e scripts de automação/teste de conectividade do túnel em `docs/vpn-exemplos/`.
- Testes unitários dos scripts de exemplo da VPN (`tests/test_vpn_examples.py`).
- Evidências reais sanitizadas em `backups/` e `logs/` registrando o ciclo completo de remoção e reinclusão da VLAN 50 no `SWITCH_AUTOMACAO`.

## [1.0.0] - 2026-12-10

### Adicionado
- Automação de switch Cisco no GNS3 via SSH com `Netmiko` (`src/switch_client.py`).
- Interface web em `Streamlit` (`src/app.py`) para configuração de hostname, VLANs, backup, comparação (`diff`), validação de conformidade e visualização de alertas.
- Validações de entrada, parsers Cisco IOS e checagem de conformidade contra `desired_config.json` (`src/validators.py`).
- Envio de backups para servidor TFTP tanto via aplicação Python (`src/tftp_client.py`) quanto diretamente pelo switch (`copy running-config tftp:`).
- Sistema de logs e alertas locais (`logs/automacao.log` e `logs/eventos.jsonl`) com suporte opcional a webhook (`src/alerts.py`).
- Documentação de planejamento da automação de VPN IPSec entre FortiGate e Palo Alto (`docs/planejamento-vpn-ipsec.md`).
- Evidências em imagem do laboratório no GNS3 e da interface web (`docs/01` a `docs/17`).
- Suíte com 14 testes unitários em `pytest` e workflow de CI no GitHub Actions (`.github/workflows/ci.yml`).

### Corrigido
- Atualização do `base_prompt` do Netmiko após alteração de hostname para evitar falha ao salvar a configuração na NVRAM.
- Suporte ao caractere `_` (underline) na validação de hostname (ex.: `SWITCH_AUTOMACAO`).
