# Changelog

Todas as alterações relevantes deste projeto estão registradas neste arquivo.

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
