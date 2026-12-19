"""Roda no GitHub: espera até o próximo horário do Pitot News (8h, 12h ou 19h de Brasília), se faltar até LIMITE minutos.
O GitHub costuma atrasar os agendamentos em mais de uma hora; por isso o programa é chamado bem antes e espera aqui."""
import time
from datetime import datetime, timedelta, timezone

HORARIOS, LIMITE = (8, 12, 19), 165
BRASILIA = timezone(timedelta(hours=-3))


def segundos(agora):
    for h in HORARIOS:
        falta = (agora.replace(hour=h, minute=0, second=5, microsecond=0) - agora).total_seconds()
        if 0 < falta <= LIMITE * 60:
            return falta
    return 0


if __name__ == "__main__":
    s = segundos(datetime.now(BRASILIA))
    print(f"Esperando {s / 60:.0f} minutos até o próximo horário." if s else "Nenhum horário próximo: seguindo direto.", flush=True)
    time.sleep(s)
