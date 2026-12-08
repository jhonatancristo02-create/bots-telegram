#!/usr/bin/env bash
# Sobe a Resenha e todos os bots de clientes ligados (1 listener + 1 agendador por instância, com flock).
# Seguro rodar várias vezes: o que já está rodando não duplica. Use no boot do servidor (cron @reboot / systemd).
cd "$(dirname "$0")"
exec python3 instancias.py iniciar
