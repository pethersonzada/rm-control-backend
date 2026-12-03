from datetime import datetime, timedelta

from app.config import Calendar


PENDING = {"AGU. CONFERENCIA LOJA", "AGU. ANALISE", "AGU. RECONFERENCIA", "EM ANALISE", "PENDENTE", "FORA DO PRAZO"}


def overdue_cutoff(calendar: Calendar, today=None):
    """Latest starting date whose deadline has already passed."""
    current = (today or datetime.now(calendar.timezone).date()) - timedelta(days=1)
    for _ in range(calendar.days):
        while current.weekday() >= 5 or current in calendar.holidays:
            current -= timedelta(days=1)
        current -= timedelta(days=1)
    return current


def deadline(record: dict, calendar: Calendar, today=None):
    source = record[calendar.start_field]
    if not source:
        return {}
    try:
        current = datetime.strptime(source.split()[0], "%d/%m/%Y").date()
    except ValueError:
        return {}
    remaining = calendar.days
    while remaining:
        current += timedelta(days=1)
        if current.weekday() < 5 and current not in calendar.holidays:
            remaining -= 1
    today = today or datetime.now(calendar.timezone).date()
    return {"due_at": current.isoformat(), "deadline_passed": today > current}
